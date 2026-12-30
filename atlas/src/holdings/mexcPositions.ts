import type { MexcFutures } from '../../../supabase/functions/user-settings/mexcFuturesContract';
import { Money, decimalText } from './model';

export type MexcPosition = Extract<MexcFutures, { status: 'ok' }>['positions'][number];

/** Fill what the exchange did not return in time, from exact figures only: published contract sizes, then the
 * account's own unrealized total when a single position is still unknown. Anything else stays unknown. */
export function completePositions(futures: MexcFutures, contractSizes?: ReadonlyMap<string, string>): MexcFutures {
  if (futures.status !== 'ok' || futures.positions.every((p) => p.size !== null && p.unrealized !== null)) return futures;
  const positions = futures.positions.map((p) => {
    const perContract = p.size === null ? contractSizes?.get(p.symbol) : undefined;
    const size = p.size ?? (perContract ? decimalText(new Money(p.contracts).times(perContract)) : null);
    const gain = size === null || p.markPrice === null ? null
      : new Money(p.markPrice).minus(p.entryPrice).times(size).times(p.side === 'long' ? 1 : -1);
    return { ...p, size, unrealized: p.unrealized ?? (gain && decimalText(gain)) };
  });
  const unknown = positions.filter((p) => p.unrealized === null);
  if (unknown.length === 1 && !futures.skippedPositions)
    unknown[0]!.unrealized = decimalText(
      positions.reduce((rest, p) => rest.minus(p.unrealized ?? 0), new Money(futures.account.unrealized)));
  return { ...futures, positions };
}

/** Coins in one contract: from the position itself, else from the exchange's catalog. */
export function contractSize(p: Pick<MexcPosition, 'symbol' | 'size' | 'contracts'>, contractSizes?: ReadonlyMap<string, string>): string | null {
  return p.size !== null && new Money(p.contracts).gt(0) ? decimalText(new Money(p.size).div(p.contracts)) : contractSizes?.get(p.symbol) ?? null;
}
