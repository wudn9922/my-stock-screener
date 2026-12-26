import { describe, expect, it } from "vitest";
import { execFileSync } from "node:child_process";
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
// USD/CNY retains closed days and stalled prints in the immutable CSV. Use the market
// calendar, then independently identify repeats instead of trusting the publisher's list.
function cnyBars(rows: ReturnType<typeof csvBars>, stagnantDates: unknown) {
  const next: Record<string, string> = JSON.parse(execFileSync("python3", ["-c", `
import json, sys
from datetime import date
from research_freshness import cny_market_session, world_next_session
days = map(date.fromisoformat, sys.argv[1:])
print(json.dumps({d.isoformat(): world_next_session(d, cny_market_session).isoformat()
                  for d in days if cny_market_session(d)}))
`, ...rows.map(r => String(r[0]))], {
    cwd: resolve(import.meta.dirname, "../../scripts"), encoding: "utf8", timeout: 5000,
  }));
  const sessions = rows.filter(row => Object.hasOwn(next, String(row[0])));
  const repeats: string[] = [];
  const published = sessions.filter((row, i) => {
    const last = sessions[i - 1];
    if (last && next[String(last[0])] === row[0] && [1, 2, 3, 4].every(j => last[j] === row[j])) {
      repeats.push(String(row[0]));
      return false;
    }
    return true;
  });
  // Rejected fresh observations may never have entered the retained CSV.
  const stored = new Set(rows.map(row => row[0]));
  expect(Array.isArray(stagnantDates)).toBe(true);
  expect((stagnantDates as string[]).filter(day => stored.has(day))).toEqual(repeats);
  return published;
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
  const records = csvBars(matchedCsv);
  const cny = id === "usdcny" && "stagnantDates" in manifest;
  expect(bars).toEqual(cny ? cnyBars(records, manifest.stagnantDates) : records);
  if (matchedCsv !== checkoutCsv) {
    // A later publication can include source corrections; it cannot lose a retained day.
    const dates = new Set(records.map(b => b[0]));
    expect(csvBars(checkoutCsv).filter(([d]) => !dates.has(String(d)))).toEqual([]);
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
  it("checks each USD/CNY exclusion, including the first genuine print after a holiday", () => {
    const csv = "Date,Open,High,Low,Close,Volume\n" +
      "2026-09-30,7,7,7,7,0\n2026-10-01,7,7,7,7,0\n2026-10-08,6,7,6,7,0\n2026-10-09,6,7,6,7,1\n";
    const bars = [["2026-09-30", 7, 7, 7, 7, 0], ["2026-10-08", 6, 7, 6, 7, 0]];
    const snapshot = JSON.stringify({ version: 1, interval: "1D", symbol: assets.usdcny, bars });
    const item = { symbol: assets.usdcny, candlePath: "candles/usdcny.json", candleSha256: digest(snapshot),
      csvSha256: digest(csv), coverageFrom: "2026-09-30", asOf: "2026-10-08", observations: 2, latest: 7 };
    const check = (stagnantDates: string[], baseline = csv) =>
      verifyPublished("usdcny", assets.usdcny, { ...item, stagnantDates }, snapshot, csv, baseline);
    check(["2026-10-09"]);
    expect(() => check([])).toThrow();
    expect(() => check(["2026-10-08", "2026-10-09"])).toThrow();
    expect(() => check(["2026-10-09"], csv.replace("2026-10-01", "2026-10-02"))).toThrow();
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
