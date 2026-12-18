import { describe, expect, it } from "vitest";
import { customComparisonSymbol, hasComparableMarkets, hasPublishedComparisonListing, relativeStrength, stockRs, supportsCustomComparison } from "../src/pages/relativeStrength";
import {
  compareScreenerResults,
  snapshotReferenceBars,
  snapshotDateQualifier,
} from "../src/pages/screenerChanges";
import { parseFilters } from "../src/pages/screenerFilters";
import { parseReportGrowth } from "../src/fundamentals/GrowthProvider";
import {
  parseHistoryIndex,
  parseScreenerSnapshot,
} from "../src/report/screenerHistory";
import {
  headlineReturn,
  industryMethodNote,
  parseIndustryRotation,
  sortIndustryRotation,
} from "../src/report/industryRotation";
import { parseUniverse, universeRowToItem } from "../src/report/universe";
import { getMarketProfile, type Bar, type BarResult } from "../src/market-data/MarketDataProvider";

const bar = (date: string, close: number) =>
  ({
    time: Date.parse(date + "T05:00:00Z") / 1000,
    close,
    open: close,
    high: close,
    low: close,
    volume: 100,
  }) as Bar;
const item = (symbol: string, date: string, ratio: number) =>
  universeRowToItem(
    [symbol, symbol, 100, ratio, date],
    { symbol: 0, name: 1, close: 2, volVsPrev: 3, asOf: 4 },
    { benchmark: "^TWII", asOf: date },
  )!;
describe("relative performance", () => {
  it('uses the published full-market RS, preserves its date and never infers a missing rank', () => {
    const parsed = parseUniverse({ fields: ['symbol', 'rsRank', 'asOf'], markets: {
      TW: { scope: 'full', benchmark: '^TWII', asOf: '2026-10-29', rows: [['2330.TW', 87, '2026-10-28']] },
      US: { scope: 'liquid', rows: [['AAPL', 99, '2026-10-29']] },
    } });
    if (parsed.status !== 'ok') throw new Error('Invalid test universe');
    expect(stockRs(parsed.universe, '2330.TW')).toEqual({ rank: 87, date: '2026-10-28', benchmark: '^TWII', stale: true });
    expect(stockRs(parsed.universe, 'AAPL')).toBeNull();
    expect(stockRs(parsed.universe, '2317.TW')).toBeNull();
    parsed.universe.markets.TW!.items[0]!.metrics!.rsRank = null;
    expect(stockRs(parsed.universe, '2330.TW')).toBeNull();
  });
  it("aligns by actual dates rather than array position, rebases and measures excess in points", () => {
    const result = relativeStrength(
      [bar("2026-10-20", 100), bar("2026-10-21", 150), bar("2026-10-22", 120)],
      [bar("2026-10-20", 200), bar("2026-10-22", 210)],
      "2330.TW",
      "^TWII",
      21,
    )!;
    expect(result.sessions).toBe(1);
    expect(result.points[0]).toMatchObject({ stock: 0, benchmark: 0 });
    expect(result.points.map((point) => point.time)).toEqual([
      "2026-10-20",
      "2026-10-22",
    ]);
    expect(result.stockReturn).toBeCloseTo(20);
    expect(result.benchmarkReturn).toBeCloseTo(5);
    expect(result.excess).toBeCloseTo(15);
  });
  it("does not fabricate missing/invalid closes or an overlap", () => {
    expect(
      relativeStrength(
        [bar("2026-10-20", 0)],
        [bar("2026-10-20", 100)],
        "AAPL",
        "SPY",
        21,
      ),
    ).toBeNull();
    expect(
      relativeStrength(
        [bar("2026-10-20", 100)],
        [bar("2026-10-22", 100)],
        "AAPL",
        "SPY",
        21,
      ),
    ).toBeNull();
  });
});
describe('custom relative comparison', () => {
  it('accepts only explicit same-market securities and rejects ambiguous, foreign, or identical symbols', () => {
    expect(customComparisonSymbol(' 6488.two ', '2330.TW')).toEqual({ symbol: '6488.TWO' });
    expect(customComparisonSymbol(' brk-b ', 'AAPL')).toEqual({ symbol: 'BRK-B' });
    for (const input of ['2330', '2330.TW', 'GOOG.TO', '^HSI', 'BTC-USD', 'USD/TWD', '']) {
      expect(customComparisonSymbol(input, 'AAPL').error).toBeTruthy();
    }
    expect(customComparisonSymbol(' aapl ', 'AAPL').error).toContain('不可');
    expect(supportsCustomComparison('^HSI')).toBe(false);
  });

  it('accepts published US listings and pre-existing major US ETFs, not unverified tickers', () => {
    const parsed = parseUniverse({ fields: ['symbol'], markets: { US: { rows: [['AAPL'], ['NVDA']] } } });
    if (parsed.status !== 'ok') throw new Error('Invalid test universe');
    expect(hasPublishedComparisonListing('AAPL', 'NVDA', parsed.universe)).toBe(true);
    expect(hasPublishedComparisonListing('AAPL', 'QQQ', parsed.universe)).toBe(true);
    expect(hasPublishedComparisonListing('TLT', 'QQQ')).toBe(true);
    expect(hasPublishedComparisonListing('AAPL', 'SOXX')).toBe(false);
    expect(hasPublishedComparisonListing('AAPL', 'UNKNOWN', parsed.universe)).toBe(false);
    expect(hasPublishedComparisonListing('2330.TW', '6488.TWO')).toBe(true);
  });

  it('requires same-market/currency metadata', () => {
    const result = (symbol?: string): BarResult => ({
      bars: [], source: 'test', session: 'regular', delayed: true, adjusted: true,
      ...(symbol ? { market: getMarketProfile(symbol) } : {}),
    });
    expect(hasComparableMarkets('2330.TW', result('2330.TW'), result('6488.TWO'))).toBe(true);
    expect(hasComparableMarkets('AAPL', result('AAPL'), result())).toBe(false);
    expect(hasComparableMarkets('AAPL', result('AAPL'), result('2330.TW'))).toBe(false);
    const wrongCurrency = { ...getMarketProfile('AAPL'), currency: 'TWD' as const };
    expect(hasComparableMarkets('AAPL', result('AAPL'), { ...result('NVDA'), market: wrongCurrency })).toBe(false);
  });
});

