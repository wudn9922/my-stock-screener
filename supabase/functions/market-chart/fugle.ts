import { createIndexFeed, type IndexCacheRpc } from "./fugle-index.ts";
export { indexSymbol } from "./fugle-index.ts";
import { createFugleVolumeProfile } from "./fugle-volume-profile.ts";

// Licensed upstream, opt-in only. No payloads, keys or identities go to logs or errors.
type Dict = Record<string, unknown>;
const obj = (x: unknown): Dict | undefined =>
  x !== null && typeof x === "object" && !Array.isArray(x) ? x as Dict : undefined;
const num = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const int = (x: unknown): x is number => typeof x === "number" && Number.isSafeInteger(x);
const ohlc = ["open", "high", "low", "close"] as const;
const fields = [...ohlc, "volume"] as const;
type Field = typeof fields[number];
type Bar = Record<Field, number> & { time: number };
type Reason = "missing-key" | "outside-session" | "unsupported" |
  "unavailable" | "timeout" | "rate-limit" | "invalid-data" | "wrong-date" | "cross-check" | "incomplete-coverage";
export interface FugleRealtimeCheck {
  verified: boolean;
  overlapBars: number;
  maxPriceDiffTicks: number | null;
  volumeDelta: { samples: number; maxShares: number | null; medianShares: number | null;
    maxAbsShares: number | null; maxPct: number | null; medianPct: number | null };
}
class Rejected extends Error {
  constructor(readonly reason: Reason, readonly check?: FugleRealtimeCheck) { super(reason); }
}
function reject(reason: Reason): never { throw new Rejected(reason); }
const quoteType = (meta: Dict, symbol: string) => meta.instrumentType === 'ETF' && /^00\d{2,4}[A-Z]?\.TWO?$/.test(symbol) ? 'etf'
  : meta.instrumentType === 'EQUITY' && /^[1-9]\d{3}\.TWO?$/.test(symbol) ? 'stock' : undefined;
