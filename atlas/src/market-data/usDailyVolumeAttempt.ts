import { canPersist, getStorageContextKey, userStorage } from '../auth/storage';

/** One bounded technical marker per day/account, never market data or credentials. */
const KEY = 'us-daily-volume-attempt-v1';
type MarkerStorage = Pick<Storage, 'getItem'|'setItem'>;

export function claimUsDailyVolumeAttempt(storage: MarkerStorage, symbol: string, day: string): boolean {
  try {
    const value = storage.getItem(KEY);
    const previous: unknown = value === null ? null : JSON.parse(value);
    if (previous !== null && (typeof previous !== 'object' || !('day' in previous) || !('symbols' in previous)
      || typeof previous.day !== 'string' || !Array.isArray(previous.symbols)
      || previous.symbols.some(s => typeof s !== 'string'))) return false;
    const prior = previous as {day:string;symbols:string[]} | null;
    // Never roll the attempt marker backwards, or silently reset an unreadable record.
    if (prior && prior.day > day) return false;
    const symbols = prior?.day === day ? prior.symbols : [];
    if (symbols.includes(symbol)) return false;
    const marker = JSON.stringify({day,symbols:[...symbols,symbol]});
    storage.setItem(KEY,marker);
    return storage.getItem(KEY) === marker;
  } catch {
    return false;
  }
}

/** Account storage respects the site's existing persistence preference. A browser-wide lock
 * makes the single daily claim atomic across tabs. Missing storage/locks means no extra
 * request: normal chart/live daily rows remain usable. No data is restored by this marker. */
export async function reserveUsDailyVolumeAttempt(symbol:string,day:string,context:string): Promise<boolean> {
  if (!canPersist() || typeof navigator === 'undefined' || !navigator.locks) return false;
  try {
    return await navigator.locks.request(KEY, () => getStorageContextKey() === context && canPersist() &&
      claimUsDailyVolumeAttempt(userStorage,symbol,day));
  } catch {
    return false;
  }
}
