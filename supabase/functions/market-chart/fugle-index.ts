// Index-only adapter. No lot sizes, stock price ticks or Yahoo quantities enter this series.
type Dict = Record<string, unknown>;
type Day = { date: string; open: number; close: number };
const specs = {
  "^TWII": { id: "IX0001", exchange: "TWSE", market: "TSE" },
  "^TWOII": { id: "IX0043", exchange: "TPEx", market: "OTC" },
} as const;
type IndexSymbol = keyof typeof specs;
export const indexSymbol = (symbol: string): symbol is IndexSymbol => Object.hasOwn(specs, symbol);
const money = { metric: "turnover", unit: "TWD" } as const;
const prices = ["open", "high", "low", "close"] as const;
type Candle = Record<(typeof prices)[number], number> & { time: number; turnover: number };
type Series = typeof money & {
  symbol: IndexSymbol;
  date: string;
  bars: Candle[];
  completedThrough: number | null;
  asOf: number;
};
type Reason =
  | "identity"
  | "grid"
  | "unit-mismatch"
  | "incomplete-coverage"
  | "cross-check"
  | "wrong-date"
  | "outside-session"
  | "timeout"
  | "rate-limit"
  | "unavailable"
  | "missing-key";
class Refusal extends Error {
  constructor(readonly code: Reason) {
    super(code);
  }
}
function refuse(code: Reason): never {
  throw new Refusal(code);
}
function reason(e: unknown): Reason {
  if (e instanceof Refusal) return e.code;
  if (e instanceof Error && (e.message === "timeout" || e.message === "rate-limit" || e.message === "outside-session"))
    return e.message;
  return "unavailable";
}
const dict = (v: unknown) => (v && typeof v === "object" && !Array.isArray(v) ? (v as Dict) : undefined);
const positive = (x: unknown): x is number => typeof x === "number" && Number.isSafeInteger(x) && x > 0;
const dateOf = (seconds: number) => new Date((seconds + 28800) * 1000).toISOString().slice(0, 10);
function session(date: string) {
  const open = Date.parse(date + "T09:00:00+08:00") / 1000;
  return { date, open, close: open + 16200 };
}
function identity(raw: unknown, symbol: IndexSymbol, day?: Day) {
  const r = dict(raw),
    spec = specs[symbol];
  // Historical type can be omitted upstream. Without affirmative INDEX evidence we cannot prove units.
  if (
    !r ||
    r.symbol !== spec.id ||
    r.type !== "INDEX" ||
    r.exchange !== spec.exchange ||
    (r.market !== undefined && r.market !== spec.market) ||
    (r.tradingCurrency !== undefined && r.tradingCurrency !== "TWD")
  )
    refuse("identity");
  if (day && r.date !== day.date) {
    // The index ticker can still refer to the last session on a holiday.
    if (
      symbol === "^TWOII" &&
      typeof r.date === "string" &&
      /^\d{4}-\d{2}-\d{2}$/.test(r.date) &&
      r.date < day.date &&
      Number.isFinite(Date.parse(r.date)) &&
      dateOf(session(r.date).open) === r.date
    )
      refuse("outside-session");
    refuse("wrong-date");
  }
  return r;
}
function candle(raw: unknown): Candle {
  const b = dict(raw);
  if (!b || typeof b.date !== "string" || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?(?:Z|\+08:00)$/.test(b.date))
    refuse("grid");
  const time = Date.parse(b.date) / 1000;
  if (!Number.isSafeInteger(time) || dateOf(time) !== b.date.slice(0, 10)) refuse("wrong-date");
  if (!prices.every((k) => typeof b[k] === "number" && Number.isFinite(b[k]) && b[k] > 0))
    refuse("incomplete-coverage");
  const { open, high, low, close } = b as Record<(typeof prices)[number], number>;
  if (low > Math.min(open, close) || high < Math.max(open, close)) refuse("grid");
  if (typeof b.volume !== "number" || !Number.isSafeInteger(b.volume) || b.volume < 0) refuse("unit-mismatch");
  return { time, open, high, low, close, turnover: b.volume };
}
function rows(raw: unknown, symbol: IndexSymbol, day?: Day) {
  const r = identity(raw, symbol, day);
  if (
    r.timeframe !== "5" ||
    (day ? r.sort !== undefined && r.sort !== "asc" : r.sort !== "asc") ||
    r.adjusted === true
  )
    refuse("identity");
  if (day && symbol === "^TWOII" && Array.isArray(r.data) && !r.data.length) refuse("outside-session");
  if (!Array.isArray(r.data) || !r.data.length || r.data.length > (day ? 55 : 45 * 55)) refuse("incomplete-coverage");
  return r.data.map(candle);
}
function append(group: Candle[], b: Candle, start: number) {
  const last = group.at(-1);
  if (last && last.time === start) {
    last.high = Math.max(last.high, b.high);
    last.low = Math.min(last.low, b.low);
    last.close = b.close;
    last.turnover += b.turnover;
    if (!Number.isSafeInteger(last.turnover)) refuse("unit-mismatch");
  } else group.push({ ...b, time: start });
}
// The stock auction convention isn't documented for indices. Preserve every observed amount
// exactly once. Fold a distinct 13:30 print into the last interval, with or without 13:25.
function canonical(input: Candle[], day: Day) {
  const bars: Candle[] = [];
  for (const [i, b] of input.entries()) {
    if (b.time < day.open || b.time > day.close || b.time % 300 || (i && input[i - 1].time >= b.time)) refuse("grid");
    if (b.time !== day.open + i * 300 && !(i === 53 && b.time === day.close)) refuse("incomplete-coverage");
    append(bars, b, Math.min(b.time, day.close - 300));
  }
  return bars;
}
function current(raw: unknown, quote: unknown, symbol: IndexSymbol, day: Day, now: number): Series {
  const input = rows(raw, symbol, day);
  const q = identity(quote, symbol, day),
    total = dict(q.total);
  if (q.market !== specs[symbol].market || q.isTrial === true || dict(q.tradingHalt)?.isHalted === true)
    refuse("identity");
  const last = input.at(-1)!;
  if (last.time > now || dateOf(last.time) !== day.date) refuse("wrong-date");
  const bars = canonical(input, day);
  if (!total || !positive(total.time)) refuse("incomplete-coverage");
  const at = Math.floor(total.time / 1_000_000); // Fugle quote timestamps are microseconds.
  if (at < day.open || at > now + 5 || dateOf(at) !== day.date) refuse("wrong-date");
  if (
    at < Math.min(now, day.close) - 90 ||
    (Math.abs(Math.min(at, day.close) - last.time) > 305 && !(last.time === day.close - 600 && at < day.close))
  )
    refuse("incomplete-coverage");
  const sum = bars.reduce((n, b) => n + b.turnover, 0);
  // Include the forming bar in this check only. A pair of near-simultaneous REST reads
  // may straddle trades. After the close require agreement to one basis point.
  const closing = at >= day.close && now >= day.close;
  if (
    !positive(sum) ||
    !positive(total.tradeValue) ||
    !positive(total.tradeVolume) ||
    total.tradeValue <= 2 * total.tradeVolume ||
    Math.abs(sum / total.tradeValue - 1) > (closing ? 0.0001 : 0.01)
  )
    refuse("unit-mismatch");
  const price = q.closePrice ?? q.lastPrice;
  if (
    price !== undefined &&
    (typeof price !== "number" ||
      !Number.isFinite(price) ||
      Math.abs(price - last.close) > Math.max(0.01, last.close * (closing ? 0.0001 : 0.001)))
  )
    refuse("cross-check");
  const final =
    closing &&
    q.isDelayedClose !== true &&
    ((last.time === day.close && last.turnover > 0) ||
      (last.time === day.close - 300 && q.isClose === true && last.turnover > 0));
  // Without a closing witness the last observed bucket remains provisional, even hours later.
  const completedThrough = final ? day.close : Math.min(last.time, day.close - 300);
  return {
    ...money,
    symbol,
    date: day.date,
    bars,
    asOf: now,
    completedThrough: completedThrough > day.open ? completedThrough : null,
  };
}
function history(raw: unknown, symbol: IndexSymbol, from: string, to: string) {
  const groups = new Map<string, Candle[]>();
  let previous = 0;
  for (const b of rows(raw, symbol)) {
    const date = dateOf(b.time);
    if (date < from || date > to) refuse("wrong-date");
    if (b.time <= previous) refuse("grid");
    previous = b.time;
    const group = groups.get(date) ?? [];
    group.push(b);
    groups.set(date, group);
  }
  const bars: Candle[] = [];
  for (const [date, group] of groups) {
    const w = session(date);
    // A short or incomplete day is never stretched to a full day. The estimator applies
    // the market calendar, special-day and reference-date rules to the remaining days.
    if (group.at(-1)!.time !== w.close || group.length < 54 || !group.at(-1)!.turnover) continue;
    bars.push(...canonical(group, w));
  }
  if (!bars.length) refuse("incomplete-coverage");
  return bars;
}

