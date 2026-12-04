import { afterEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { fetchResearch } from "../src/report/research";
import { decodeResearchRecord, fetchMarketRecord } from "../src/report/researchStore";
const record = ["stock", "AAPL", "台積電", null];
const body = JSON.stringify(record);
const size = new TextEncoder().encode(body).byteLength;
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
      .mockResolvedValueOnce(new Response(body, { status: 206 }));
    vi.stubGlobal("fetch", fetch);
    expect(
      await fetchResearch("volume/AAPL", schema, undefined, "AAPL"),
    ).toEqual({ symbol: "AAPL", name: "台積電", close: null });
    expect(fetch.mock.calls[1]![1].headers.Range).toBe(`bytes=2-${size + 1}`);
  });
  it.each(["volume", "institutions"] as const)("cancels an ignored Range for %s without reading or retrying", async (module) => {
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
    const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(testIndex))).mockResolvedValueOnce(entireMarket);
    vi.stubGlobal("fetch", fetch);
    await expect(fetchResearch(`${module}/${symbol}`, schema, undefined, symbol)).rejects.toThrow("單檔股票");
    expect(cancel).toHaveBeenCalledOnce();
    expect(read).not.toHaveBeenCalled();
    expect(consumeJson).not.toHaveBeenCalled();
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it("preserves missing-data errors and also releases their bodies", async () => {
    const missing = new Response("not found", { status: 404 });
    const cancel = vi.spyOn(missing.body!, "cancel");
    const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(index))).mockResolvedValueOnce(missing);
    vi.stubGlobal("fetch", fetch);
    await expect(fetchMarketRecord("volume", "AAPL", path => path)).rejects.toThrow("尚未收錄");
    expect(cancel).toHaveBeenCalledOnce();
    expect(fetch).toHaveBeenCalledTimes(2);
  });
  it("reloads an index once if a deployment invalidates offsets", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(index)))
      .mockResolvedValueOnce(new Response("[invalid", { status: 206 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(index)))
      .mockResolvedValueOnce(new Response(body, { status: 206 }));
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
            new Response(
              url.includes("volume/US")
                ? body.replace("AAPL", "NVDA")
                : JSON.stringify(index),
              { status: url.includes("volume/US") ? 206 : 200 },
            ),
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
