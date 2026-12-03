import { AlertTriangle } from 'lucide-react';
import type { Rates } from '../../report/rates';
import { monthBefore, spreadChange1mBp, valueOnOrBefore } from '../../rates/ratesView';
import { ChangeBp, fmtBp, fmtYield, type HistoryState } from './shared';

const finite = (value: number | null | undefined): value is number => typeof value === 'number' && Number.isFinite(value);

function curveValue(rates: Rates, kind: 'nominal' | 'real', key: string, tenor: string): number | null {
  const tenors = kind === 'nominal' ? rates.tenors : rates.realTenors;
  const index = tenors.indexOf(tenor);
  const curve = rates.curves[kind].find((item) => item.key === key);
  return index >= 0 && curve ? (curve.values[index] ?? null) : null;
}
const changeBp = (now: number | null, then: number | null) => (finite(now) && finite(then) ? (now - then) * 100 : null);

export { monthBefore };

/** "3.75–4.00%"; a single finite bound alone; never "—–4.00%". */
export function policyRange(policy: Rates['policy']): string {
  const lower = finite(policy?.lower) ? policy.lower : null;
  const upper = finite(policy?.upper) ? policy.upper : null;
  if (lower !== null && upper !== null) return `${fmtYield(lower).replace('%', '')}–${fmtYield(upper)}`;
  if (upper !== null) return fmtYield(upper);
  if (lower !== null) return fmtYield(lower);
  return '—';
}

export interface RateKeyNumber {
  key: string;
  label: string;
  value: string;
  change: number | null;
  badge?: string | null;
  title?: string;
}

/** Shared headline layout for US and Japanese sovereign rates. */
export function RatesKeyNumbers({ items }: { items: readonly RateKeyNumber[] }) {
  return (
    <ul className="rates-keys" aria-label="重點數字">
      {items.map((item) => (
        <li key={item.key} className="rates-key" title={item.title}>
          <span className="rates-key-label">
            <span className="rates-key-title">{item.label}</span>
            {item.badge && <span className="rates-badge warn"><AlertTriangle size={11} aria-hidden="true" />{item.badge}</span>}
          </span>
          <b className="rates-key-value">{item.value}</b>
          <ChangeBp bp={item.change} />
        </li>
      ))}
    </ul>
  );
}

/** Three headline chips: 10Y yield, 10Y−Fed at the selected bound, Fed target range. */
export function KeyNumbers({ rates, history, fedBound }: { rates: Rates; history: HistoryState; fedBound: 'upper' | 'lower' }) {
  const ten = curveValue(rates, 'nominal', 'now', '10Y');
  const fedRate = rates.policy?.[fedBound] ?? null;
  // Calculate from live chart yield and selected policy bound; never reuse an older midpoint summary.
  const spreadBp = finite(ten) && finite(fedRate) ? (ten - fedRate) * 100 : null;
  let spreadChange: number | null = null;
  if (history.status === 'ok' && rates.asOf && finite(spreadBp))
    spreadChange = spreadChange1mBp(history.data.daily, rates.asOf, fedBound === 'upper' ? 'DFEDTARU' : 'DFEDTARL', spreadBp);
  const policy = rates.policy;
  let policyChange: number | null = null;
  if (policy && finite(policy.upper) && history.status === 'ok' && rates.asOf) {
    const before = valueOnOrBefore(history.data.daily, 'DFEDTARU', monthBefore(rates.asOf));
    policyChange = before ? (policy.upper - before.value) * 100 : null;
  }
  const items = [
    {
      key: '10y',
      label: '10年期',
      value: fmtYield(ten),
      change: changeBp(ten, curveValue(rates, 'nominal', '1m', '10Y')),
    },
    {
      key: '10yfed',
      label: `10Y−Fed（${fedBound === 'upper' ? '上限' : '下限'}）`,
      value: fmtBp(spreadBp),
      change: spreadChange,
      badge: finite(spreadBp) && spreadBp < 0 ? '倒掛' : null,
    },
    {
      key: 'fed',
      label: '聯準會目標區間',
      // "3.75–4.00%": one % sign keeps the chip inside a third of a phone screen
      value: policyRange(policy),
      change: policyChange,
    },
  ];
  return <RatesKeyNumbers items={items} />;
}