// Same-clock prefixes remove the intraday volume curve. This is a scale guard, not
// a substitute for the quote check: even an entire history in thousands must fail.
function checkScale(history: Candle[], completed: Candle[]) {
  if (!completed.length) refuse("incomplete-coverage");
  const sum = (bars: Candle[]) => bars.reduce((n, b) => n + b.turnover, 0);
  const totals: number[] = [],
    prefixes: number[] = [];
  for (let i = 0; i < history.length; i += 54) totals.push(sum(history.slice(i, i + 54)));
  const typical = totals.sort((a, b) => a - b)[Math.floor(totals.length / 2)];
  if (!positive(typical) || totals.some((n) => !positive(n) || n < typical / 20 || n > typical * 20))
    refuse("unit-mismatch");
  for (let i = 0; i < history.length; i += 54) prefixes.push(sum(history.slice(i, i + completed.length)));
  const median = prefixes.sort((a, b) => a - b)[Math.floor(prefixes.length / 2)];
  if (
    !positive(median) ||
    [...prefixes, sum(completed)].some((n) => !positive(n) || n < median / 20 || n > median * 20)
  )
    refuse("unit-mismatch");
}

export type IndexCacheRpc = (args: Record<string, unknown>, signal: AbortSignal) => Promise<unknown>;
type Deps = {
  now(): number;
  key(): string | undefined;
  get(path: string, key: string, deadline: number): Promise<unknown>;
  shared?: IndexCacheRpc;
  within<T>(deadline: number, load: (signal: AbortSignal) => Promise<T>): Promise<T>;
};
type Kind = "ticker" | "live" | "history";
type Cached = Series | Candle[] | true;
function cache(deps: Deps) {
  const local = new Map<string, { until: number; value: Promise<Cached> }>();
  return async function read<T extends Cached>(
    symbol: IndexSymbol,
    day: Day,
    kind: Kind,
    deadline: number,
    load: () => Promise<T>,
  ): Promise<T> {
    const now = deps.now(),
      k = symbol + ":" + kind,
      rpc = deps.shared;
    const hit = local.get(k);
    if (hit && now < hit.until) return deps.within(deadline, () => hit.value as Promise<T>);
    const midnight = (day.open + 15 * 3600) * 1000;
    const entry = {
      until: Math.min(midnight, kind === "live" ? now + 60000 : midnight),
      value: Promise.resolve(true) as Promise<Cached>,
    };
    const work = async (): Promise<T> => {
      if (!rpc) return load(); // injected offline adapter
      const args = { instrument: specs[symbol].id, channel: kind, trading_day: day.date };
      const call = (extra: Dict) => deps.within(deadline, (signal) => rpc({ ...args, ...extra }, signal));
      let slot = dict(await call({}));
      // Chart and forecast may arrive at separate isolates together. Wait for the
      // holder to publish, never start another upstream request on a pending lease.
      for (const delay of [150, 300, 600, 900, 1200, 1500, 1800, 2100]) {
        if (slot?.receipt !== null || deps.now() + delay >= deadline) break;
        await new Promise((resolve) => setTimeout(resolve, delay));
        slot = dict(await call({}));
      }
      if (!slot) refuse("unavailable");
      if (typeof slot.lease !== "string") {
        // Never extend another worker's TTL locally.
        entry.until = now;
        const receipt = dict(slot.receipt);
        if (!receipt) refuse("unavailable");
        if (receipt.reason) refuse(safeCode(receipt.reason));
        if (
          receipt.metric !== "turnover" ||
          receipt.unit !== "TWD" ||
          receipt.symbol !== symbol ||
          receipt.date !== day.date ||
          receipt.kind !== kind
        )
          refuse("identity");
        return receipt.value as T;
      }
      let value: T;
      try {
        value = await load();
      } catch (e) {
        await call({ token: slot.lease, payload: { reason: reason(e) } }).catch(() => null);
        throw e;
      }
      if ((await call({ token: slot.lease, payload: { ...money, symbol, date: day.date, kind, value } })) !== true)
        refuse("unavailable");
      return value;
    };
    entry.value = work().catch((error) => {
      // A failed owner gets a bounded negative cache. A follower never extends the SQL lease.
      if (kind === "history") entry.until = Math.min(entry.until, deps.now() + 600_000);
      if (kind === "ticker") entry.until = Math.min(entry.until, now + 60000);
      throw error;
    });
    local.set(k, entry);
    return deps.within(deadline, () => entry.value as Promise<T>);
  };
}
function safeCode(code: unknown): Reason {
  switch (code) {
    case "identity":
    case "grid":
    case "unit-mismatch":
    case "incomplete-coverage":
    case "cross-check":
    case "wrong-date":
    case "outside-session":
    case "timeout":
    case "rate-limit":
      return code;
    default:
      return "unavailable";
  }
}

