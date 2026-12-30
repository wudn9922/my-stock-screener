import {
  Money, accountMarket, decimalText, isImportSaleAdjustment,
  type CashLedgerSource, type CashLedgerTrade, type Holding, type HoldingAccount, type HoldingAccountState, type HoldingCurrency, type HoldingValue,
} from './model';

type Row = { holding: Holding; result: HoldingValue };
/** Taiwan accounts draw on one fund: the amount is entered once and every other TWD account shares it. */
export const sharesCapital = (currency: string) => currency === 'TWD';
/** The one Taiwan account holding the shared amount and the ones drawing on it; null when nothing is shared. */
export function sharedCapital(accounts: readonly HoldingAccountState[]) {
  const taiwan = accounts.filter(({ account }) => sharesCapital(account.currency));
  const owners = taiwan.filter(({ account }) => account.principal !== undefined);
  return owners.length === 1 && taiwan.length > 1 ? { owner: owners[0]!, sharing: taiwan.filter(entry => entry !== owners[0]) } : null;
}
export type CashLedgerState = 'unlinked' | 'loading' | 'unavailable' | 'basis' | 'waiting-trades' | 'unreconciled' | 'verified';
export interface CashReconciliation {
  status: CashLedgerState;
  cash: string | null;
  realized: string | null;
  /** Cash at the start plus the cost of what was held then, moved only by later deposits and withdrawals. */
  capital: string | null;
  since: string | null;
  pendingOpening?:CashLedgerTrade[];
}
const ZERO = () => new Money(0);
const dayInMarket = (value: string, currency: HoldingCurrency) => new Date(value).toLocaleString('sv-SE', {
  timeZone: currency === 'USD' ? 'America/New_York' : 'Asia/Taipei', hourCycle: 'h23',
});
/** Saved in the note of an adjustment the owner marks as income or cost, so storage keeps its shape. */
export const INCOME_NOTE = '損益：';
function adjustmentSum(account: HoldingAccount, since?: string,exclude?:string, broker = false) {
  const cutoff = since ? Date.parse(since) : -Infinity;
  return (account.cashAdjustments ?? []).reduce((sum, item) =>
    item.id!==exclude && (!broker || !isImportSaleAdjustment(item.note)) && (Date.parse(item.at) > cutoff || item.opening && Date.parse(item.at) === cutoff) ? sum.plus(item.amount) : sum, ZERO());
}

/** Principal plus money moved in or out since it was set, for accounts whose value the exchange reports itself. */
export const adjustedPrincipal = (account: HoldingAccount) => account.principal === undefined ? undefined
  : decimalText(new Money(account.principal).plus(adjustmentSum(account, account.principalSetAt)));

type Lots = Map<string, { q: InstanceType<typeof Money>; c: InstanceType<typeof Money> }>;
/** Fills that happened before the start but were booked after it: the starting cash already has them,
 * the saved opening lots do not. Buys go first; a sale the lots cannot cover changes nothing. */
function withEarlierFills(lots: Lots, trades: readonly CashLedgerTrade[]): Lots {
  const result: Lots = new Map(lots);
  for (const side of ['buy','sell'] as const) for (const t of trades) {
    if (t.side !== side) continue;
    const held = result.get(t.symbol) ?? { q:ZERO(), c:ZERO() }, units = new Money(t.quantity);
    if (side === 'buy') result.set(t.symbol,{ q:held.q.plus(units), c:held.c.plus(t.amount) });
    else if (held.q.eq(units)) result.delete(t.symbol);
    else if (held.q.gt(units)) result.set(t.symbol,{ q:held.q.minus(units), c:held.c.minus(held.c.times(units).div(held.q)) });
  }
  return result;
}
const lotsCost = (lots: Lots) => [...lots.values()].reduce((sum,{c}) => sum.plus(c),ZERO());

/** A verified path need not be unique; every reported fill must be reachable
 * from the actual opening book, with balanced entries and exits ending at zero. */
function reconciledClosingFills(trades: readonly CashLedgerTrade[], opening: InstanceType<typeof Money>) {
  const start=decimalText(opening), degree=new Map<string,number>(), next=new Map<string,string[]>();
  const add=(key:string,change:number)=>degree.set(key,(degree.get(key)??0)+change);
  add(start,-1);add('0',1);
  for(const t of trades){
    if(t.before===null||t.after===null)return false;
    const before=new Money(t.before),after=new Money(t.after);
    if(before.lt(0)||after.lt(0)||!after.eq(t.side==='buy'?before.plus(t.quantity):before.minus(t.quantity)))return false;
    const from=decimalText(before),to=decimalText(after);
    add(from,1);add(to,-1);
    const ends=next.get(from)??[];ends.push(to);next.set(from,ends);
  }
  if([...degree.values()].some(n=>n!==0))return false;
  const stack=[start],visited=new Set<string>();
  let connected=0;
  while(stack.length){
    const q=stack.pop()!;
    if(visited.has(q))continue;
    visited.add(q);
    for(const target of next.get(q)??[]){connected++;stack.push(target);}
  }
  return connected===trades.length;
}

