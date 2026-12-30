import { proveFugleSecondaryGrant, type GrantDatabase } from '../_shared/fugleSelfGrant.ts';
import { fugleVolumeEvidence, isTwForecastSymbol } from '../_shared/fugleVolumeEvidence.ts';
import { MarketCalendarStore } from '../_shared/marketCalendar.ts';
import { getMarketProfile, sessionDate } from '../_shared/marketProfile.ts';
import { forecastVolume } from '../_shared/volumeEstimator.ts';
import { volumeAlertText } from '../_shared/volumeForecastText.ts';
import { createFugleIntraday } from '../market-chart/fugle.ts';

const CALENDAR_URL = 'https://wudn9922.github.io/my-stock-screener/report/market-calendar.json';
/** After this many timeouts in a row, a slow source stops holding up the rest of a burst of alerts. */
const SLOW_READS = 2;
const SLOW_PAUSE_MS = 60_000;

interface Deps {
  database: GrantDatabase & { rpc(name: string, parameters: Record<string, never>):
    { abortSignal(signal: AbortSignal): PromiseLike<{ data: unknown; error: unknown }> } };
  ownerId: string;
  env: (name: string) => string | undefined;
  fetch: typeof fetch;
  now?: () => number;
}

/**
 * The stock page's Taiwan volume headline (Fugle data) for one alert, or null.
 *
 * Fugle is licensed to the owner alone, so nothing is requested or read from the cache until the RECIPIENT is proved
 * to be the owner or the owner's own granted second account: the rule market-chart applies to its volume feed. Never
 * log the text or hand it to another channel. The caches live in this isolate and hold market data only.
 * Always settles within `limitMs`, and never rejects.
 */
export function createOwnerVolume({ database, ownerId, env, fetch, now = Date.now }: Deps) {
  const fugle = createFugleIntraday({
    now, fetcher: fetch, key: () => env('FUGLE_API_KEY'),
    claim: async signal => {
      const { data, error } = await database.rpc('atlas_claim_fugle_request', {}).abortSignal(signal);
      return !error && data === true;
    },
  });
  const calendar = new MarketCalendarStore({ url: CALENDAR_URL, fetcher: (input, init) => fetch(input, { signal: init?.signal }) });
  let slowReads = 0, pausedUntil = 0;

  async function read(account: string, symbol: string, signal: AbortSignal): Promise<string | null> {
    if (account !== ownerId && (env('FUGLE_SELF_ACCOUNT_GRANTS') !== 'true'
        || await proveFugleSecondaryGrant(database, ownerId, account, signal) !== 'allowed')) return null;
    if (signal.aborted) return null;
    const [response] = await Promise.all([
      fugle.volumeProfile(new URLSearchParams({ volumeProfile: 'fugle-5m-v1', symbol }), true, {}),
      calendar.ensure(now()),
    ]);
    const at = Math.floor(now() / 1000);
    const packet = response.ok ? fugleVolumeEvidence(await response.json(), symbol, at) : null;
    return packet && volumeAlertText(forecastVolume({ symbol, day: sessionDate(at, getMarketProfile(symbol)), now: at,
      evidence: packet.evidence, calendar, haltedOrLocked: packet.tradingHalted }), symbol);
  }

  return async (account: string, symbol: string, limitMs: number): Promise<string | null> => {
    if (limitMs <= 0 || !isTwForecastSymbol(symbol) || now() < pausedUntil) return null;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const text = await Promise.race([
        read(account, symbol, controller.signal),
        // A read already on its way still fills the cache for the next alert on this stock.
        new Promise<undefined>(resolve => { timer = setTimeout(() => { controller.abort(); resolve(undefined); }, limitMs); }),
      ]);
      slowReads = text === undefined ? slowReads + 1 : 0;
      if (slowReads >= SLOW_READS) { slowReads = 0; pausedUntil = now() + SLOW_PAUSE_MS; }
      return text ?? null;
    } catch {
      return null;
    } finally { clearTimeout(timer); }
  };
}