type ClosePair = { time: number; close: number };
function median(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b),
    half = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[half] : (sorted[half - 1] + sorted[half]) / 2;
}
// Compare completed closes only. Boundary prints can move an individual close
// (and the open/high/low) without changing the price scale or session alignment.
function verifyCloses(pairs: ClosePair[], today: Map<number, Candle>, step: number, through: number) {
  if (!pairs.length) return;
  const error = (price: number, ref: number) => Math.abs(price - ref) / ref;
  const errors = pairs.map(({ time, close }) => error(close, today.get(time)!.close));
  if (median(errors) > 0.0002 || errors.filter((e) => e <= 0.0003).length < Math.ceil((pairs.length * 2) / 3))
    refuse("cross-check");

  // Even a quiet trend can hide a one-slot shift inside a level tolerance.
  // Require repeated, material improvement on the same completed pairs. Flat
  // prices cannot distinguish a shift, so ties never count as evidence.
  for (const offset of [-step, step]) {
    const same: number[] = [],
      shifted: number[] = [];
    let wins = 0;
    for (const [i, { time, close }] of pairs.entries()) {
      const next = today.get(time + offset);
      if (!next || next.time + step > through) continue;
      const alt = error(close, next.close);
      same.push(errors[i]);
      shifted.push(alt);
      if (errors[i] > 2 * alt && errors[i] * next.close >= 0.01) wins++;
    }
    if (wins >= 2 && wins >= same.length * 0.75 && median(shifted) * 2 < median(same)) refuse("cross-check");
  }
}