type Kind = "etf" | "stock";
const minutes: Record<string, number> = { "5m": 5, "15m": 15, "30m": 30, "60m": 60 };
function windowFor(now: number, meta: Dict, timeframe: number) {
  const date = new Date((now + 28800) * 1000).toISOString().slice(0, 10);
  const open = Date.parse(date + "T09:00:00+08:00") / 1000, close = open + 270 * 60;
  const regular = obj(obj(meta.currentTradingPeriod)?.regular);
  // Today's actual regular period is required. A weekday alone is not proof of a session on a holiday.
  const standard = now >= open && now <= close || now >= close + 21 * 60 && now < close + 30 * 60;
  // The existing authorized visible stock route may read today's confirmed 5m auction after close.
  // No session/date fallback; a native positive 13:30 bucket is required outside the old window.
  const closingAuctionOnly = timeframe === 5 && now > close && !standard;
  if (regular?.start !== open || regular?.end !== close || !(standard || closingAuctionOnly)) reject("outside-session");
  return { date, open, close, closingAuctionOnly };
}
type Window = ReturnType<typeof windowFor>;
type TradingDay = Pick<Window, "date" | "open" | "close">;
function validPrices(row: Dict): boolean {
  return ohlc.every(k => num(row[k]) && (row[k] as number) > 0) &&
    (row.low as number) <= Math.min(row.open as number, row.close as number) &&
    (row.high as number) >= Math.max(row.open as number, row.close as number);
}
function tick(p: number, kind: Kind): number {
  if (kind === 'etf') return p < 50 ? 0.01 : 0.05;
  return p < 10 ? 0.01 : p < 50 ? 0.05 : p < 100 ? 0.1 : p < 500 ? 0.5 : p < 1000 ? 1 : 5;
}
function resultOf(payload: unknown): Dict | undefined {
  const results = obj(obj(payload)?.chart)?.result;
  return Array.isArray(results) && results.length === 1 ? obj(results[0]) : undefined;
}
function annotate(raw: unknown, reason: Reason, check?: FugleRealtimeCheck) {
  const copy = structuredClone(raw), r = resultOf(copy);
  const meta = obj(r?.meta);
  if (meta) {
    meta.atlasRealtime = reason;
    delete meta.atlasRealtimeCheck;
    delete meta.atlasRealtimeVerified;
    if (check) { meta.atlasRealtimeCheck = check; meta.atlasRealtimeVerified = check.verified; }
  }
  return { payload: copy, live: false };
}
function identity(row: Dict | undefined, symbol: string, w: TradingDay) {
  if (!row || row.symbol !== symbol.split(".")[0] || row.type !== "EQUITY" ||
      (symbol.endsWith(".TWO") ? row.exchange !== "TPEx" || row.market !== "OTC" :
        row.exchange !== "TWSE" || row.market !== "TSE" && row.market !== "TIB")) reject("invalid-data");
  if (row.date !== w.date) reject("wrong-date");
  return row;
}
const etfClasses = new Set(["24", "26", "28", "30", "32", "45", "46", "47"]);
function lotInfo(raw: unknown, symbol: string, kind: Kind, w: TradingDay) {
  const row = identity(obj(raw), symbol, w);
  if (row.tradingCurrency !== "TWD" || (row.securityStatus !== "NORMAL" && row.securityStatus !== "SUSPENDED") ||
      !int(row.boardLot) || row.boardLot <= 0 || (kind === "stock" ? row.securityType !== "01" :
      typeof row.securityType !== "string" || !etfClasses.has(row.securityType))) reject("unsupported");
  return { shares: row.boardLot, suspended: row.securityStatus === "SUSPENDED" };
}
function parseBars(raw: unknown, symbol: string, tf: number, boardLot: number, w: TradingDay, at: number) {
  const row = identity(obj(raw), symbol, w);
  if (row.timeframe !== String(tf) || !Array.isArray(row.data) || !row.data.length || row.data.length > 271) reject("invalid-data");
  const bars: Bar[] = [];
  for (const item of row.data) {
    const v = obj(item);
    if (!v || typeof v.date !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?(?:\+08:00|Z)$/.test(v.date)) reject("invalid-data");
    const t = Date.parse(v.date) / 1000;
    if (!int(t) || t < w.open || t > w.close || t > at || t <= (bars.at(-1)?.time ?? 0) ||
        t !== w.close && (t - w.open) % (tf * 60) !== 0 || !validPrices(v) ||
        !int(v.volume) || v.volume < 0 || !int(v.volume * boardLot)) reject("invalid-data");
    bars.push({ time: t, open: v.open as number, high: v.high as number, low: v.low as number,
      close: v.close as number, volume: v.volume * boardLot });
  }
  return bars;
}
/** Per completed overlap, Yahoo shares minus Fugle board lots converted using the verified lot size.
 * Percent is relative to that bar's Fugle shares. A zero denominator has no percentage. */
