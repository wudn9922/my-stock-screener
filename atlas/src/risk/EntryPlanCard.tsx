import type { ReactNode } from 'react';
import { Money, formatAmount } from '../holdings/model';
import type { EntryPlan } from './entrySizing';

/** Prices keep cents (or four decimals under 1); trailing zeros are dropped. */
export function priceText(value: string | number) {
  const amount = new Money(value);
  return formatAmount(amount.toString(), amount.lt(1) ? 4 : 2).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
}
function Row({ label, value, note, tone }: { label: string; value: ReactNode; note?: ReactNode; tone?: 'loss' | 'main' | 'quiet' }) {
  return <div className={tone && 'risk-plan-' + tone}><dt>{label}</dt><dd>{value}{note && <small>{note}</small>}</dd></div>;
}

export interface PlanCardProps {
  currency: 'TWD' | 'USD';
  capital: { amount: string; note: string } | null;
  capitalLoading: boolean;
  entry: { price: string; note: string } | null;
  entryProblem: string;
  stop: { price: string; distancePct: string; note: string } | null;
  stopProblem: string;
  plan: EntryPlan | null;
  /** The account's cash as text, for the line that explains a capped size. */
  cash: string | null;
  target: string | null;
}
export function EntryPlanCard({ currency, capital, capitalLoading, entry, entryProblem, stop, stopProblem, plan, cash, target }: PlanCardProps) {
  const money = (value: string) => formatAmount(value, currency === 'TWD' ? 0 : 2) + ' ' + currency;
  const pct = (value: string) => formatAmount(value) + '%';
  const shares = plan && formatAmount(plan.shares, 0) + ' 股';
  const limit = plan?.cappedBy === 'cash' && cash !== null ? `帳戶現金 ${money(cash)}` : `總資金 ${money(capital?.amount ?? '0')}`;
  const sizeNote = plan && <>
    {plan.unit === 'odd' && plan.oneLot && plan.shares !== '0' && <>買一張停損約虧 {money(plan.oneLot.loss)}（{pct(plan.oneLot.pct)}），所以改用零股。</>}
    {plan.cappedBy && (plan.shares === '0' ? <>{limit} 不夠買 1 股；只看風險可買 {formatAmount(plan.riskShares, 0)} 股。</>
      : <>受 {limit} 限制，只看風險可買 {formatAmount(plan.riskShares, 0)} 股。</>)}
    {!plan.cappedBy && plan.shares === '0' && '風險預算不夠買 1 股。'}
  </>;
  return <section className="risk-plan" aria-label="進場計畫" aria-live="polite">
    <dl>
      <Row label="總資金" value={capital ? money(capital.amount) : capitalLoading ? '讀取中…' : '請先填寫'} note={capital?.note} />
      <Row label="進場價" value={entry ? priceText(entry.price) : '—'} note={entry?.note ?? entryProblem} />
      <Row label="停損價" value={stop ? <>{priceText(stop.price)} <span>−{pct(stop.distancePct)}</span></> : '—'} note={stop?.note ?? stopProblem} />
      {plan && <>
        <Row label="可買" tone="main" note={sizeNote}
          value={plan.unit === 'lot' ? `${formatAmount(new Money(plan.shares).div(1000).toString(), 0)} 張（${shares}）` : plan.unit === 'odd' ? `${shares}（零股）` : shares} />
        {plan.shares !== '0' && <>
          <Row label="投入金額" value={money(plan.invested)} note={`佔總資金 ${pct(plan.investedPct)}`} />
          <Row label="打到停損會虧" tone="loss" value={money(plan.stopLoss)} note={`佔總資金 ${pct(plan.stopPct)}，已含買賣成本`} />
        </>}
      </>}
      {target && <Row label="2R 參考價" tone="quiet" value={priceText(target)} note="漲幅為停損距離的 2 倍，僅供參考" />}
    </dl>
  </section>;
}