function chart(series: Series, interval: string, prior: Candle[], yahoo?: unknown, historical = false) {
  const { symbol, date, asOf, completedThrough } = series,
    w = session(date);
  const step = Number(interval.slice(0, -1)) * 60;
  const aggregated: Candle[] = [];
  for (const b of [...prior, ...series.bars]) {
    const start = session(dateOf(b.time)).open;
    append(aggregated, b, start + Math.floor((b.time - start) / step) * step);
  }
  const today = new Map(aggregated.filter((b) => b.time >= w.open).map((b) => [b.time, b]));
  const timestamps: number[] = [];
  const columns: Record<string, (number | null)[]> = { open: [], high: [], low: [], close: [], volume: [] };
  function add(t: number, b: Dict) {
    timestamps.push(t);
    for (const k of prices) columns[k].push(b[k] as number | null);
    columns.volume.push(null); // this chart's volume column is reserved for shares
  }
  const pairs: ClosePair[] = [];
  if (yahoo !== undefined) {
    const results = dict(dict(yahoo)?.chart)?.result;
    const r = Array.isArray(results) && results.length === 1 ? dict(results[0]) : undefined;
    const m = dict(r?.meta),
      times = r?.timestamp,
      quotes = dict(r?.indicators)?.quote;
    const q = Array.isArray(quotes) && quotes.length === 1 ? dict(quotes[0]) : undefined;
    if (
      !m ||
      m.symbol !== symbol ||
      m.instrumentType !== "INDEX" ||
      m.currency !== "TWD" ||
      m.exchangeTimezoneName !== "Asia/Taipei" ||
      !(m.dataGranularity === interval || (interval === "60m" && m.dataGranularity === "1h")) ||
      !Array.isArray(times) ||
      !q ||
      !prices.every((k) => Array.isArray(q[k]) && q[k].length === times.length)
    )
      refuse("identity");
    const regular = dict(dict(m.currentTradingPeriod)?.regular);
    const covered = Math.max(...times.filter((t) => positive(t) && t <= asOf), 0);
    for (const [i, t] of times.entries()) {
      if (!positive(t) || t > asOf + 60 || (i && times[i - 1] >= t)) refuse("grid");
      const row = Object.fromEntries(prices.map((k) => [k, (q[k] as unknown[])[i]]));
      if (prices.every((k) => row[k] == null)) continue;
      if (t < w.open - 9 * 3600) {
        add(t, row);
        continue;
      }
      if (t > asOf || t < w.open || t >= w.close || (t - w.open) % step) continue;
      if (regular && (regular.start !== w.open || regular.end !== w.close)) refuse("wrong-date");
      if (Math.min(t + step, w.close) > Math.min(covered, completedThrough ?? 0)) continue;
      if (!today.has(t)) refuse("incomplete-coverage");
      const price = row.close;
      if (typeof price !== "number" || !Number.isFinite(price) || price <= 0) refuse("cross-check");
      pairs.push({ time: t, close: price });
    }
    // A null print is not evidence of a shifted clock. Check the grid itself.
    if (pairs.length && !times.includes(w.open)) refuse("grid");
    verifyCloses(pairs, today, step, completedThrough ?? 0);
  }
  const overlaps = pairs.length;
  for (const b of aggregated) add(b.time, b);
  const last = aggregated.at(-1)!;
  return {
    chart: {
      error: null,
      result: [
        {
          meta: {
            symbol,
            currency: "TWD",
            exchangeTimezoneName: "Asia/Taipei",
            instrumentType: "INDEX",
            dataGranularity: interval,
            currentTradingPeriod: { regular: { start: w.open, end: w.close } },
            atlasRealtime: historical ? "fugle-history" : "fugle",
            ...(historical ? { atlasLastTradingDate: date } : {}),
            atlasRealtimeVerified: overlaps > 0,
            atlasRealtimeCheck: { verified: overlaps > 0, overlapBars: overlaps },
            atlasRealtimeObservedAt: asOf,
            atlasRealtimeFormingAt: completedThrough === w.close ? null : last.time,
            atlasRealtimeVolumeComparable: false,
            ...money,
          },
          timestamp: timestamps,
          indicators: { quote: [columns] },
        },
      ],
    },
  };
}

