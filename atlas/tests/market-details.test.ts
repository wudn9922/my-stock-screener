import { formatCalendarDates, formatDateTime } from "../src/ui/format";
import { describe, expect, it, vi, afterEach } from "vitest";
import { loadFailureReason } from "../src/market-data/loadFailureReason";
import { ipoSchema, loadIpos, matchIpos } from "../src/ipo/ipoWatch";
import { INITIAL_IPOS } from "../src/ipo/initial";
import { normalizeYahooResponse } from "../src/market-data/YahooNormalizer";
import { fetchExtendedQuotes } from "../src/market-data/extendedQuotes";
afterEach(() => vi.unstubAllGlobals());
const at = Date.parse("2026-11-03T23:00Z") / 1000;
const raw = () => ({
  chart: {
    result: [
      {
        meta: {
          symbol: "AAPL",
          currency: "USD",
          regularMarketPrice: 100,
          regularMarketTime: at - 7200,
          preMarketPrice: 98,
          preMarketTime: at - 36000,
          postMarketPrice: 102,
          postMarketTime: at - 3600,
        },
        timestamp: [at - 86400, at - 8000],
        indicators: {
          quote: [
            {
              open: [99, 100],
              high: [99, 100],
              low: [99, 100],
              close: [99, 100],
              volume: [100, null],
            },
          ],
        },
      },
    ],
  },
});
it("keeps regular price unchanged and preserves only timestamped, valid extended quotes; unknown volume stays marked", () => {
  expect(normalizeYahooResponse(raw(), at, "1D", "AAPL")).toMatchObject({
    quote: {
      price: 100,
      extended: { pre: { price: 98 }, post: { price: 102 } },
    },
    missingVolumeAt: [at - 8000],
  });
  const input = raw();
  input.chart.result[0]!.meta.postMarketTime = at + 10000;
  expect(
    normalizeYahooResponse(input, at, "1D", "AAPL").quote?.extended?.post,
  ).toBeUndefined();
});
it("searches ANT/Claude as IPO metadata with no invented listing date or price, and rejects untrusted links", () => {
  expect(matchIpos(INITIAL_IPOS, "ant")[0]).toMatchObject({
    symbol: "ANT",
    listingDate: null,
    price: null,
  });
  expect(matchIpos(INITIAL_IPOS, "claude")).toHaveLength(1);
  // Once ANT trades and enters the US directory, the stock row replaces the filing.
  expect(matchIpos(INITIAL_IPOS, "ant", new Set(["ANT"]))).toEqual([]);
  expect(matchIpos(INITIAL_IPOS, "", new Set(["ANT"]))).toEqual([]);
  expect(matchIpos(INITIAL_IPOS, "ant", new Set(["NVDA"]))).toHaveLength(1);
  expect(
    ipoSchema.safeParse({
      ...INITIAL_IPOS[0],
      sourceUrl: "javascript:alert(1)",
    }).success,
  ).toBe(false);
});
it("retains dated IPO reference metadata when the update file is unavailable", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response("", { status: 404 })),
  );
  expect(await loadIpos()).toMatchObject({
    companies: INITIAL_IPOS,
    reason: expect.stringContaining("HTTP 404"),
  });
});
it("refuses mismatched extended snapshots and explains missing coverage", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response("", { status: 404 })),
  );
  await expect(fetchExtendedQuotes("NVDA")).rejects.toThrow("尚未收錄");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        version: 1,
        symbol: "AAPL",
        checkedAt: "x",
        source: "fixture",
        pre: { status: "unavailable" },
        post: { status: "unavailable" },
      }),
    ),
  );
  await expect(fetchExtendedQuotes("NVDA")).rejects.toThrow("代號不符");
});
describe("safe public failure reasons", () => {
  it.each([
    ["HTTP 429", "請求過多"],
    ["HTTP 404", "找不到"],
    ["Timed out", "逾時"],
    ["JSON failed", "格式無效"],
    ["HTTP 502", "服務暫時"],
    ["Failed to fetch", "檢查網路"],
  ])("%s has an actionable explanation", (message, reason) => {
    expect(loadFailureReason(new Error(message))).toContain(reason);
  });
  it("never echoes arbitrary URLs, secrets or response content", () => {
    expect(
      loadFailureReason(new Error("secret=abc https://private.example/")),
    ).not.toContain("abc");
  });
});


it("does not reject valid regular bars for missing or malformed optional extended metadata", () => {
  const row = raw().chart.result[0]!;
  for (const invalid of [null, 0, -1, "not-provided"]) {
    const payload = { chart: { result: [{ ...row, meta: { ...row.meta,
      preMarketPrice: invalid, preMarketTime: invalid, postMarketPrice: invalid, postMarketTime: invalid,
    } }] } };
    expect(normalizeYahooResponse(payload, at, "1D", "AAPL").quote).toMatchObject({ price: 100, extended: {} });
  }
});

it("displays checkedAt in Taipei across midnight without changing filing dates", () => {
  expect(formatDateTime("2026-12-11T16:07:00Z")).toBe("2026/12/12 00:07");
  expect(formatDateTime("2026-12-11T16:07:00Z", false)).toBe("2026/12/12");
  expect(formatDateTime("2026-12-11")).toBe("2026/12/11");
  expect(formatDateTime("2026-11")).toBe("2026/11");
  expect(formatDateTime("2026-11", false)).toBe("2026/11");
  expect(formatDateTime(undefined, false)).toBe("—");
  expect(formatCalendarDates("沿用 2026-12-31 · 擷取 2026-12-31T16:04:00Z · 期間 2026-11"))
    .toBe("沿用 2026/12/31 · 擷取 2026/12/31T16:04:00Z · 期間 2026/11");
});

it("keeps valid filings beside a malformed IPO without accepting untrusted URLs", async () => {
  const valid = { ...INITIAL_IPOS[0], symbol: "GOOD" };
  const invalid = { ...valid, sourceUrl: "https://example.com" };
  const file = (companies: unknown[]) => new Response(JSON.stringify({ version: 1, generatedAt: valid.checkedAt, companies }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(file([invalid, valid])).mockResolvedValueOnce(file([invalid])));
  expect((await loadIpos()).companies).toEqual([valid]);
  expect(await loadIpos()).toMatchObject({ companies: INITIAL_IPOS, reason: expect.stringContaining("格式無效") });
});

it('recent IPOs use the latest evidenced date and put Acquisition units after other names', () => {
  const example = INITIAL_IPOS[0]!;
  const entry = (id: string, name: string, filedDate: string, listingDate: string | null = null) =>
    ({ ...example, id, symbol: id, name, filedDate, listingDate });
  const records = [
    entry('ZZZU', 'Acme Acquisition Unit', '2026-12-15'),
    entry('EARLY', 'Earlier', '2026-11-29'),
    entry('LATE', 'New Listing', '2026-11-30', '2026-12-12'),
    entry('NASDAQU', 'Not a SPAC', '2026-12-03'),
  ];
  expect(matchIpos(records, '').map(row => row.id)).toEqual(['LATE', 'NASDAQU', 'EARLY', 'ZZZU']);
  expect(matchIpos(records, 'Acme').map(row => row.id)).toEqual(['ZZZU']);
  expect(matchIpos(records, '', new Set(['LATE'])).map(row => row.id)).toEqual(['NASDAQU', 'EARLY', 'ZZZU']);
});
