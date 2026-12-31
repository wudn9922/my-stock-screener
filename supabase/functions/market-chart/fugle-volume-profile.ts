// A separate, owner-authorized stock-volume dataset. Nothing in this path reads Yahoo,
// MIS, daily candles, odd lots or chart display rows. All times are Unix seconds.
interface VolumeRow { time: number; volume: number }
interface HistoricalRows { rows: VolumeRow[]; untrustedDates: string[] }
interface DayWindow { date: string; open: number; close: number }
interface Snapshot { observed: number; bars: Array<VolumeRow & {open: number; high: number; low: number; close: number}> }
interface ProfileDeps {
  now(): number; key(): string | undefined;
  ticker(symbol: string, key: string, w: DayWindow, deadline: number): Promise<{ shares: number; suspended: boolean; expires: number }>;
  current(symbol: string, key: string, w: DayWindow, deadline: number): Promise<Snapshot>;
  prior(id: string, key: string, from: string, to: string, deadline: number): Promise<unknown>;
}

const dayMs = 86_400_000;
const lookbackDays = 45; // One bounded request, ending YESTERDAY. No daily or adjusted series.
const taipeiDate = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit" });
const taipeiMidnight = (day: string) => Date.parse(day + "T00:00:00+08:00");
function dayWindow(day: string): DayWindow {
  const open = taipeiMidnight(day) / 1000 + 9 * 3600;
  return { date: day, open, close: open + 270 * 60 };
}
const stock = /^[1-9]\d{3}\.TWO?$/;
const timestamp = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:\+08:00|Z)$/;
function dict(raw: unknown) {
  return raw !== null && typeof raw === "object" && !Array.isArray(raw) ? raw as Record<string, unknown> : undefined;
}
function invalid(): never { throw new Error("unavailable"); }

/** Fugle does not publish a 13:25 regular bucket: its 13:30 single closing match
 * occupies the estimator's last slot. Never create that slot from a clock or daily total. */
function onNativeGrid(time: number, w: DayWindow) {
  return Number.isSafeInteger(time) && time >= w.open && time <= w.close &&
    (time - w.open) % 300 === 0 && time !== w.close - 300;
}
function canonicalStart(time: number, w: DayWindow, volume: number) {
  if (!onNativeGrid(time, w) || !Number.isSafeInteger(volume) || volume < 0) invalid();
  if (time === w.close && volume === 0) return null;
  return time === w.close ? time - 300 : time;
}

/** Historical candle identity: type/market can be omitted by the historical endpoint,
 * but exchange, symbol and native 5m timeframe must match; supplied fields must agree. */
function priorRows(raw: unknown, symbol: string, from: string, to: string, shares: number): HistoricalRows {
  const r = dict(raw), otc = symbol.endsWith(".TWO");
  if (!r || r.symbol !== symbol.split(".")[0] || r.exchange !== (otc ? "TPEx" : "TWSE") ||
      r.type !== undefined && r.type !== "EQUITY" || r.market !== undefined &&
      !(otc ? r.market === "OTC" : r.market === "TSE" || r.market === "TIB") ||
      r.timeframe !== "5" || r.sort !== "asc" || !Array.isArray(r.data) || r.data.length > 55 * lookbackDays) invalid();
  const rows: VolumeRow[] = [], untrusted = new Set<string>();
  let previousMs = -Infinity, firstDayRow = 0, w: DayWindow | undefined;
  for (const item of r.data) {
    const b = dict(item);
    if (!b || typeof b.date !== "string" || !timestamp.test(b.date) || typeof b.volume !== "number" ||
        !Number.isSafeInteger(b.volume) || b.volume < 0) invalid();
    const timeMs = Date.parse(b.date);
    if (!Number.isSafeInteger(timeMs) || timeMs <= previousMs) invalid();
    previousMs = timeMs;
    const day = taipeiDate.format(timeMs);
    const dateInStamp = b.date.endsWith("Z") ? new Date(timeMs).toISOString().slice(0, 10) : day;
    // Date.parse normalizes impossible dates; never misattribute them to another session.
    if (dateInStamp !== b.date.slice(0, 10) || day < from || day > to) invalid();
    if (w?.date !== day) { w = dayWindow(day); firstDayRow = rows.length; }
    const volume = b.volume * shares;
    if (!Number.isSafeInteger(volume)) invalid();
    // A valid sub-second or midnight observation is still off the native grid.
    const time = timeMs / 1000;
    if (!onNativeGrid(time, w)) {
      // A grid conflict makes this whole session unsafe, even with a valid 13:30 row.
      // The date's rows are the contiguous tail (strictly ordered above). Keep
      // validating all input, including subsequent rows on this quarantined date.
      rows.length = firstDayRow;
      untrusted.add(day);
      continue;
    }
    const start = canonicalStart(time, w, volume);
    if (start !== null && !untrusted.has(day)) rows.push({ time: start, volume });
  }
  return { rows, untrustedDates: [...untrusted] };
}

