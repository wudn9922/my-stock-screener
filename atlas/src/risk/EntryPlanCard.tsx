import type { ReactNode } from 'react';
import { Money, formatAmount } from '../holdings/model';
import type { EntryPlan, Side, addToPosition } from './entrySizing';

/** Prices keep cents (or four decimals under 1); trailing zeros are dropped. */
export function priceText(value: string | number) {
  const amount = new Money(value);
  return formatAmount(amount.toString(), amount.lt(1) ? 4 : 2).replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
}
const trimmed = (text: string) => text.includes('.') ? text.replace(/0+$/, '').replace(/\.$/, '') : text;
/** Coins span 100,000 to 0.00001 USDT: keep about five significant digits below 1,000. */
export function coinPriceText(value: string | number) {
  const amount = new Money(value);
  return amount.abs().gte(1) ? trimmed(formatAmount(amount.toString(), amount.abs().gte(1000) ? 2 : 4)) : amount.toSignificantDigits(5).toFixed();
}
/** An exact quantity with thousands separators; nothing is rounded away. */
export function coinQuantityText(value: string) {
  const [whole, fraction] = trimmed(new Money(value).toFixed()).split('.');
  return whole!.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction ? '.' + fraction : '');
}
function Row({ label, value, note, tone }: { label: string; value: ReactNode; note?: ReactNode; tone?: 'loss' | 'main' | 'quiet' }) {
  return <div className={tone && 'risk-plan-' + tone}><dt>{label}</dt><dd>{value}{note && <small>{note}</small>}</dd></div>;
}

/** How this market counts and words a size. `contracts` only where one contract is several (or part of) coins. */
export interface EntryUnit { quantity: (value: string) => string; contracts?: (value: string) => string; smallest: string; cash: string; verb: string }
export interface PlanCardProps {
  currency: 'TWD' | 'USD' | 'USDT';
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
  unit: EntryUnit;
  price: (value: string) => string;
  side: Side;
  /** Contracts only. */
  leverage: string | null;
  /** The whole position after this plan, when it adds to one already held. */
  adding: ReturnType<typeof addToPosition>;
}
export function EntryPlanCard({ currency, capital, capitalLoading, entry, entryProblem, stop, stopProblem, plan, cash, target, unit, price, side, leverage, adding }: PlanCardProps) {
  const money = (value: string) => formatAmount(value, currency === 'TWD' ? 0 : 2) + ' ' + currency;
  const pct = (value: string) => formatAmount(value) + '%';
  const shares = plan && unit.quantity(plan.shares), size = unit.contracts ?? unit.quantity;
  const more = !!adding && adding.added !== '0', atStop = adding && new Money(adding.atStop);
  const limit = plan?.cappedBy === 'cash' && cash !== null ? `${unit.cash} ${money(cash)}` : `總資金 ${money(capital?.amount ?? '0')}`;
  const sizeNote = plan && <>
    {plan.unit === 'odd' && plan.oneLot && plan.shares !== '0' && <>買一張停損約虧 {money(plan.oneLot.loss)}（{pct(plan.oneLot.pct)}），所以改用零股。</>}
    {plan.cappedBy && (plan.shares === '0' ? <>{limit} 不夠{unit.smallest}；只看風險{unit.verb} {size(plan.riskShares)}。</>
      : <>受 {limit} 限制，只看風險{unit.verb} {size(plan.riskShares)}。</>)}
    {!plan.cappedBy && plan.shares === '0' && `風險預算不夠${unit.smallest}。`}
  </>;
  return <section className="risk-plan" aria-label="進場計畫" aria-live="polite">
    <dl>
      <Row label="總資金" value={capital ? money(capital.amount) : capitalLoading ? '讀取中…' : '請先填寫'} note={capital?.note} />
      <Row label="進場價" value={entry ? price(entry.price) : '—'} note={entry?.note ?? entryProblem} />
      <Row label="停損價" value={stop ? <>{price(stop.price)} <span>{side === 'short' ? '+' : '−'}{pct(stop.distancePct)}</span></> : '—'} note={stop?.note ?? stopProblem} />
      {plan && <>
        <Row label={unit.verb} tone="main" note={sizeNote}
          value={plan.unit === 'lot' ? `${formatAmount(new Money(plan.shares).div(1000).toString(), 0)} 張（${shares}）` : plan.unit === 'odd' ? `${shares}（零股）` : unit.contracts ? `${unit.contracts(plan.shares)}（${shares}）` : shares} />
        {plan.shares !== '0' && <>
          {leverage ? <Row label="保證金" value={money(plan.margin)} note={`${leverage}×，部位價值 ${money(plan.notional)}`} />
            : <Row label="投入金額" value={money(plan.invested)} note={`佔總資金 ${pct(plan.investedPct)}`} />}
          <Row label="打到停損會虧" tone="loss" value={money(plan.stopLoss)} note={`佔總資金 ${pct(plan.stopPct)}，已含${leverage ? '手續費，未含資金費' : '買賣成本'}`} />
        </>}
      </>}
      {adding && atStop && <>
        {more && <Row label="加碼後均價" value={price(adding.average)} note={`共 ${unit.quantity(adding.quantity)}`} />}
        <Row label="整筆打到停損" tone={atStop.lt(0) ? 'loss' : undefined} value={`${atStop.lt(0) ? '虧' : '賺'} ${money(atStop.abs().toString())}`}
          note={more ? `原有${leverage ? '合約' : '持股'}加上這次加碼` : `只算原有的${leverage ? '合約' : '持股'}`} />
      </>}
      {target && <Row label="2R 參考價" tone="quiet" value={price(target)} note={`${side === 'short' ? '跌' : '漲'}幅為停損距離的 2 倍，僅供參考`} />}
    </dl>
  </section>;
}
