// Native five-minute and daily volumes can cover different kinds of trades. A Yahoo
// session bound proves a series discrepancy, not a bad trade or the size of a block.
type Dict = Record<string, unknown>;
const obj = (v: unknown): Dict | undefined =>
  v !== null && typeof v === "object" && !Array.isArray(v)
    ? (v as Dict)
    : undefined;
const integer = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v);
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
    const prices = [
      five.q.open[i],
      five.q.high[i],
      five.q.low[i],
      five.q.close[i],
    ];
    // Ignore unrenderable rows: a volume attached to an absent price bar cannot be attributed.
    if (
      !prices.every(
        (p): p is number =>
          typeof p === "number" && Number.isFinite(p) && p > 0,
      ) ||
      prices[1] < Math.max(prices[0], prices[3]) ||
      prices[2] > Math.min(prices[0], prices[3])
    )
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
  // A disagreement is not proof of a bad trade. Never rewrite, rescale or drop Yahoo bars.
  // Multiple different buckets could individually explain the same excess. In that case
  // (or if no single bucket explains it), we know only that the session cannot be compared.
  const annotations = [];
  for (const [start, { stamp, cap }] of bounds) {
    if (duplicates.has(start)) continue;
    const completed = [...(bySession.get(start) ?? [])].filter(
      ([t]) => t + 300 <= stamp,
    );
    const sum = completed.reduce((n, [, v]) => n + v, 0);
    if (!Number.isSafeInteger(sum) || sum <= cap) continue;
    const candidates = completed.filter(([, v]) => sum - v <= cap);
    annotations.push({
      session: start,
      suspectAt: candidates.length === 1 ? candidates[0][0] : null,
    });
  }
  if (!annotations.length) return null;
  const out = structuredClone(raw);
  rows(out, symbol, "5m")!.meta.atlasFiveMinuteVolumeConflicts = annotations;
  return out;
}
