import type { BarResult } from "./MarketDataProvider";
import { getMarketProfile, sessionDate } from "./MarketProfile";
import type { MarketCalendarStore } from "./MarketCalendar";
import { worldAssetFor } from "./worldAssets";

export type SameTimeVolume =
  | { status: "unavailable"; reason: string; volumeUnverified?: true }
  | {
      status: "ok";
      ratio: number;
      currentVolume: number;
      previousVolume: number;
      date: string;
      previousDate: string;
      previousSessionVerified?: boolean;
      cutoff: string;
      delayMinutes?: number;
      source: string;
      stale: boolean;
    };
/** Five-minute regular-session buckets only. Incomplete current buckets never enter either sum. */
export function sameTimeVolume(
  result: BarResult,
  symbol: string,
  now = Date.now() / 1000,
  calendar?: Pick<MarketCalendarStore, "recentSessions" | "session">,
): SameTimeVolume {
  const no = (reason: string): SameTimeVolume => ({
    status: "unavailable",
    reason,
  });
  if (result.dataState === "simulated")
    return no("模擬資料無法計算真實同期量比");
  // Indices use their exchange session too; one without a volume series fails the zero check below.
  if (/=|^CRYPTO-|-USDT?$/.test(symbol) || worldAssetFor(symbol))
    return no("此商品不支援股票交易時段同期量比");
  const profile = getMarketProfile(symbol),
    step = 300;
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone: profile.timezone,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const minutes = (time: number) => {
    const p = Object.fromEntries(
      clock.formatToParts(time * 1000).map((x) => [x.type, x.value]),
    );
    return Number(p.hour) * 60 + Number(p.minute) + Number(p.second) / 60;
  };
  const missingVolume = new Set(result.missingVolumeAt ?? []);
  const unverified = new Map<string, number>();
  const byDay = new Map<string, Map<number, number | null>>();
  const asOf = Math.min(now, result.asOf ?? now);
  for (const b of result.bars) {
    const minute = minutes(b.time);
    if (
      minute < profile.sessionOpenMinutes ||
      minute >= profile.sessionCloseMinutes ||
      (result.realtime?.kind === "fugle" && result.realtime.formingAt === b.time) ||
      b.time + step > asOf
    )
      continue;
    const offset = minute - profile.sessionOpenMinutes;
    if (offset % 5 !== 0 || !Number.isFinite(b.volume) || b.volume < 0)
      continue;
    const date = sessionDate(b.time, profile),
      day = byDay.get(date) ?? new Map<number, number | null>();
    if (b.volumeUnknown) unverified.set(date, Math.min(offset, unverified.get(date) ?? Infinity));
    // Reject duplicate bucket payloads rather than double-count volume.
    if (day.has(offset)) return no("分時資料有重複時段，無法可靠比較");
    day.set(offset, missingVolume.has(b.time) || b.volumeUnknown ? null : b.volume);
    byDay.set(date, day);
  }
  const dates = [...byDay.keys()].sort();
  const date = dates.at(-1);
  if (!date) return no("需要交易日的完整 5 分鐘資料");
  const closed = new Set(result.closedSessions ?? []);
  // UTC noon is on the same calendar date in New York and Taipei.
  if (closed.has(date) || calendar?.session(profile, Date.parse(date + "T12:00:00Z")) === null)
    return no(`交易日曆顯示 ${date} 休市，無法使用此日分時資料`);
  const scheduled = calendar?.recentSessions(profile.market, date, 2, closed);
  const expectedPrevious = scheduled?.at(-1) === date ? scheduled.at(-2) : undefined;
  const previousDate = expectedPrevious ?? dates.at(-2);
  const conflict = [date, previousDate].find(d => d && result.volumeConflictDates?.includes(d));
  if (conflict)
    return { status: "unavailable", reason: `${conflict} 分 K 加總與同場累計不符，保留原量，不計該日同時間量比`, volumeUnverified: true };
  if (result.realtime?.kind === "fugle" && !result.realtime.comparableShares)
    return { status: "unavailable", reason: "富果與 Yahoo 的成交量單位或交易範圍尚未確認一致，不計同時間量比", volumeUnverified: true };
  if (expectedPrevious && !byDay.has(expectedPrevious))
    return no(`前一交易日 ${expectedPrevious} 缺少 5 分鐘資料，不以更早日期代替`);
  if (!previousDate) return no("需要最近兩個有成交交易日的完整 5 分鐘資料");
  const current = byDay.get(date)!,
    previous = byDay.get(previousDate)!;
  const offsets = [...current.keys()].sort((a, b) => a - b),
    end = offsets.at(-1)!;
  if (Math.min(unverified.get(date) ?? Infinity, unverified.get(previousDate) ?? Infinity) <= end)
    return { status: "unavailable", reason: "分時成交量待查證，暫不計算同期量比", volumeUnverified: true };
  let currentVolume = 0,
    previousVolume = 0;
  for (let minute = 0; minute <= end; minute += 5) {
    if (!current.has(minute) || !previous.has(minute))
      return no("兩個交易日的同時間分時資料不完整（或前次為提早收盤日）");
    if (current.get(minute) == null || previous.get(minute) == null)
      return no("分時成交量缺漏或待查證，暫不計算同期量比");
    currentVolume += current.get(minute)!;
    previousVolume += previous.get(minute)!;
  }
  if (previousVolume <= 0)
    return no("對照交易日同時間成交量為零，無法計算量比");
  // An index always trades; zero means its source publishes no intraday volume today.
  if (currentVolume <= 0 && symbol.startsWith("^"))
    return no("此指數今日分時資料沒有成交量");
  const cutoffMinute = profile.sessionOpenMinutes + end + 5;
  // Measure the age of the comparable cutoff, not a presumed delay for a particular provider.
  // The unfinished bucket alone accounts for <5 minutes. Do not count time outside this session.
  const stale = result.cacheStatus === "stale" || date !== sessionDate(now, profile);
  const todaySession = calendar?.session(profile, now * 1000);
  const minuteNow = minutes(now);
  const inSession = todaySession
    ? now >= todaySession.open && now < todaySession.close
    : todaySession !== null && minuteNow >= profile.sessionOpenMinutes && minuteNow < profile.sessionCloseMinutes;
  const lag = Math.floor(minuteNow - cutoffMinute);
  return {
    status: "ok",
    ratio: currentVolume / previousVolume,
    currentVolume,
    previousVolume,
    date,
    previousDate,
    previousSessionVerified: expectedPrevious !== undefined,
    cutoff: `${String(Math.floor(cutoffMinute / 60)).padStart(2, "0")}:${String(cutoffMinute % 60).padStart(2, "0")}`,
    source: result.source,
    stale,
    ...(!stale && inSession && lag >= 5 ? { delayMinutes: lag } : {}),
  };
}
