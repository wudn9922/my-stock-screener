import { afterEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { fetchResearch } from "../src/report/research";
import { decodeResearchRecord, fetchMarketRecord } from "../src/report/researchStore";
const record = ["stock", "AAPL", "台積電", null];
const body = JSON.stringify(record);
const size = new TextEncoder().encode(body).byteLength;
const segment = (value = body, header = `bytes 2-${size + 1}/${size + 4}`) =>
  new Response(value, { status: 206, headers: { "Content-Range": header } });
const full = `[[${body}]]`;
const indexResponse = () => new Response(JSON.stringify(index));
const index = {
  generatedAt: "2026-10-22T00:00:00Z",
  storage: {
    format: "research-market-v1",
    markets: {
      US: {
        path: "volume/US.json",
        records: { AAPL: [2, size, 0] },
        shapes: { stock: ["symbol", "name", "close"] },
      },
    },
  },
};
const schema = z.object({
  symbol: z.string(),
  name: z.string(),
  close: z.number().nullable(),
});
afterEach(() => vi.unstubAllGlobals());
describe("compact research Pages transport", () => {
  it("uses UTF-8 byte ranges and validates the requested stock", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(index)))
      .mockResolvedValueOnce(segment());
    vi.stubGlobal("fetch", fetch);
    expect(
      await fetchResearch("volume/AAPL", schema, undefined, "AAPL"),
    ).toEqual({ symbol: "AAPL", name: "台積電", close: null });
    expect(fetch.mock.calls[1]![1].headers.Range).toBe(`bytes=2-${size + 1}`);
  });
  it.each(["volume", "institutions"] as const)("cancels an ignored Range for %s and refuses an oversized fallback", async (module) => {
    const symbol = module === "volume" ? "AAPL" : "2330.TW";
    const market = module === "volume" ? "US" : "TW";
    const testIndex = {
      ...index, storage: {
        ...index.storage, markets: {
          [market]: { ...index.storage.markets.US, path: `${module}/${market}.json`, records: { [symbol]: [2, size, 0] } },
        },
      },
    };
    const cancel = vi.fn(() => new Promise<void>(() => { /* Server may not finish canceling. */ }));
    const entireMarket = new Response(new ReadableStream({ cancel }), {
      headers: { "Content-Length": "45000000" },
    });
    const read = vi.spyOn(entireMarket, "arrayBuffer");
    const consumeJson = vi.spyOn(entireMarket, "json");
    const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(testIndex))).mockResolvedValueOnce(entireMarket)
      .mockResolvedValueOnce(new Response(null, { headers: { "Content-Length": "45000000" } }));
    vi.stubGlobal("fetch", fetch);
    await expect(fetchResearch(`${module}/${symbol}`, schema, undefined, symbol)).rejects.toThrow("單檔股票");
    expect(cancel).toHaveBeenCalledOnce();
    expect(read).not.toHaveBeenCalled();
    expect(consumeJson).not.toHaveBeenCalled();
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(new URL(fetch.mock.calls[2]![0]).searchParams.get("v")).toBe(index.generatedAt);
    expect(fetch.mock.calls[2]![1].headers.Range).toBe(fetch.mock.calls[1]![1].headers.Range);
  });
  it("recovers with the same exact range from a versioned URL", async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(indexResponse())
      .mockResolvedValueOnce(new Response("ignored")).mockResolvedValueOnce(segment());
    vi.stubGlobal("fetch", fetcher);
    expect((await fetchResearch("volume/AAPL", schema)).symbol).toBe("AAPL");
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(new URL(fetcher.mock.calls[2]![0]).searchParams.get("v")).toBe(index.generatedAt);
  });
  it("reads a bounded 200 and decodes only the indexed UTF-8 slice", async () => {
    const raw = new TextEncoder().encode(full);
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(raw.subarray(0, 3));
        controller.enqueue(raw.subarray(3, 17));
        controller.enqueue(raw.subarray(17));
        controller.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(indexResponse())
      .mockResolvedValueOnce(new Response("ignored"))
      .mockResolvedValueOnce(new Response(stream, { headers: { "Content-Length": String(raw.length) } })));
    expect(await fetchResearch("volume/AAPL", schema)).toEqual({ symbol: "AAPL", name: "台積電", close: null });
  });
  it.each([undefined, "0", "12.5", String(size + 1)])("refuses unknown, invalid, or too-short full length %s", async (length) => {
    const cancel = vi.fn();
    const fallback = new Response(new ReadableStream({ cancel }), {
      headers: length === undefined ? {} : { "Content-Length": length },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(indexResponse())
      .mockResolvedValueOnce(new Response("ignored")).mockResolvedValueOnce(fallback));
    await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow("單檔股票");
    expect(cancel).toHaveBeenCalledOnce();
  });
  it("caps actual stream bytes even if the Content-Length was falsely small", async () => {
    const cancel = vi.fn();
    const fallback = new Response(new ReadableStream({
      start(controller) { controller.enqueue(new TextEncoder().encode(full + "!")); }, cancel,
    }), { headers: { "Content-Length": String(size + 4) } });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(indexResponse())
      .mockResolvedValueOnce(new Response("ignored")).mockResolvedValueOnce(fallback));
    await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow("資料範圍不符");
    expect(cancel).toHaveBeenCalledOnce();
  });
  it("rejects a full file if the indexed record is a different symbol", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(indexResponse())
      .mockResolvedValueOnce(new Response("ignored"))
      .mockResolvedValueOnce(new Response(full.replace("AAPL", "NVDA"), { headers: { "Content-Length": String(size + 4) } })));
    await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow("股票代號不符");
  });
  it.each([`bytes 1-${size}/${size + 4}`, `bytes 2-${size + 1}/${size + 1}`, `bytes 2-${size + 1}/*`])(
    "rejects invalid Content-Range even when the body has the right symbol: %s", async (header) => {
      vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) =>
        Promise.resolve(url.includes("volume/US") ? segment(body, header) : indexResponse())));
      await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow("資料範圍不符");
    },
  );
  it("accepts an unexposed CORS Content-Range only with the exact size and symbol", async () => {
    const fetch = vi.fn().mockResolvedValueOnce(indexResponse())
      .mockResolvedValueOnce(new Response(body, { status: 206 }));
    vi.stubGlobal("fetch", fetch);
    expect((await fetchResearch("volume/AAPL", schema)).symbol).toBe("AAPL");
    expect(fetch).toHaveBeenCalledTimes(2);

    fetch.mockImplementation((url: string) => Promise.resolve(url.includes("volume/US")
      ? new Response(body.replace("AAPL", "NVDA"), { status: 206 }) : indexResponse()));
    await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow("股票代號不符");
  });
  it("retries non-206 HTTP errors once, preserves the final status, and releases both bodies", async () => {
    const first = new Response("gateway error", { status: 503 });
    const missing = new Response("not found", { status: 404 });
    const firstCancel = vi.spyOn(first.body!, "cancel");
    const missingCancel = vi.spyOn(missing.body!, "cancel");
    const fetch = vi.fn().mockResolvedValueOnce(indexResponse()).mockResolvedValueOnce(first).mockResolvedValueOnce(missing);
    vi.stubGlobal("fetch", fetch);
    await expect(fetchMarketRecord("volume", "AAPL", path => `https://site.example/${path}`)).rejects.toThrow("尚未收錄");
    expect(firstCancel).toHaveBeenCalledOnce();
    expect(missingCancel).toHaveBeenCalledOnce();
    expect(fetch).toHaveBeenCalledTimes(3);
  });
  it("reloads an index once if a deployment invalidates offsets", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(index)))
      .mockResolvedValueOnce(segment("[invalid"))
      .mockResolvedValueOnce(new Response(JSON.stringify(index)))
      .mockResolvedValueOnce(segment());
    vi.stubGlobal("fetch", fetch);
    expect((await fetchResearch("volume/AAPL", schema)).symbol).toBe("AAPL");
    expect(fetch).toHaveBeenCalledTimes(4);
  });
  it("rejects a different stock even when validly encoded", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockImplementation((url: string) =>
          Promise.resolve(
            url.includes("volume/US") ? segment(body.replace("AAPL", "NVDA")) : indexResponse(),
          ),
        ),
    );
    await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow(
      "股票代號不符",
    );
  });
  it("missing stock stays unavailable rather than displaying another record", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify(index))),
    );
    await expect(fetchResearch("volume/MISSING", schema)).rejects.toThrow(
      "尚未收錄",
    );
  });
  it("rejects unknown shapes and decodes list, null and empty object", () => {
    expect(
      decodeResearchRecord([null, ["empty"], null, -1000], { empty: [] }),
    ).toEqual([{}, null, -1000]);
    expect(() => decodeResearchRecord(["unknown"], {})).toThrow("格式驗證失敗");
  });
  it("rejects another module's market path", async () => {
    const wrong = structuredClone(index);
    wrong.storage.markets.US.path = "institutions/TW.json";
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify(wrong))),
    );
    await expect(fetchResearch("volume/AAPL", schema)).rejects.toThrow(
      "格式驗證失敗",
    );
  });
});