export function createIndexFeed(deps: Deps) {
  const read = cache(deps);
  return async (
    symbol: string,
    interval: string | null,
    allowed: boolean,
    cors: Record<string, string>,
    yahoo?: () => Promise<unknown>,
    accessOnly = false,
  ) => {
    const json = (data: unknown, status = 200) =>
      Response.json(data, {
        status,
        headers: { ...cors, "Cache-Control": "private, no-store", Vary: "X-Atlas-Token, Authorization, Origin" },
      });
    if (!allowed) return json({ status: "unavailable" }, 403);
    if (!indexSymbol(symbol) || (interval !== null && !["5m", "15m", "30m", "60m"].includes(interval)))
      return json({ status: "invalid", reason: "identity" }, 400);
    if (accessOnly) return json({ version: 1, symbol, authorized: true });
    try {
      const now = deps.now(),
        day = session(dateOf(now / 1000)),
        id = specs[symbol].id;
      const deadline = now + 11000;
      const outside = now / 1000 < day.open || [0, 6].includes(new Date(day.open * 1000).getUTCDay());
      const canShowHistory = symbol === "^TWOII" && interval !== null;
      if (outside && !canShowHistory) refuse("outside-session");
      const key = deps.key();
      if (!key) refuse("missing-key");
      const get = (path: string) => deps.get(path, key, deadline);
      const prior = () =>
        read(symbol, day, "history", deadline, async () => {
          const from = dateOf(day.open - 45 * 86400),
            to = dateOf(day.open - 86400);
          const params = new URLSearchParams({
            timeframe: "5",
            fields: "open,high,low,close,volume",
            sort: "asc",
            from,
            to,
          });
          return history(await get("historical/candles/" + id + "?" + params), symbol, from, to);
        });
      const historicalChart = async () => {
        const bars = await prior();
        const date = dateOf(bars.at(-1)!.time);
        const close = session(date).close;
        if (date >= day.date || dateOf(deps.now() / 1000) !== day.date) refuse("wrong-date");
        return json(
          chart(
            { ...money, symbol, date, bars, asOf: close, completedThrough: close },
            interval!,
            [],
            undefined,
            true,
          ),
        );
      };
      if (outside) return await historicalChart();
      let live: Series;
      try {
        live = await read(symbol, day, "live", deadline, async () => {
          await read(symbol, day, "ticker", deadline, async () => {
            const ticker = identity(await get("intraday/ticker/" + id), symbol, day);
            if (ticker.securityStatus !== undefined && ticker.securityStatus !== "NORMAL") refuse("identity");
            // If hours are supplied, never normalize a short session onto the regular grid.
            if (
              (ticker.openTime !== undefined &&
                !["0900", "09:00", "090000", "09:00:00"].includes(String(ticker.openTime))) ||
              (ticker.closeTime !== undefined &&
                !["1330", "13:30", "133000", "13:30:00"].includes(String(ticker.closeTime)))
            )
              refuse("grid");
            return true as const;
          });
          const [raw, quote] = await Promise.all([
            get("intraday/candles/" + id + "?timeframe=5&sort=asc"),
            get("intraday/quote/" + id),
          ]);
          return current(raw, quote, symbol, day, Math.floor(deps.now() / 1000));
        });
      } catch (e) {
        if (canShowHistory && reason(e) === "outside-session") return await historicalChart();
        throw e;
      }
      let result;
      if (interval) {
        // TPEx does not have a Yahoo intraday chart. An unavailable lookback must not
        // invent any older prices or prevent display of the verified current session.
        const older = symbol === "^TWOII" ? await prior().catch(() => []) : [];
        const source = yahoo && symbol === "^TWII" ? await deps.within(deadline, () => yahoo()) : undefined;
        result = chart(live, interval, older, source);
      } else {
        const historical = await prior();
        // A verified session may be charted without enough days for an estimate.
        if (historical.length < 15 * 54) refuse("incomplete-coverage");
        const completed = live.bars.filter((b) => b.time + 300 <= (live.completedThrough ?? 0));
        checkScale(historical, completed);
        result = {
          version: 1,
          source: "fugle-index-5m",
          ...live,
          bars: [...historical, ...completed].map(({ time, turnover }) => ({ time, turnover })),
        };
      }
      if (dateOf(deps.now() / 1000) !== day.date) refuse("wrong-date");
      return json(result);
    } catch (e) {
      return json({ status: "unavailable", reason: reason(e) }, 503);
    }
  };
}
