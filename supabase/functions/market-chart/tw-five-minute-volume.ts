// A Yahoo chart's regularMarketVolume and native interval volumes are both shares, on the
// same symbol and regular session (includePrePost=false). MIS's board-lot total does NOT
// necessarily include odd lots; never use that different universe as a hard upper bound.
type Dict = Record<string, unknown>;
const obj = (v: unknown): Dict | undefined =>
  v !== null && typeof v === "object" && !Array.isArray(v)
    ? (v as Dict)
    : undefined;
const integer = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v);
const positive = (v: unknown): v is number =>
  typeof v === "number" && Number.isFinite(v) && v > 0;
const columns = ["open", "high", "low", "close", "volume"] as const;
function rows(raw: unknown, symbol: string, interval: string) {
  const results = obj(obj(raw)?.chart)?.result;
  const result = obj(Array.isArray(results) && results[0]),
    meta = obj(result?.meta);
  const quotes = obj(result?.indicators)?.quote,
    q = obj(Array.isArray(quotes) && quotes[0]);
  const times = result?.timestamp;
  if (
    !q ||
    !meta ||
    meta.symbol !== symbol ||
    meta.currency !== "TWD" ||
    meta.exchangeTimezoneName !== "Asia/Taipei" ||
    meta.dataGranularity !== interval ||
    !Array.isArray(times) ||
    !columns.every((k) => Array.isArray(q[k]))
  )
    return;
  return {
    meta,
    times: times as unknown[],
    q: q as Record<(typeof columns)[number], unknown[]>,
  };
}
const DATE = 86400,
  offset = 8 * 3600,
  open = 9 * 3600,
  close = 13.5 * 3600;
function session(time: number) {
  const day = Math.floor((time + offset) / DATE) * DATE - offset;
  return { start: day + open, end: day + close };
}

/** No size/median heuristic: a genuine large print cannot by itself trigger this guard.
 * Compare only finished, distinct buckets that are covered by the same response's timed total.
 * Returning null means there is no demonstrated contradiction (not that every bar is verified).
 */