function volumeSummary(deltas: number[], pcts: number[]): FugleRealtimeCheck["volumeDelta"] {
  const sorted = (xs: number[]) => xs.sort((a,b) => a-b);
  const median = (xs: number[]) => xs.length ? (xs[Math.floor((xs.length-1)/2)] + xs[Math.floor(xs.length/2)]) / 2 : null;
  sorted(deltas); sorted(pcts);
  return { samples: deltas.length, maxShares: deltas.at(-1) ?? null, medianShares: median(deltas),
    maxAbsShares: deltas.length ? Math.max(Math.abs(deltas[0]), Math.abs(deltas[deltas.length-1])) : null,
    maxPct: pcts.at(-1) ?? null, medianPct: median(pcts) };
}
type Witness = { bars: Bar[]; observed: number };
function merge(raw: unknown, tf: number, kind: Kind, w: Window, snapshot: Witness, includeDiagnostics: boolean) {
  const out = structuredClone(raw), result = resultOf(out)!, meta = obj(result.meta)!;
  const times = result.timestamp, quotes = obj(result.indicators)?.quote;
  const q = Array.isArray(quotes) && quotes.length === 1 ? obj(quotes[0]) : undefined;
  if (!q || !Array.isArray(times) || !fields.every(k => Array.isArray(q[k]) && q[k].length === times.length)) reject("invalid-data");
  const columns = q as Record<Field, unknown[]>;
  const kept: number[] = [], seen = new Set<number>();
  const source = new Map(snapshot.bars.map(b => [b.time, b]));
  const deltas: number[] = [], percentages: number[] = [];
  let overlapBars = 0, maxTicks = 0, pricesAgree = true;
  const missingYahooSlots: number[] = [];

  // The delayed Yahoo 09:15 bucket may still be forming in a 09:37 wall-clock response.
  // A later source row or a timestamped last trade is evidence of completion, not wall time alone.
  let covered = int(meta.regularMarketTime) && meta.regularMarketTime <= snapshot.observed ? meta.regularMarketTime : 0;
  for (const t of times) {
    if (!int(t) || t <= 0 || t > snapshot.observed) reject("invalid-data");
    if (t >= w.open && t <= w.close) covered = Math.max(covered, t);
  }
  for (const [i, t] of times.entries()) {
    if (t < w.open - 9 * 3600) { kept.push(i); continue; }
    if (t < w.open || t >= w.close || (t - w.open) % (tf * 60) !== 0) continue; // instant snapshots are not buckets
    if (seen.has(t)) reject("cross-check");
    seen.add(t);
    if (Math.min(t + tf * 60, w.close) > Math.min(covered, snapshot.observed)) continue;
    const other = source.get(t);
    const priceRow = Object.fromEntries(ohlc.map(k => [k, columns[k][i]]));
    if (!other) {
      if (validPrices(priceRow)) missingYahooSlots.push(t);
      continue;
    }
    if (ohlc.every(k => priceRow[k] === null) && (columns.volume[i] === null || columns.volume[i] === 0)) continue;
    if (!validPrices(priceRow)) reject("cross-check");
    overlapBars++;
    for (const k of ohlc) {
      const yahoo = priceRow[k] as number, diff = Math.abs(yahoo - other[k]), step = tick(Math.min(yahoo, other[k]), kind);
      maxTicks = Math.max(maxTicks, diff / step);
      if (diff > step + 1e-7) pricesAgree = false;
    }
    const yahooShares = columns.volume[i];
    if (int(yahooShares) && yahooShares >= 0) {
      const delta = yahooShares - other.volume;
      deltas.push(delta);
      if (other.volume > 0) percentages.push(100 * delta / other.volume);
    }
  }
  const check: FugleRealtimeCheck = { verified: overlapBars > 0 && pricesAgree, overlapBars,
    maxPriceDiffTicks: overlapBars ? maxTicks : null, volumeDelta: volumeSummary(deltas, percentages) };
  // Different scopes (Yahoo can include odd lots) are diagnostic, not grounds to discard real-time prices.
  if (!pricesAgree) throw new Rejected("cross-check", check);
  // An agreeing overlap is not enough if replacing today's series would lose
  // a completed Yahoo bar. Zero overlap with a newer Fugle tail remains usable.
  if (missingYahooSlots.some(t => overlapBars > 0 || t > snapshot.bars[snapshot.bars.length - 1].time)) {
    throw new Rejected("incomplete-coverage", { ...check, verified: false });
  }
  delete meta.atlasRealtimeCheck;
  if (includeDiagnostics) meta.atlasRealtimeCheck = check;
  meta.atlasRealtimeVerified = check.verified;
  result.timestamp = [...kept.map(i => times[i]), ...snapshot.bars.map(b => b.time)];
  for (const k of fields) columns[k] = [...kept.map(i => columns[k][i]), ...snapshot.bars.map(b => b[k])];
  // Adjusted close and unfamiliar parallel columns must not retain indices from the original series.
  result.indicators = { quote: [Object.fromEntries(fields.map(k => [k, columns[k]]))] };
  const last = snapshot.bars[snapshot.bars.length - 1];
  meta.atlasRealtime = "fugle";
  // Candle dates are bucket starts; the upstream read time is only an upper
  // bound on the close print, not the time at which that trade occurred.
  meta.atlasRealtimeObservedAt = snapshot.observed;
  meta.atlasRealtimeFormingAt = last.time < w.close && snapshot.observed < Math.min(w.close, last.time + tf * 60) ? last.time : null;
  meta.atlasRealtimeVolumeUnit = "shares";
  // Today's overlaps cannot certify yesterday's Yahoo bars excluded odd-lot/block trades.
  meta.atlasRealtimeVolumeComparable = false;
  return { payload: out, live: true };
}