function currentRows(snapshot: Snapshot, w: DayWindow) {
  const sourceTime = snapshot.bars.at(-1)?.time ?? -Infinity;
  const rows: VolumeRow[] = [];
  for (const b of snapshot.bars) {
    const start = canonicalStart(b.time, w, b.volume);
    if (start === null) continue;
    if (b.time === w.close && (b.open !== b.close || b.high !== b.close || b.low !== b.close)) invalid();
    // Retrieval time alone can't close a delayed final candle. A later observed bar
    // or the actual native closing match is the watermark.
    if (start + 300 <= Math.min(sourceTime, snapshot.observed)) rows.push({ time: start, volume: b.volume });
  }
  return rows;
}

const SLOTS = 54;
/** Fugle builds candles from trades: a five-minute interval without one has no row at all, never a
 * zero. Checked 2026-12-31 on 22 stocks over 32 sessions: no zero row anywhere, and the five-minute
 * totals of sessions with gaps match the daily volume as closely as those without. So a gap between
 * received rows is an explicit zero. Two exceptions stay unknown: a gap too long to tell from a halt
 * or an outage, and a missing closing match on a stock that otherwise trades in every interval. */
function withQuietSlots(rows: VolumeRow[], w: DayWindow, end: number, thin: boolean): VolumeRow[] {
  const longest = thin ? 18 : 6, filled: VolumeRow[] = [];
  let next = w.open;
  for (const time of [...rows.map(r => r.time), end]) {
    if ((time - next) / 300 > longest) return rows;
    for (; next < time; next += 300) filled.push({ time: next, volume: 0 });
    const row = rows.find(r => r.time === time);
    if (row) { filled.push(row); next = time + 300; }
  }
  return !thin && rows.at(-1)!.time !== end - 300 ? rows : filled;
}
function withQuietIntervals(prior: VolumeRow[], current: VolumeRow[], today: DayWindow): VolumeRow[] {
  const days = new Map<string, VolumeRow[]>();
  for (const row of prior) {
    const day = taipeiDate.format(row.time * 1000), rows = days.get(day);
    if (rows) rows.push(row); else days.set(day, [row]);
  }
  const thin = days.size > 0 && prior.length < 0.95 * SLOTS * days.size;
  const past = [...days].flatMap(([day, rows]) => {
    const w = dayWindow(day);
    return withQuietSlots(rows, w, w.close, thin);
  });
  // Today ends at the last received row; nothing is assumed about the time since.
  return [...past, ...(current.length ? withQuietSlots(current, today, current.at(-1)!.time + 300, thin) : [])];
}

interface Entry<T> { value: Promise<T>; expires: number }
function bounded<T>(map: Map<string, Entry<T>>, key: string, now: number, ttl: number, load: () => Promise<T>,
  expiresAt?: (value: T) => number) {
  const hit = map.get(key);
  if (hit && now < hit.expires) return hit.value;
  for (const [k, entry] of map) if (now >= entry.expires) map.delete(k);
  while (map.size >= 24) map.delete(map.keys().next().value!);
  const entry = { value: load(), expires: now + ttl };
  map.set(key, entry);
  // Negative cache, too: a failed upstream isn't polled repeatedly; never return an older success on error.
  entry.value.then(value => {
    if (expiresAt) entry.expires = Math.min(entry.expires, expiresAt(value));
  }, () => { entry.expires = Math.min(entry.expires, now + 300_000); });
  return entry.value;
}