describe("historical screener results", () => {
  it("rejects a split-adjusted historical reference that disagrees with the frozen close", () => {
    const captured = item("2330.TW", "2026-10-27", 1.2);
    const aligned = [
      bar("2026-10-26", 95),
      bar("2026-10-27", 100),
      bar("2026-10-28", 105),
    ];
    expect(snapshotReferenceBars(captured, aligned)).toHaveLength(2);
    expect(snapshotReferenceBars(captured, [bar("2026-10-27", 50)])).toEqual(
      [],
    );
    expect(snapshotReferenceBars(captured, [bar("2026-10-26", 100)])).toEqual(
      [],
    );
  });
  it("uses the 12/10 and 12/11 TW scan memberships without inventing observations or failed conditions", () => {
    const scan = (asOf: string, symbols: string[]) => {
      const items = symbols.map((s) => item(s, asOf, 1));
      return { items, context: { market: "TW" as const, asOf },
        group: { key: "tw_all", name: "全市場潛伏", market: "TW" as const, kind: "scan" as const, maList: [20], items } };
    };
    // Just the membership keys from generated screener-history/TW-2026-12-{10,11}.
    const prev = scan("2026-12-10", ["6925.TWO", "2466.TW"]);
    const next = scan("2026-12-11", ["9933.TW", "3701.TW", "2603.TW", "2413.TW", "3293.TWO",
      "2474.TW", "2504.TW", "2049.TW", "6285.TW", "3227.TWO", "1519.TW"]);
    const filters = parseFilters("");
    const result = compareScreenerResults(prev, next, filters);
    expect(result.error).toBeNull();
    expect(result.rows.filter(r => r.kind === "entered")).toHaveLength(11);
    expect(result.rows.filter(r => r.kind === "left").map(r => r.symbol)).toEqual(["2466.TW", "6925.TWO"]);
    expect(result.rows.find(r => r.kind === "entered")?.reason).toMatch(/12\/10 未入選掃描名單.*12\/11 入選/);
    expect(result.rows.find(r => r.kind === "left")?.reason).toMatch(/12\/10 入選.*12\/11 未入選掃描名單/);
    const empty = { ...prev, items: [], group: { ...prev.group, asOf: prev.context.asOf, items: [] } };
    expect(compareScreenerResults(empty, next, filters).rows.filter(r => r.kind === "entered")).toHaveLength(11);
    expect(compareScreenerResults({ ...prev, group: null }, next, filters).error).toContain("無法比較");
    const failed = scan("2026-12-10", ["9933.TW", "3701.TW"]);
    failed.items[0]!.status = "failed";
    const rows = compareScreenerResults(failed, next, filters).rows;
    expect(rows.find(r => r.symbol === "9933.TW")?.kind).toBe("unavailable");
    expect(rows.find(r => r.symbol === "3701.TW")?.kind).toBe("retained");
  });
  it("identifies entries, retained, exits and missing observations with the same conditions", () => {
    const before = ["A", "B", "C", "D"].map((s, i) =>
      item(s, "2026-10-27", [1, 2, 2, 1][i]),
    );
    const after = ["A", "B", "C", "D"].map((s, i) =>
      item(s, s === "D" ? "2026-10-27" : "2026-10-28", [2, 2, 1, 2][i]),
    );
    const result = compareScreenerResults(
      { items: before, context: { market: "TW", asOf: "2026-10-27" } },
      { items: after, context: { market: "TW", asOf: "2026-10-28" } },
      parseFilters("vr:1.5"),
    );
    expect(result.error).toBeNull();
    expect(result.rows.map((row) => row.kind)).toEqual([
      "entered",
      "retained",
      "left",
    ]);
    expect(result.rows[0].reason).toContain("量比");
    const gap = compareScreenerResults(
      { items: [], context: { market: "TW", asOf: "2026-10-27" } },
      { items: after, context: { market: "TW", asOf: "2026-10-28" } },
      parseFilters(""),
    );
    expect(gap.rows.every((row) => row.kind === "unavailable")).toBe(true);
  });
  it("reports exactly one failed filter even if the stock never entered, without counting stale or missing scan observations", () => {
    const side = (asOf: string) => ({
      items: [
        ["BOTH", 1, 30], ["RS", 2, 30], ["PASS", 2, 90], ["STALE", 1, 90], ["VOLUME", 1, 90],
      ].map(([symbol, ratio, rank]) => universeRowToItem(
        [symbol, symbol, 100, ratio, rank, symbol === "STALE" ? "2026-12-08" : asOf],
        { symbol: 0, name: 1, close: 2, volVsPrev: 3, rsRank: 4, asOf: 5 },
        { benchmark: "^TWII", asOf },
      )!),
      context: { market: "TW" as const, asOf },
    });
    const before = side("2026-12-10"), after = side("2026-12-11");
    const result = compareScreenerResults(before, after, parseFilters("vr:1.5;rs:80"));
    expect(result.rows.map(row => row.symbol)).toEqual(["PASS"]);
    expect(result.nearMisses).toMatchObject([
      { symbol: "RS", condition: "RS 百分位 ≥80" },
      { symbol: "VOLUME", condition: "量比 ≥1.5" },
    ]);
    expect(compareScreenerResults(before, { ...after, group: null }, parseFilters("rs:80")).nearMisses).toEqual([]);
    expect(compareScreenerResults(before, after, parseFilters("")).nearMisses).toEqual([]);
  });

  it("retains unknown quality with a usable same-market source but blocks an unverifiable quality history", () => {
    const before = [item("D", "2026-10-27", 2)];
    const after = [item("D", "2026-10-28", 2)];
    const growth = parseReportGrowth({
      version: 1, fields: ["symbol", "lv", "gQ"],
      rows: [["A", "good", 0], ["D", null, 0]],
    })!;
    const previous = { items: before, context: { market: "US" as const, asOf: "2026-10-27", growth } };
    const next = { items: after, context: { market: "US" as const, asOf: "2026-10-28", growth } };
    for (const token of ["fq:good", "fqeps:1"]) {
      const filters = parseFilters(token);
      const result = compareScreenerResults(previous, next, filters);
      expect(result.error).toBeNull();
      expect(result.rows).toMatchObject([{ symbol: "D", kind: "retained" }]);
      const missing = compareScreenerResults(previous, { ...next, context: { ...next.context, growth: null } }, filters);
      expect(missing.error).toBeTruthy();
      expect(missing.rows).toEqual([]);
    }
  });
  it("blocks unsupported historical conditions instead of silently dropping them", () => {
    const rows = [item("A", "2026-10-28", 2)];
    expect(
      compareScreenerResults(
        { items: rows, context: { market: "TW" } },
        { items: rows, context: { market: "TW" } },
        parseFilters("eps:1:20"),
      ).error,
    ).toBeTruthy();
    expect(
      parseHistoryIndex({
        version: 1,
        markets: { TW: ["2026-02-30"], US: [] },
      }),
    ).toBeNull();
  });
  it("validates snapshot market and date and never loads todays valuation for a historical snapshot", async () => {
    const snapshot = {
      version: 1,
      market: "TW",
      dataDate: "2026-10-27",
      capturedAt: "2026-10-27T15:00:00Z",
      universe: {
        version: 1,
        fields: ["symbol", "asOf"],
        markets: {
          TW: { asOf: "2026-10-27", rows: [["2330.TW", "2026-10-27"]] },
        },
      },
      report: { groups: [] },
      valuation: null,
    };
    expect(
      await parseScreenerSnapshot(snapshot, "US", "2026-10-27"),
    ).toBeNull();
    expect(
      await parseScreenerSnapshot(snapshot, "TW", "2026-10-28"),
    ).toBeNull();
    expect(
      (await parseScreenerSnapshot(snapshot, "TW", "2026-10-27"))?.pe,
    ).toBeNull();
  });
});
describe("industry comparison", () => {
  it("rejects invalid payload and sorts absent metrics last without mutating input", () => {
    expect(parseIndustryRotation({})).toBeNull();
    const rows = [
      { name: "a", returnPct: null },
      { name: "b", returnPct: 2 },
      { name: "c", returnPct: -1 },
    ].map((row) => ({
      ...row,
      count: 1,
      validCount: 1,
      upShare: null,
      volumeRatio: null,
      volumeCount: 0,
      pairedCount: 0,
      previousReturnPct: null,
      momentumChange: null,
      rank: null,
    }));
    expect(
      sortIndustryRotation(rows, "returnPct").map((row) => row.name),
    ).toEqual(["b", "c", "a"]);
    expect(rows[0].name).toBe("a");
  });
});
describe("industry comparison method fields", () => {
  const oldRow = {
    name: "a",
    count: 4,
    validCount: 4,
    returnPct: 17.7,
    upShare: 60,
    volumeRatio: null,
    volumeCount: 0,
    pairedCount: 0,
    previousReturnPct: null,
    momentumChange: null,
    rank: 1,
  };
  const file = (rowValue: object, extra: object = {}) => {
    const period = {
      startDate: "2026-10-01",
      endDate: "2026-11-12",
      volumePreviousStart: "2026-09-01",
      rows: [rowValue],
    };
    return {
      version: 1,
      generatedAt: "2026-11-13T00:00:00Z",
      markets: {
        US: {
          asOf: "2026-11-12",
          scope: "full",
          ...extra,
          periods: { d1: period, w1: period, m1: period, m3: period },
        },
      },
    };
  };
  const method = { rankBy: "median" as const, minAmount: 5_000_000, minPrice: 5, minMembers: 3 };

  it("parses a file published before the method fields existed and falls back to the mean", () => {
    const parsed = parseIndustryRotation(file(oldRow));
    const parsedRow = parsed?.markets.US?.periods.m1.rows[0];
    expect(parsedRow).toBeDefined();
    expect(parsed?.markets.US?.method).toBeUndefined();
    expect(headlineReturn(parsedRow!)).toBe(17.7);
  });

  it("parses the new fields and uses the median as headline, including null for unranked groups", () => {
    const ranked = {
      ...oldRow,
      liquidCount: 4,
      medianReturnPct: 3.5,
      capWeightedReturnPct: null,
    };
    const parsed = parseIndustryRotation(file(ranked, { method }));
    const parsedRow = parsed?.markets.US?.periods.m1.rows[0];
    expect(parsed?.markets.US?.method).toEqual(method);
    expect(parsedRow?.capWeightedReturnPct).toBeNull();
    expect(headlineReturn(parsedRow!)).toBe(3.5);
    const unranked = { ...ranked, returnPct: null, medianReturnPct: null, rank: null };
    const unrankedRow = parseIndustryRotation(file(unranked, { method }))?.markets.US?.periods.m1.rows[0];
    expect(headlineReturn(unrankedRow!)).toBeNull();
  });

  it("rejects a malformed method block", () => {
    expect(parseIndustryRotation(file(oldRow, { method: { ...method, rankBy: "mean" } }))).toBeNull();
  });

  it("sorts by the median headline when present, otherwise by the mean", () => {
    const make = (name: string, returnPct: number | null, median?: number | null) => ({
      ...oldRow,
      name,
      returnPct,
      ...(median === undefined ? {} : { medianReturnPct: median }),
    });
    const withMedian = [make("spiky", 50, 1), make("steady", 5, 4), make("thin", null, null)];
    expect(sortIndustryRotation(withMedian, "returnPct").map((r) => r.name)).toEqual(["steady", "spiky", "thin"]);
    const legacy = [make("spiky", 50), make("steady", 5)];
    expect(sortIndustryRotation(legacy, "returnPct").map((r) => r.name)).toEqual(["spiky", "steady"]);
  });

  it("builds the visible method note from the method block", () => {
    expect(industryMethodNote(method, "US")).toBe(
      "排名依中位數；僅計入 20 日均成交值 ≥ US$500萬、股價 ≥ US$5 的股票；少於 3 檔不排名。",
    );
    expect(industryMethodNote({ ...method, minAmount: 20_000_000, minPrice: 10 }, "TW")).toBe(
      "排名依中位數；僅計入 20 日均成交值 ≥ NT$2,000萬、股價 ≥ NT$10 的股票；少於 3 檔不排名。",
    );
  });
});