type Bound = { stamp: number; cap: number };
function quoteBound(meta: Dict, now: number): Bound | undefined {
  const stamp = meta.regularMarketTime,
    cap = meta.regularMarketVolume;
  if (
    !integer(stamp) ||
    stamp <= 0 ||
    stamp > now ||
    !integer(cap) ||
    cap <= 0 ||
    stamp < session(stamp).start
  )
    return;
  return { stamp, cap };
}
export async function reconcileTwFiveMinuteVolume(
  raw: unknown,
  symbol: string,
  now: number,
  minuteChart: () => Promise<unknown>,
  dailyChart?: () => Promise<unknown>,
): Promise<unknown | null> {
  if (!/^\d[A-Z0-9]*\.TWO?$/.test(symbol)) return null;
  const five = rows(raw, symbol, "5m");
  if (!five) return null;
  const bySession = new Map<number, Map<number, number>>(),
    duplicates = new Set<number>();
  for (const [i, t] of five.times.entries()) {
    if (!integer(t) || t > now) continue;
    const { start, end } = session(t),
      v = five.q.volume[i];
    if (t < start || t >= end || (t - start) % 300 || !integer(v) || v < 0)
      continue;
    const day = bySession.get(start) ?? new Map<number, number>();
    if (day.has(t)) duplicates.add(start);
    day.set(t, v);
    bySession.set(start, day);
  }
  const bounds = new Map<number, Bound>();
  const recent = quoteBound(five.meta, now);
  if (recent) bounds.set(session(recent.stamp).start, recent);
  // Older bars no longer have an intraday metadata total. Suspicious shape ONLY budgets a
  // daily witness lookup, never classifies a bar. One daily request covers the whole 5m history.
  const candidates = new Set(
    [...bySession].flatMap(([start, day]) => {
      if (bounds.has(start) || duplicates.has(start)) return [];
      const values = [...day.values()]
        .filter((v) => v > 0)
        .sort((a, b) => a - b);
      return values.length >= 3 &&
        values[values.length - 1] > 20 * values[Math.floor(values.length / 2)]
        ? [start]
        : [];
    }),
  );
  if (candidates.size && dailyChart) {
    let daily: ReturnType<typeof rows>;
    try {
      daily = rows(await dailyChart(), symbol, "1d");
    } catch {
      /* No evidence to reject these sessions. */
    }
    const stamp = daily?.meta.regularMarketTime;
    if (daily && integer(stamp) && stamp > 0 && stamp <= now) {
      const latestSession = session(stamp).start,
        live = quoteBound(daily.meta, now);
      if (live && candidates.has(latestSession))
        bounds.set(latestSession, live);
      for (const [i, t] of daily.times.entries()) {
        if (!integer(t)) continue;
        const { start, end } = session(t),
          cap = daily.q.volume[i];
        // A later regular-market trade attests that this daily row is in the past.
        if (
          candidates.has(start) &&
          start < latestSession &&
          integer(cap) &&
          cap > 0
        )
          bounds.set(start, { stamp: end, cap });
      }
    }
  }
  const conflicts = [...bounds].filter(([start, { stamp, cap }]) => {
    if (duplicates.has(start)) return false;
    const day = bySession.get(start);
    return (
      day &&
      [...day].reduce((sum, [t, v]) => sum + (t + 300 <= stamp ? v : 0), 0) >
        cap
    );
  });
  if (!conflicts.length) return null;
  // Contradiction is session-wide: it doesn't tell us WHICH bucket was wrong.
  let finer: ReturnType<typeof rows>;
  try {
    finer = rows(await minuteChart(), symbol, "1m");
  } catch {
    /* preserve price bars */
  }
  const out = structuredClone(raw),
    output = rows(out, symbol, "5m")!;
  const annotations = [];
  for (const [start, { stamp, cap }] of conflicts) {
    const end = session(start).end;
    const within = (t: unknown): t is number =>
      integer(t) && t >= start && t <= end;
    const minuteRows = new Map<
      number,
      { o: number; h: number; l: number; c: number; v: number }
    >();
    let invalid = false,
      sum = 0;
    if (finer)
      for (const [i, t] of finer.times.entries()) {
        if (!within(t) || (t - start) % 60 || t + 60 > Math.min(end, stamp))
          continue;
        const [o, h, l, c, v] = columns.map((k) => finer!.q[k][i]);
        if (minuteRows.has(t)) {
          invalid = true;
          break;
        }
        if (
          !positive(o) ||
          !positive(h) ||
          !positive(l) ||
          !positive(c) ||
          h < Math.max(o, c) ||
          l > Math.min(o, c) ||
          !integer(v) ||
          v < 0
        )
          continue;
        minuteRows.set(t, { o, h, l, c, v });
        sum += v;
      }
    let restored = 0,
      unknown = 0;
    for (const [i, t] of five.times.entries()) {
      // A stale/in-progress quote cannot condemn a later bucket (or the closing auction).
      // Only the completed prefix actually compared with the time-stamped total is in dispute.
      if (!within(t) || (t - start) % 300 || t + 300 > Math.min(stamp, end))
        continue;
      output.q.volume[i] = null;
      const bucket = Array.from({ length: 5 }, (_, j) =>
        minuteRows.get(t + 60 * j),
      );
      if (
        !invalid &&
        sum <= cap &&
        (t - start) % 300 === 0 &&
        bucket.every((x) => x !== undefined)
      ) {
        const ohlc = [
          bucket[0].o,
          Math.max(...bucket.map((x) => x.h)),
          Math.min(...bucket.map((x) => x.l)),
          bucket[4].c,
        ];
        if (
          ohlc.every((p, k) => {
            const other = five.q[columns[k]][i];
            return (
              positive(other) && Math.abs(p - other) <= 1e-6 * Math.max(1, p)
            );
          })
        ) {
          output.q.volume[i] = bucket.reduce((n, x) => n + x.v, 0);
          restored++;
          continue;
        }
      }
      unknown++;
    }
    annotations.push({ session: start, restored, unknown });
  }
  output.meta.atlasFiveMinuteVolumes = annotations;
  return out;
}