export function reconcileCashLedger(account: HoldingAccount, holdings: readonly Holding[], source?: CashLedgerSource): CashReconciliation {
  if (!source) return { status: 'unlinked', cash: null, realized: null, capital: null, since: null };
  const since = account.principalSetAt ?? null;
  const blank = (status: CashLedgerState): CashReconciliation => ({ status, since, cash: null, realized: null, capital: null });
  if (source.status !== 'ready' || source.accountId !== account.id)
    return blank(source.status === 'loading' ? 'loading' : 'unavailable');
  const opening = account.principalOpening;
  if (!account.principal || !since || !opening) return blank('basis');
  try {
    const when = Date.parse(since);
    const local = dayInMarket(since, account.currency);
    const cutoffDay = local.slice(0,10);
    const wholeDay = local.slice(11) === '00:00:00' && when % 1000 === 0;
    const trades = new Map<string, CashLedgerTrade>();
    for (const t of source.trades) {
      if (t.accountId !== account.id || t.currency !== account.currency || !Number.isFinite(Date.parse(t.appliedAt)))
        return blank('unavailable');
      const prior = trades.get(t.id);
      if (prior) {
        if (JSON.stringify(prior) !== JSON.stringify(t)) return blank('unavailable');
      } else trades.set(t.id,t);
    }
    const sorted = [...trades.values()].sort((a,b) =>
      a.tradeDate.localeCompare(b.tradeDate) || a.id.localeCompare(b.id,'en'));
    // A broker reports the date, not the execution instant. A late imported old date
    // cannot count as a fresh trade; an ambiguous date-of-reset row cannot be guessed.
    const ambiguous=wholeDay ? [] : sorted.filter(t=>t.tradeDate===cutoffDay && Date.parse(t.appliedAt)>when);
    const pendingOpening=ambiguous.filter(t=>t.openingCashIncluded===undefined);
    if(pendingOpening.length) return {...blank('unreconciled'),pendingOpening};
    const alreadyInOpeningCash=new Set(ambiguous.filter(t=>t.openingCashIncluded).map(t=>t.id));
    const eligible = sorted.filter(t => Date.parse(t.appliedAt) > when
      && t.tradeDate >= cutoffDay);
    const savedLots: Lots = new Map(opening.map(([symbol,q,avg]) => [symbol, { q:new Money(q), c:new Money(q).times(avg) }]));
    const lateLots = withEarlierFills(savedLots,sorted.filter(t=>Date.parse(t.appliedAt)>when && t.tradeDate<cutoffDay));
    const openingCost = lotsCost(withEarlierFills(lateLots,ambiguous.filter(t=>t.openingCashIncluded)));
    const origin=account.cashAdjustments?.find(i=>i.opening&&i.at===since);
    // Confirmed broker cash stands as entered. Without it only the typed capital is known, and
    // the cash is whatever the positions held at the start leave of it.
    let cash = !origin ? new Money(account.principal).minus(openingCost).plus(adjustmentSum(account,since,undefined,true))
      : origin.openingCash !== undefined ? new Money(origin.openingCash).plus(adjustmentSum(account,since,origin.id,true))
      : new Money(account.principal).minus(lotsCost(savedLots)).plus(adjustmentSum(account,since,undefined,true));
    // Dividends, interest and fees belong to the return; any other adjustment is money moved in or out.
    const income = (account.cashAdjustments ?? []).reduce((sum,item) =>
      !item.opening && item.note.startsWith(INCOME_NOTE) && Date.parse(item.at) > when ? sum.plus(item.amount) : sum, ZERO());
    const capital = decimalText(cash.plus(openingCost).minus(income));
    for (const t of eligible) if(!alreadyInOpeningCash.has(t.id)) cash = t.side === 'buy' ? cash.minus(t.amount) : cash.plus(t.amount);
    const knownCash = decimalText(cash);
    const withUnverifiedBasis: CashReconciliation = { status:'unreconciled', since, cash:knownCash, realized:null, capital };
    // A verified cash flow doesn't prove cost basis. Manually changed inventory
    // or an ambiguous within-day order is never interpreted as a transaction.
    const positions: Lots = new Map([...lateLots].map(([symbol,lot]) => [symbol,{...lot}]));
    if (opening.some(([, ,avg]) => new Money(avg).isZero())) return withUnverifiedBasis;
    const byDay = new Map<string,CashLedgerTrade[]>();
    for (const t of eligible) {
      const key = JSON.stringify([t.tradeDate,t.symbol]);
      const group = byDay.get(key) ?? [];
      group.push(t);
      byDay.set(key,group);
    }
    let realized = ZERO();
    for (const group of byDay.values()) {
      const symbol = group[0]!.symbol;
      const position = positions.get(symbol) ?? { q:ZERO(), c:ZERO() };
      const mixed = group.some(t => t.side === 'buy') && group.some(t => t.side === 'sell');
      // A spot position that closes entirely consumes its opening and all acquired
      // cost. The total is order invariant for the old date-only receipts and
      // for complete, corroborated book paths, even when several paths exist.
      // For partial or mixed-boundary sales the missing order still matters.
      if(mixed && group.every(t=>!alreadyInOpeningCash.has(t.id))){
        let q=position.q, cost=position.c, proceeds=ZERO();
        for(const t of group){
          const units=new Money(t.quantity),net=new Money(t.amount);
          if(units.lte(0)||net.lt(0)||(t.side==='buy'&&net.isZero()))return withUnverifiedBasis;
          if(t.side==='buy'){q=q.plus(units);cost=cost.plus(net);}
          else {q=q.minus(units);proceeds=proceeds.plus(net);}
        }
        if(q.isZero() && (group.every(t=>t.before===null && t.after===null)||reconciledClosingFills(group,position.q))){
          realized=realized.plus(proceeds.minus(cost));positions.delete(symbol);continue;
        }
      }
      const pending = [...group];
      while (pending.length) {
        const choices = pending.filter(t => t.before !== null && position.q.eq(t.before));
        // Same-side operations commute for opening/closing cost. A mixed
        // day needs a unique observed before quantity to recover the order.
        if (mixed && choices.length !== 1) return withUnverifiedBasis;
        const trade = mixed ? choices[0]! : choices[0] ?? pending[0]!;
        pending.splice(pending.indexOf(trade),1);
        const q = new Money(trade.quantity), amount = new Money(trade.amount);
        if (q.lte(0) || amount.lt(0) || (trade.before !== null && !position.q.eq(trade.before)))
          return withUnverifiedBasis;
        if (trade.side === 'buy') {
          if (amount.isZero()) return withUnverifiedBasis;
          position.q = position.q.plus(q);
          position.c = position.c.plus(amount);
        } else {
          if (position.q.lt(q) || position.c.isZero()) return withUnverifiedBasis;
          const sold = position.c.times(q).div(position.q);
          if (!alreadyInOpeningCash.has(trade.id)) realized = realized.plus(amount.minus(sold));
          position.q = position.q.minus(q);
          position.c = position.q.isZero() ? ZERO() : position.c.minus(sold);
        }
        if (trade.after !== null && !position.q.eq(trade.after)) return withUnverifiedBasis;
      }
      if (position.q.isZero()) positions.delete(symbol);
      else positions.set(symbol,position);
    }
    const current = holdings.filter(item => item.accountId === account.id);
    if (current.length !== positions.size || current.some(item => {
      const p = positions.get(item.symbol);
      return !p || item.market !== accountMarket(account) || item.costCurrency !== account.currency
        || !p.q.eq(item.quantity) || p.c.div(p.q).minus(item.averageCost).abs().gt('0.000000000000000001');
    })) return withUnverifiedBasis;
    return { status: eligible.length ? 'verified' : 'waiting-trades', since, cash: knownCash, capital,
      realized: decimalText(realized) };
  } catch { return blank('unavailable'); }
}