it('separates 12/02 market observations from the older fixed-group scan', () => {
  expect(snapshotDateQualifier('2026-12-02', 'tw_all', '2026-12-01', true)).toContain('有當日行情快照');
  expect(snapshotDateQualifier('2026-12-02', 'tw_all', '2026-12-01', true)).toContain('12/01');
  expect(snapshotDateQualifier('2026-12-02', 'universe-tw', undefined, true)).toBe('');
  expect(snapshotDateQualifier('2026-12-02', 'tw_all', undefined, false)).toBe('');
  expect(snapshotDateQualifier('2026-12-02', 'tw_all', '2026-12-02', true)).toBe('');
});

it('uses a same-day whole-market observation to explain a filter change without inventing the scan reason', () => {
  const before = '2026-12-01', after = '2026-12-02';
  const daily = (d: string, items: ReturnType<typeof item>[]) => ({ context: { market: 'TW' as const, asOf: d },
    group: { key: 'tw_all', name: '掃描', market: 'TW' as const, kind: 'scan' as const, asOf: d, maList: [], items }, items });
  const earlier = daily(before, []);
  const later = daily(after, [item('2330.TW', after, 2)]);
  const unresolved = compareScreenerResults(earlier, later, parseFilters('vr:1.5'));
  expect(unresolved.rows[0]?.reason).toContain('來源未提供落選條件');
  const resolved = compareScreenerResults({ ...earlier, referenceItems: [item('2330.TW', before, 1)] }, later, parseFilters('vr:1.5'));
  expect(resolved.rows[0]?.reason).toContain('全市場快照確認本次篩選變為通過：量比');
  const stale = compareScreenerResults({ ...earlier, referenceItems: [item('2330.TW', '2026-11-30', 1)] }, later, parseFilters('vr:1.5'));
  expect(stale.rows[0]?.reason).not.toContain('全市場快照確認');
});
