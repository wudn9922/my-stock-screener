import { describe, expect, it } from "vitest";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import {
  researchBars,
  researchCandlesSchema,
  researchDrawingSymbol,
} from "../src/report/researchCandles";
import { CANONICAL_SYMBOL_REGEX } from "../src/market-data/MarketDataProvider";
const packet = {
  version: 1,
  symbol: "FX-USDTWD",
  interval: "1D",
  bars: [["2026-10-20", 32, 33, 31, 32.5, null]],
};
const assets = {
  wti: "CMD-WTI", brent: "CMD-BRENT", gas: "CMD-GAS", gold: "CMD-GOLD",
  silver: "CMD-SILVER", copper: "CMD-COPPER", usdtwd: "FX-USDTWD",
  usdjpy: "FX-USDJPY", eurusd: "FX-EURUSD", usdcny: "FX-USDCNY", usdkrw: "FX-USDKRW",
};
const retainedDir = resolve(import.meta.dirname, "../../data/world");
const digest = (body: string) => createHash("sha256").update(body).digest("hex");
function csvBars(csv: string) {
  const [header, ...lines] = csv.trim().split(/\r?\n/);
  expect(header).toBe("Date,Open,High,Low,Close,Volume");
  return lines.map((line) => {
    const [day, ...values] = line.split(",");
    return [day!, ...values.map(v => v === "" ? null : Number(v))];
  });
}
type Rows = ReturnType<typeof csvBars>;
/** Mainland FX holidays (scripts/research_freshness.py _CNY_CLOSED), as month × 100 + day. */
const CNY_CLOSED: Record<string, [number, number][]> = {
  2026: [[101, 103], [215, 223], [404, 406], [501, 505], [619, 621], [925, 927], [1001, 1007]],
  2027: [[101, 103], [205, 213], [403, 405], [501, 505], [609, 609], [915, 915], [1001, 1007]],
};
/**
 * The USD/CNY chart leaves out two kinds of retained rows and nothing else: days the market was closed, and the
 * published `stagnantDates`, each of which must repeat the whole OHLC of the session before it.
 */
