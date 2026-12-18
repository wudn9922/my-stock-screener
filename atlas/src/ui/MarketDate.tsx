import { formatDateTime } from './format';

/** A report's date-only trading session is not the timestamp of its publication. */
export function MarketDate({ value, timestamp = false }: { value: string; timestamp?: boolean }) {
  return <time dateTime={value} style={{ whiteSpace: 'nowrap' }}>{formatDateTime(value, timestamp)}</time>;
}