export function createFugleVolumeProfile(deps: ProfileDeps) {
  const history = new Map<string, Entry<HistoricalRows>>();
  const present = new Map<string, Entry<{
    observed: number; rows: VolumeRow[]; suspended: boolean; shares: number; tickerExpires: number;
  }>>();
  return async function respond(params: URLSearchParams, allowed: boolean, cors: Record<string, string>): Promise<Response> {
    const json = (body: unknown, status = 200) => Response.json(body, { status, headers: {
      ...cors, "Cache-Control": "private, no-store", Vary: "X-Atlas-Token, Authorization, Origin",
      ...(status === 503 ? { "Retry-After": "60" } : {}),
    } });
    if (!allowed) return json({ status: "unavailable" }, 403);
    const symbol = params.get("symbol") ?? "", accessOnly = params.get("accessOnly");
    if (!stock.test(symbol) || params.get("volumeProfile") !== "fugle-5m-v1" ||
      accessOnly !== null && accessOnly !== "1" || [...params].length !== (accessOnly === null ? 2 : 3))
      return json({ status: "invalid" }, 400);
    if (accessOnly === "1") return json({ version: 1, symbol, authorized: true }); // No key, admission, candles or cache.
    const key = deps.key(); // only after both the fresh credential and current private grant
    if (!key) return json({ status: "unavailable" }, 503);
    const now = deps.now(), date = taipeiDate.format(now), w = dayWindow(date);
    const cacheKey = date + ":" + symbol, deadline = now + 11_000;
    try {
      const current = await bounded(present, cacheKey, now, 60_000, async () => {
        const spec = await deps.ticker(symbol, key, w, deadline);
        // Historical Fugle ordinary-share 5m volumes are in standard 1,000-share lots.
        // Never apply a current non-standard lot size retrospectively.
        if (spec.shares !== 1000) invalid();
        const tickerExpires = spec.expires;
        if (spec.suspended || deps.now() / 1000 < w.open)
          return { suspended: spec.suspended, shares: spec.shares, observed: Math.floor(deps.now() / 1000), rows: [], tickerExpires };
        const snapshot = await deps.current(symbol, key, w, deadline);
        return { suspended: false, shares: spec.shares, observed: snapshot.observed, rows: currentRows(snapshot, w), tickerExpires };
      }, value => value.tickerExpires);
      const midnight = taipeiMidnight(date), from = taipeiDate.format(midnight - lookbackDays * dayMs);
      const to = taipeiDate.format(midnight - dayMs);
      let prior: HistoricalRows = { rows: [], untrustedDates: [] }, historyUnavailable = false;
      try {
        prior = await bounded(history, cacheKey, now, midnight + dayMs - now, async () => priorRows(
          await deps.prior(symbol.split(".")[0], key, from, to, deadline), symbol, from, to, current.shares,
        ));
      } catch { historyUnavailable = true; } // keep only verified current volume
      const respondedAt = deps.now();
      if (respondedAt >= current.tickerExpires || taipeiDate.format(respondedAt) !== date) invalid();
      const last = current.rows.at(-1);
      return json({ version: 1, source: "fugle-tw-regular-lot-5m", symbol, date, unit: "shares",
        asOf: current.observed, completedThrough: last ? last.time + 300 : null, bars: withQuietIntervals(prior.rows, current.rows, w),
        ...(prior.untrustedDates.length ? { untrustedDates: prior.untrustedDates } : {}),
        ...(current.suspended ? { tradingHalted: true } : {}), ...(historyUnavailable ? { historyUnavailable: true } : {}),
      });
    } catch { return json({ status: "unavailable" }, 503); }
  };
}
