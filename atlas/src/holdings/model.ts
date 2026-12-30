import Decimal from 'decimal.js';
export * from '../../../supabase/functions/user-settings/holdings';
import {
  validateHoldingsDocument, validateImportSales, validateCashAdjustmentInput,
  IMPORT_SALE_NOTE, IMPORT_BASIS_NOTE, CASH_ADJUSTMENTS_MAX,
  type ImportSale, type HoldingAccount,
  type Holding,
  type HoldingsDocument,
} from '../../../supabase/functions/user-settings/holdings';

export const Money = Decimal.clone({ precision: 80, rounding: Decimal.ROUND_HALF_UP });
export const emptyHoldings = (): HoldingsDocument => ({ version: 1, accounts: [] });
export function decimalText(value: Decimal.Value): string {
  return new Money(value).toFixed(18).replace(/\.?0+$/, '') || '0';
}
export function formatAmount(value: string | null | undefined, digits = 2) {
  if (value == null) return '—';
  const [integer, fraction] = new Money(value).toFixed(digits).split('.');
  return integer!.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction === undefined ? '' : `.${fraction}`);
}
export function replaceAccount(
  document: HoldingsDocument,
  account: HoldingAccount,
  holdings: Holding[],
): HoldingsDocument {
  const previous = document.accounts.find((a) => a.account.id === account.id);
  return validateHoldingsDocument({
    version: 1,
    accounts: [
      ...document.accounts.filter((a) => a.account.id !== account.id),
      {
        account: {
          ...account,
          // A position-only import from older UI must preserve the ledger.
          ...(previous?.account.principal !== undefined ? { principal: previous.account.principal } : {}),
          principalSetAt: previous?.account.principalSetAt,
          principalOpening: previous?.account.principalOpening,
          cashAdjustments: previous?.account.cashAdjustments,
        },
        holdings,
        revision: (previous?.revision ?? 0) + 1,
      },
    ],
  });
}
/** Apply position changes and their two cash legs as one immutable document. The RPC
 * repeats the same checks against the locked old positions for cloud accounts. */
export function replaceWithSales(document: HoldingsDocument, account: HoldingAccount, holdings: Holding[],
  rawSales: ImportSale[], revision: number, at: string): HoldingsDocument {
  const previous = document.accounts.find(entry => entry.account.id === account.id);
  if (!previous || previous.revision !== revision || !previous.account.principal
    || previous.account.kind === 'crypto-exchange' || previous.account.broker === 'mexc'
    || previous.holdings.some(h => h.source === 'api')
    || account.kind !== previous.account.kind || account.currency !== previous.account.currency || account.broker !== previous.account.broker)
    throw new Error('帳戶或庫存已變更，請重新核對。');
  const next = replaceAccount(document,account,holdings);
  const entry = next.accounts.find(row => row.account.id === account.id)!;
  const adjustments = [...(entry.account.cashAdjustments ?? [])];
  for (const sale of validateImportSales(rawSales)) {
    const old = previous.holdings.find(row => row.symbol === sale.symbol);
    const current = entry.holdings.find(row => row.symbol === sale.symbol);
    const quantity = new Money(old?.quantity ?? 0).minus(current?.quantity ?? 0);
    if (!old || !quantity.gt(0) || adjustments.some(r => r.id === sale.id || r.id === sale.basisId))
      throw new Error('持股已變更，請重開匯入預覽。');
    const unit = account.currency === 'TWD' && quantity.mod(1000).isZero() ? decimalText(quantity.div(1000)) + ' 張' : decimalText(quantity) + ' 股';
    const amount = decimalText(quantity.times(sale.price));
    const cost = decimalText(quantity.times(old.averageCost).negated());
    adjustments.push({...validateCashAdjustmentInput({id:sale.id,amount,
      note:IMPORT_SALE_NOTE + '匯入時賣出 ' + sale.symbol + ' ' + unit + ' @ ' + decimalText(sale.price)}),at});
    if (cost !== '0') adjustments.push({...validateCashAdjustmentInput({id:sale.basisId,amount:cost,
      note:IMPORT_BASIS_NOTE + '已釋出持股成本 ' + sale.symbol}),at});
  }
  entry.account.cashAdjustments = adjustments;
  if (adjustments.length > CASH_ADJUSTMENTS_MAX || new TextEncoder().encode(JSON.stringify(entry.account)).length > 4096)
    throw new Error('現金紀錄已達上限，持股未修改。');
  return validateHoldingsDocument(next);
}
export interface HoldingQuote {
  price: string;
  previous: string | null;
  asOf: string;
  source: string;
  liveState?: 'live' | 'delayed';
}
export interface SellCosts {
  enabled: boolean;
  discount: string;
  etfs: ReadonlySet<string>;
}
export interface HoldingValue {
  value: string | null;
  cost: string;
  profit: string | null;
  percent: string | null;
  today: string | null;
  fee: string | null;
}
export function valueHolding(holding: Holding, quote: HoldingQuote | undefined, costs?: SellCosts): HoldingValue {
  const quantity = new Money(holding.quantity),
    cost = quantity.times(holding.averageCost);
  const empty = { value: null, cost: decimalText(cost), profit: null, percent: null, today: null, fee: null };
  if (!quote || !new Money(quote.price).isPositive()) return empty;
  const value = quantity.times(quote.price);
  let fee = new Money(0);
  if (costs?.enabled && holding.market === 'TW') {
    const discount = new Money(costs.discount);
    if (discount.isNegative() || discount.gt(1)) throw new Error('手續費折扣請填 0～1。');
    fee = value.times(new Money('0.001425').times(discount).plus(costs.etfs.has(holding.symbol) ? '0.001' : '0.003'));
  }
  const profit = value.minus(fee).minus(cost);
  return {
    value: decimalText(value),
    cost: decimalText(cost),
    profit: decimalText(profit),
    percent: cost.isZero() ? null : decimalText(profit.div(cost).times(100)),
    today: quote.previous === null ? null : decimalText(quantity.times(new Money(quote.price).minus(quote.previous))),
    fee: decimalText(fee),
  };
}
export interface FxRate {
  currency: 'USD' | 'USDT';
  twd: string;
  asOf: string;
}
export function summarizeHoldings(rows: { holding: Holding; result: HoldingValue }[], rates: FxRate[]) {
  const currencies = new Map<
    string,
    { value: Decimal; cost: Decimal; profit: Decimal; today: Decimal; missing: number; missingToday: number }
  >();
  for (const { holding, result } of rows) {
    const group = currencies.get(holding.costCurrency) ?? {
      value: new Money(0),
      cost: new Money(0),
      profit: new Money(0),
      today: new Money(0),
      missing: 0,
      missingToday: 0,
    };
    group.cost = group.cost.plus(result.cost);
    if (result.value !== null && result.profit !== null) {
      group.value = group.value.plus(result.value);
      group.profit = group.profit.plus(result.profit);
    } else group.missing++;
    if (result.today !== null) group.today = group.today.plus(result.today);
    else group.missingToday++;
    currencies.set(holding.costCurrency, group);
  }
  let twd = new Money(0),
    profitTwd = new Money(0),
    missing = 0;
  for (const [currency, group] of currencies) {
    const rate = currency === 'TWD' ? '1' : rates.find((rate) => rate.currency === currency)?.twd;
    missing += group.missing;
    if (rate) {
      twd = twd.plus(group.value.times(rate));
      profitTwd = profitTwd.plus(group.profit.times(rate));
    } else missing++;
  }
  return { currencies, twd: decimalText(twd), profitTwd: decimalText(profitTwd), partial: missing > 0 };
}