export interface PrincipalMetrics {
  principal: string | null;
  cost: string;
  cash: string | null;
  value: string | null;
  profit: string | null;
  total: string | null;
  verifiedAccountTotal: string | null;
  realized: string | null;
  ledgerStatus: CashLedgerState;
  ledgerSince: string | null;
  pendingOpening?:CashLedgerTrade[];
  percent: string | null;
  weight: string | null;
  costPercent: string | null;
  belowCost: boolean;
  missingPrincipal: boolean;
  /** Accounts drawing on capital entered in another account; only the cost of what they hold is known. */
  sharing: number;
  incomplete: boolean;
}

function metrics(
  accounts: HoldingAccount[], rows: Row[], pending: ReadonlySet<string>,
  ledgers: ReadonlyMap<string,CashLedgerSource>, completeRows: Row[],
): PrincipalMetrics {
  const ids = new Set(accounts.map((account) => account.id));
  // Preserve the old view preferences for unlinked accounts. A real cash
  // ledger must value all positions, including ones hidden in the holdings UI.
  const visible = [
    ...rows.filter(row => ids.has(row.holding.accountId) && !ledgers.has(row.holding.accountId)),
    ...completeRows.filter(row => ids.has(row.holding.accountId) && ledgers.has(row.holding.accountId)),
  ];
  const states = accounts.map(account => ({account, ledger:reconcileCashLedger(
    account, completeRows.filter(row => row.holding.accountId===account.id).map(row => row.holding),
    account.principal === undefined ? undefined : ledgers.get(account.id),
  )}));
  const linked = states.filter(state=>state.ledger.status!=='unlinked');
  const ledgerStatus = linked.find(state=>state.ledger.status!=='verified')?.ledger.status
    ?? (linked.length ? 'verified' : 'unlinked');
  const manualSales = states.filter(state=>state.ledger.status==='unlinked')
    .flatMap(({ account })=>(account.cashAdjustments ?? []).filter(item=>isImportSaleAdjustment(item.note)
      && Date.parse(item.at)> (account.principalSetAt ? Date.parse(account.principalSetAt) : -Infinity)));
  const manualRealized = manualSales.reduce((sum,item)=>sum.plus(item.amount),ZERO());
  const realized = linked.length
    ? linked.every(state=>state.ledger.realized!==null)
      ? linked.reduce((sum,state)=>sum.plus(state.ledger.realized!),manualRealized) : null
    : manualSales.length ? manualRealized : null;
  const waiting = accounts.some((account) => pending.has(account.id));
  const without = accounts.filter((account) => account.principal === undefined).length;
  const sharing = without < accounts.length && accounts.every((account) => sharesCapital(account.currency)) ? without : 0;
  const missingPrincipal = without > sharing;
  // With a cash ledger the capital is broker cash plus the cost of the positions at its start. The
  // typed amount alone would turn every position into profit once the confirmed cash differs from it.
  const principal = missingPrincipal || !accounts.length ? null
    : states.reduce((sum,{account,ledger}) => sum.plus(ledger.capital ?? account.principal ?? 0), ZERO());
  const cost = visible.reduce((sum, row) => sum.plus(row.result.cost), new Money(0));
  const incomplete = waiting || visible.some((row) => row.result.value === null || row.result.profit === null);
  const value = incomplete ? null : visible.reduce((sum, row) => sum.plus(row.result.value!), new Money(0));
  const profit = incomplete ? null : visible.reduce((sum, row) => sum.plus(row.result.profit!), new Money(0));
  const cash = principal === null || waiting || linked.some(state=>state.ledger.cash===null) ? null
    : states.reduce((sum,{account,ledger}) => sum.plus(ledger.status==='unlinked'
      ? new Money(account.principal ?? 0).minus(visible.filter(row=>row.holding.accountId===account.id)
        .reduce((costSum,row)=>costSum.plus(row.result.cost),ZERO())).plus(adjustmentSum(account,account.principalSetAt))
      : ledger.cash!),ZERO());
  // Unknown realised basis does not change a known cash balance or market value.
  const total = cash === null || value === null ? null : cash.plus(value);
  const verifiedAccountTotal = total !== null && total.gt(0) && linked.length===accounts.length && ledgerStatus==='verified'
    ? decimalText(total) : null;
  return {
    principal: principal === null ? null : decimalText(principal),
    cost: decimalText(cost),
    cash: cash === null ? null : decimalText(cash),
    value: value === null ? null : decimalText(value),
    profit: profit === null ? null : decimalText(profit),
    total: total === null ? null : decimalText(total),
    verifiedAccountTotal,
    realized: realized === null ? null : decimalText(realized),
    ledgerStatus,
    ledgerSince: linked.length===1 ? linked[0]!.ledger.since : null,
    pendingOpening: linked.length===1 ? linked[0]!.ledger.pendingOpening : undefined,
    percent: principal === null || principal.lte(0) || total === null ? null : decimalText(total.minus(principal).div(principal).times(100)),
    weight: value === null || total === null || total.isZero() ? null : decimalText(value.div(total).times(100)),
    costPercent: profit === null || cost.isZero() ? null : decimalText(profit.div(cost).times(100)),
    belowCost: cash !== null && cash.isNegative(),
    missingPrincipal,
    sharing,
    incomplete,
  };
}

export function accountPrincipal(
  account: HoldingAccount, rows: Row[], pending: ReadonlySet<string> = new Set(),
  ledger?: CashLedgerSource, completeRows: Row[] = rows,
) {
  return account.principal === undefined ? null : metrics([account], rows, pending,
    ledger ? new Map([[account.id,ledger]]) : new Map(), completeRows);
}

export function principalByCurrency(
  accounts: HoldingAccount[], rows: Row[], pending: ReadonlySet<string> = new Set(),
  ledgers: ReadonlyMap<string,CashLedgerSource> = new Map(), completeRows: Row[] = rows,
) {
  const groups = new Map<HoldingCurrency, PrincipalMetrics>();
  for (const currency of ['TWD', 'USD', 'USDT'] as const) {
    const matching = accounts.filter((account) => account.currency === currency);
    if (matching.length) groups.set(currency, metrics(matching, rows, pending, ledgers, completeRows));
  }
  return groups;
}
