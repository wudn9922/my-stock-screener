import type { MexcConnection } from './mexc';
import type { SkippedValue } from '../../../supabase/functions/user-settings/mexcContract';
import type { MexcFutures } from '../../../supabase/functions/user-settings/mexcFuturesContract';
import { Money, decimalText } from './model';
export interface MexcRealized {
  realized: string | null;
  complete: boolean;
  syncedAt: string | null;
  error?: string;
}
export interface ExchangeMetrics {
  cash: string | null;
  total: string | null;
  percent: string | null;
  realized: string | null;
  principal: string | null;
  spotAt?: string;
  futuresAt?: string;
  history?: MexcRealized;
  /** Assets counted in (or missing from) the total although they are not listed as holdings. */
  skipped?: SkippedValue;
  /** This page has not synced yet, so assets missing from the holdings may still be missing from the total. */
  pending?: true;
}
export function exchangeMetrics(
  principal: string | undefined,
  connection: MexcConnection,
  futures: MexcFutures | undefined,
  opts: {
    failed?: boolean;
    /** Assets left out of the holdings; null until this page has synced once, which marks the total as pending. */
    skippedAssets?: number | null;
    skippedValue?: SkippedValue | null;
    spotFailed?: boolean;
    retained?: readonly string[];
    futuresAt?: string;
    history?: MexcRealized;
  } = {},
): ExchangeMetrics {
  const result: ExchangeMetrics = {
    principal: principal ?? null,
    cash: null,
    total: null,
    percent: null,
    realized: opts.history?.realized ?? null,
    spotAt: connection.syncedAt,
    futuresAt: opts.futuresAt,
    history: opts.history,
  };
  if (opts.failed || opts.spotFailed || futures?.status !== 'ok') return result;
  const usdt = connection.balances.find((b) => b.asset === 'USDT');
  result.cash = decimalText(new Money(futures.account.available).plus(usdt?.quantity ?? 0));
  // An asset whose name cannot be stored still has a price: count it instead of hiding the whole total.
  if (opts.skippedAssets && !opts.skippedValue) return result;
  const skipped = opts.skippedAssets ? opts.skippedValue! : undefined;
  let unpriced = 0;
  let value = new Money(futures.account.equity).plus(skipped?.usdt ?? 0);
  for (const b of connection.balances) {
    if (b.asset === 'USDT') {
      value = value.plus(b.quantity);
      continue;
    }
    const quote = connection.quotes[b.symbol];
    if (opts.retained?.includes(b.symbol)) return result;
    // The ticker lists every market: a coin without one (an airdrop) has no USDT price and is reported
    // as left out, instead of hiding the whole account total for as long as it is held.
    if (!quote) {
      unpriced++;
      continue;
    }
    value = value.plus(new Money(b.quantity).times(quote.price));
  }
  result.total = decimalText(value);
  // Every reopened page starts here, and the exchange cooldown can hold its first sync back for a while.
  if (opts.skippedAssets === null) result.pending = true;
  result.skipped = unpriced ? { usdt: skipped?.usdt ?? '0', unpriced: (skipped?.unpriced ?? 0) + unpriced } : skipped;
  if (principal && new Money(principal).gt(0))
    result.percent = decimalText(value.minus(principal).div(principal).times(100));
  return result;
}
/** Null means no verified coverage; a known zero is distinct. Never add realized to equity. */
export function sumKnown(values: readonly (string | null | undefined)[]): string | null {
  return !values.length || values.some((v) => v == null)
    ? null
    : decimalText(values.reduce<InstanceType<typeof Money>>((a, b) => a.plus(b!), new Money(0)));
}

/** Missing currency groups contribute nothing; present groups with unverified realized PnL are unknown. */
export function totalForeignRealized(
  usdPerUsdt: string | null,
  mexc: string | null,
  otherUsdt?: { realized: string | null },
  usd?: { realized: string | null },
): string | null {
  if (
    !usdPerUsdt ||
    mexc === null ||
    (otherUsdt && otherUsdt.realized === null) ||
    (usd && usd.realized === null)
  )
    return null;
  return decimalText(
    new Money(mexc)
      .plus(otherUsdt?.realized ?? 0)
      .times(usdPerUsdt)
      .plus(usd?.realized ?? 0),
  );
}