// A successful Yahoo result is already available. Never let optional entitlement, quota or
// upstream I/O use the frontend's entire request timeout, including on a cold ticker cache.
export const REALTIME_REQUEST_BUDGET_MS = 12_000;
const OPTIONAL_BUDGET_MS = 4000;
const FORECAST_TICKER_MAX_AGE_MS = 120_000;
type TickerReceipt = ReturnType<typeof lotInfo> & { observedAt: number };
type Deps = { shared?: IndexCacheRpc; claim(signal: AbortSignal): Promise<boolean>; key(): string | undefined;
  authorizeSecondary?(userId: string, signal: AbortSignal): Promise<boolean>;
  fetcher: typeof fetch; now: () => number };
/** Isolate-local caches store validated market data, never identities, credentials, or raw responses. */
export function createFugleIntraday(deps: Deps) {
  const lots = new Map<string, TickerReceipt>(), pendingLots = new Map<string, Promise<TickerReceipt>>();
  const candles = new Map<string, { expires: number; value: Promise<Witness> }>();
  function within<T>(deadline: number, work: (signal: AbortSignal) => Promise<T>): Promise<T> {
    const remaining = deadline - deps.now();
    if (remaining <= 0) return Promise.reject(new Rejected("timeout"));
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const expired = new Promise<never>((_, fail) => {
      timer = setTimeout(() => { controller.abort(); fail(new Rejected("timeout")); }, remaining);
    });
    return Promise.race([work(controller.signal), expired]).finally(() => clearTimeout(timer));
  }
  async function get(path: string, key: string, deadline: number): Promise<unknown> {
    if (!await within(deadline, signal => deps.claim(signal))) reject("rate-limit");
    // Recheck after admission; a slow limiter must never trigger an upstream hit after the deadline.
    return within(Math.min(deadline, deps.now() + 3500), async signal => {
      try {
        const r = await deps.fetcher("https://api.fugle.tw/marketdata/v1.0/stock/" + path, {
          headers: { "X-API-KEY": key }, signal, redirect: "error",
        });
        if (!r.ok) {
          await r.body?.cancel();
          if (r.status === 404 && /^intraday\/(ticker|quote|candles)\/IX0043(?:\?|$)/.test(path)) reject("outside-session");
          reject(r.status === 429 ? "rate-limit" : "unavailable");
        }
        return await r.json();
      } catch (error) {
        if (error instanceof Rejected) throw error;
        if (["TimeoutError", "AbortError"].includes(String(obj(error)?.name))) reject("timeout");
        reject("unavailable");
      }
    });
  }
  function ticker(symbol: string, kind: Kind, w: TradingDay, key: string, deadline: number, maxAge = Infinity) {
    const id = symbol.split(".")[0], k = w.date + ":" + symbol + ":" + kind;
    for (const old of lots.keys()) if (!old.startsWith(w.date + ":")) lots.delete(old);
    const cached = lots.get(k);
    // Legacy chart reads keep their same-day lot-size cache. Only an opt-in forecast
    // requires recent trading-status evidence, without discarding a good chart receipt on a failed refresh.
    if (cached && deps.now() - cached.observedAt < maxAge) return Promise.resolve(cached);
    const pending = pendingLots.get(k);
    if (pending) return pending;
    const ref = get("intraday/ticker/" + id, key, deadline).then(body => {
      const receipt = { ...lotInfo(body, symbol, kind, w), observedAt: deps.now() };
      // Suspended is not permanent. Do not keep an older NORMAL receipt or cache this status all day.
      if (receipt.suspended) lots.delete(k);
      else lots.set(k, receipt);
      return receipt;
    });
    pendingLots.set(k, ref);
    const forget = () => { if (pendingLots.get(k) === ref) pendingLots.delete(k); };
    ref.then(forget, forget);
    return ref;
  }
  function snapshot(symbol: string, tf: number, kind: Kind, w: TradingDay, key: string, deadline: number) {
    const now = deps.now(), id = symbol.split(".")[0], candleKey = w.date + ":" + symbol + ":" + kind + ":" + tf;
    let entry = candles.get(candleKey);
    if (!entry || now >= entry.expires) {
      for (const [k, e] of candles) if (now >= e.expires) candles.delete(k);
      const value = ticker(symbol, kind, w, key, deadline).then(async unit => {
        if (unit.suspended) reject("unsupported");
        const body = await get("intraday/candles/" + id + "?timeframe=" + tf + "&sort=asc", key, deadline);
        const observed = Math.floor(deps.now() / 1000);
        return { bars: parseBars(body, symbol, tf, unit.shares, w, observed), observed };
      });
      entry = { value, expires: now + 15_000 };
      candles.set(candleKey, entry);
      value.catch(() => { if (candles.get(candleKey)?.value === value) candles.delete(candleKey); });
    }
    const { value } = entry;
    return within(deadline, () => value);
  }
  const overlay = async (raw: unknown, symbol: string, interval: string, access: { isAdmin: boolean; userId?: string },
    chartDeadline = Infinity) => {
    const deadline = Math.min(chartDeadline, deps.now() + OPTIONAL_BUDGET_MS);
    let authorized = access.isAdmin;
    try {
      const { userId } = access, authorize = deps.authorizeSecondary;
      if (!authorized && (!authorize || !userId)) reject("unavailable");
      const primaryKey = access.isAdmin ? deps.key() : undefined;
      if (access.isAdmin && !primaryKey) reject("missing-key");
      const meta = obj(resultOf(raw)?.meta), tf = minutes[interval];
      if (!meta || !tf || meta.symbol !== symbol || meta.exchangeTimezoneName !== "Asia/Taipei" || meta.currency !== "TWD" ||
          !(meta.dataGranularity === interval || interval === "60m" && meta.dataGranularity === "1h")) reject("unsupported");
      const kind = quoteType(meta, symbol);
      if (!kind) reject("unsupported");
      const now = deps.now(), w = windowFor(Math.floor(now / 1000), meta, tf);
      // Use the verified server identity, not browser flags. Check every eligible
      // secondary read before key/admission/cache so a revocation also blocks a warm cache.
      if (!authorized && userId && authorize) {
        authorized = await within(deadline, signal => authorize(userId, signal));
        if (!authorized) reject("unavailable");
      }
      const key = primaryKey ?? deps.key();
      if (!key) reject("missing-key");
      const snap = await snapshot(symbol, tf, kind, w, key, deadline);
      if (w.closingAuctionOnly) {
        // Fugle documents that the exchange’s 13:30 auction makes its own native bucket.
        // Require actual lot volume from the feed; do not difference Yahoo/MIS totals or infer a fill.
        const close = snap.bars.at(-1);
        if (!close || close.time !== w.close || close.volume <= 0 || close.open !== close.close ||
          close.high !== close.close || close.low !== close.close) reject("incomplete-coverage");
      }
      return merge(raw, tf, kind, w, snap, access.isAdmin);
    } catch (e) { return annotate(raw, authorized && e instanceof Rejected ? e.reason : "unavailable", access.isAdmin && e instanceof Rejected ? e.check : undefined); }
  };
  const indexFeed = createIndexFeed({now:deps.now,key:deps.key,shared:deps.shared,within,get});
  const stockProfile = createFugleVolumeProfile({
    now: deps.now, key: deps.key,
    ticker: async (symbol, key, w, deadline) => {
      const receipt = await ticker(symbol, "stock", w, key, deadline, FORECAST_TICKER_MAX_AGE_MS);
      return { ...receipt, expires: receipt.observedAt + FORECAST_TICKER_MAX_AGE_MS };
    },
    current: (symbol, key, w, deadline) => snapshot(symbol, 5, "stock", w, key, deadline),
    prior: (id, key, from, to, deadline) => get("historical/candles/" + id + "?" +
      new URLSearchParams({ timeframe: "5", fields: "volume", sort: "asc", from, to }), key, deadline),
  });
  return Object.assign(overlay, { indexFeed, volumeProfile(params:URLSearchParams, allowed:boolean, cors:Record<string,string>) {
    if (params.get("volumeProfile") !== "fugle-index-5m-v1") return stockProfile(params,allowed,cors);
    const access = params.get("accessOnly");
    const valid = (access === null || access === "1") && [...params].length === (access === null ? 2 : 3);
    return indexFeed(valid ? params.get("symbol") ?? "" : "",null,allowed,cors,undefined,access === "1");
  } });
}
