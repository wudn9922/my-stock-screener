import { Money, formatAmount } from './model';
import { toneClass } from '../ui/format';

export function roundedPnl(value: string) {
  const rounded = new Money(value).toDecimalPlaces(2);
  return rounded.isZero() ? '0.00' : rounded.toFixed(2);
}

export function Signed({ value, percent = false }: { value: string | null; percent?: boolean }) {
  const rounded = value === null ? null : roundedPnl(value);
  return (
    <span title={value ?? undefined} className={toneClass(Number(rounded))}>
      {Number(rounded) > 0 ? '+' : ''}
      {formatAmount(rounded)}
      {percent && rounded !== null ? '%' : ''}
    </span>
  );
}