function marketRows(symbol: string, manifest: Record<string, unknown>, rows: Rows): Rows {
  if (symbol !== "FX-USDCNY") return rows;
  const stagnant = new Set((manifest.stagnantDates as string[] | undefined) ?? []);
  const sessions = rows.filter(([day]) => {
    const date = new Date(`${day}T00:00:00Z`), mmdd = (date.getUTCMonth() + 1) * 100 + date.getUTCDate();
    return date.getUTCDay() % 6 !== 0 && !(CNY_CLOSED[String(day).slice(0, 4)] ?? []).some(([from, to]) => from <= mmdd && mmdd <= to);
  });
  return sessions.filter((row, i) => {
    if (!stagnant.has(String(row[0]))) return true;
    expect(row.slice(1, 5), `${row[0]} is not a repeated quote`).toEqual(sessions[i - 1]?.slice(1, 5));
    return false;
  });
}
function verifyPublished(id: string, symbol: string, manifest: Record<string, unknown>,
  snapshot: string, matchedCsv: string, checkoutCsv: string) {
  const { bars, symbol: actual } = researchCandlesSchema.parse(JSON.parse(snapshot));
  expect(actual).toBe(symbol);
  expect(manifest).toMatchObject({
    symbol, candlePath: `candles/${id}.json`, candleSha256: digest(snapshot),
    csvSha256: digest(matchedCsv), observations: bars.length, coverageFrom: bars[0]![0],
    asOf: bars.at(-1)![0], latest: bars.at(-1)![4],
  });
  // Always compare every date and OHLCV field with the records of *that publication*.
  expect(bars).toEqual(marketRows(symbol, manifest, csvBars(matchedCsv)));
  if (matchedCsv !== checkoutCsv) {
    // A later publication can include source corrections; it cannot lose a retained day.
    const dates = new Set(bars.map(b => b[0]));
    expect(marketRows(symbol, manifest, csvBars(checkoutCsv)).filter(([d]) => !dates.has(String(d)))).toEqual([]);
  }
}
describe("Research candle contracts", () => {
  it("rejects invalid OHLC and nonascending dates", () => {
    expect(
      researchCandlesSchema.safeParse({
        ...packet,
        bars: [["2026-10-20", 32, 31, 30, 32.5, null]],
      }).success,
    ).toBe(false);
    expect(
      researchCandlesSchema.safeParse({
        ...packet,
        bars: [...packet.bars, ...packet.bars],
      }).success,
    ).toBe(false);
  });
  it("rejects impossible calendar dates", () => {
    expect(
      researchCandlesSchema.safeParse({
        ...packet,
        bars: [["2026-02-30", 32, 33, 31, 32.5, null]],
      }).success,
    ).toBe(false);
  });
  it("preserves source calendar day and quote direction", () => {
    const bars = researchBars(packet, "FX-USDTWD");
    expect(new Date(bars[0]!.time * 1000).toISOString().slice(0, 10)).toBe(
      "2026-10-20",
    );
    expect(bars[0]!.close).toBe(32.5);
    expect(() => researchBars(packet, "FX-EURUSD")).toThrow("代號不符");
  });
  it("uses stable distinct canonical drawing identities per theme, market and instrument", () => {
    const ids = [
      "world:CMD-WTI",
      "world:CMD-GOLD",
      "theme:us:ai-chips:SMH",
      "theme:tw:ai-chips:2330.TW",
    ].map(researchDrawingSymbol);
    expect(new Set(ids).size).toBe(4);
    for (const id of ids) expect(CANONICAL_SYMBOL_REGEX.test(id)).toBe(true);
    expect(researchDrawingSymbol("world:CMD-WTI")).toBe(ids[0]);
  });
  it("validates every retained daily commodity and FX record independently of live snapshots", () => {
    for (const symbol of Object.values(assets)) {
      const csv = readFileSync(resolve(retainedDir, symbol + ".csv"), "utf8");
      const data = researchCandlesSchema.parse({ version: 1, symbol, interval: "1D", bars: csvBars(csv) });
      expect(data.bars.length, symbol).toBeGreaterThan(1000);
    }
  });
  it("proves exact parity with the indexed record, even with a later source correction and appended day", () => {
    const old = "Date,Open,High,Low,Close,Volume\n2026-12-01,80,85,80,82,100\n";
    const csv = old.replace(",100\n", ",101\n") + "2026-12-02,82,86,81,84,99\n";
    const snapshot = JSON.stringify({ version: 1, interval: "1D", symbol: "CMD-WTI",
      bars: [["2026-12-01", 80, 85, 80, 82, 101], ["2026-12-02", 82, 86, 81, 84, 99]] });
    const item = { symbol: "CMD-WTI", candlePath: "candles/wti.json", candleSha256: digest(snapshot),
      csvSha256: digest(csv), coverageFrom: "2026-12-01", asOf: "2026-12-02", observations: 2, latest: 84 };
    const check = (body = snapshot, record = csv, meta = item, baseline = old) =>
      verifyPublished("wti", "CMD-WTI", meta, body, record, baseline);
    check();
    check(snapshot, csv, item, csv); // same-generation parity
    expect(() => check(snapshot, old)).toThrow(); // wrong CSV generation or checksum
    const tampered = snapshot.replace(",101]", ",100]");
    expect(() => check(tampered)).toThrow(); // candle checksum
    expect(() => check(tampered, csv, { ...item, candleSha256: digest(tampered) })).toThrow(); // same date, wrong volume
    expect(() => check(snapshot, csv, { ...item, asOf: "2026-12-01" })).toThrow();
    expect(() => check(snapshot, csv, { ...item, observations: 1 })).toThrow();
    expect(() => check(snapshot, csv, item, csv + "2026-12-03,84,88,83,85,88\n")).toThrow(); // stale tail
    expect(() => check(snapshot, csv, item, old.replace("2026-12-01", "2026-11-30"))).toThrow(); // lost historical date
  });
  it("omits only closed days and repeated quotes from USD/CNY", () => {
    const rows = csvBars("Date,Open,High,Low,Close,Volume\n2026-10-08,7,8,6,7,\n2026-10-09,7,8,6,7,\n2026-10-10,7,8,6,7,\n2026-10-12,7,8,6,7.5,\n2026-10-01,7,8,6,7,\n");
    expect(marketRows("FX-USDCNY", { stagnantDates: ["2026-10-09"] }, rows).map(row => row[0])).toEqual(["2026-10-08", "2026-10-12"]);
    expect(() => marketRows("FX-USDCNY", { stagnantDates: ["2026-10-12"] }, rows)).toThrow();
    expect(marketRows("FX-USDKRW", { stagnantDates: ["2026-10-09"] }, rows)).toEqual(rows);
  });
  if (process.env.ATLAS_RESEARCH_DIR) {
    const root = process.env.ATLAS_RESEARCH_DIR;
    it("verifies every live candle and paired record against the restored world index", () => {
      const index = JSON.parse(readFileSync(resolve(root, "world-assets.json"), "utf8"));
      expect(index.version).toBe(1);
      for (const [id, symbol] of Object.entries(assets)) {
        const csv = readFileSync(resolve(retainedDir, symbol + ".csv"), "utf8");
        const records = process.env.ATLAS_WORLD_RECORDS_DIR;
        const matched = records ? readFileSync(resolve(records, symbol + ".csv"), "utf8") : csv;
        const snapshot = readFileSync(resolve(root, `candles/${id}.json`), "utf8");
        verifyPublished(id, symbol, index.series[id], snapshot, matched, csv);
      }
    });
  }
});
