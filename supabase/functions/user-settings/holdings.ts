/** Shared, data-only holdings contract. Errors deliberately never interpolate personal input. */
export const HOLDINGS_LIMITS = { accounts: 30, total: 2000, perAccount: 1000 } as const;
export type HoldingMarket = 'TW' | 'US' | 'CRYPTO';
export type HoldingCurrency = 'TWD' | 'USD' | 'USDT';
export type AccountKind = 'tw-broker' | 'us-broker' | 'crypto-exchange';
export type HoldingSource = 'import' | 'paste' | 'manual' | 'api';
export type Broker = 'cathay' | 'sinopac' | 'kgi' | 'pocket' | 'mexc' | 'firstrade' | 'other';
export interface ColumnMapping {
  fingerprint: string;
  symbol: number;
  quantity: number;
  average?: number;
  total?: number;
  unit: 'shares' | 'lots';
}
export interface HoldingAccount {
  id: string;
  name: string;
  kind: AccountKind;
  currency: HoldingCurrency;
  broker: Broker;
  mapping?: ColumnMapping;
  principal?: string;
  principalSetAt?: string;
  /** Compact immutable opening lots; absent when the saved basis is unavailable. */
  principalOpening?: [symbol: string, quantity: string, averageCost: string][];
  cashAdjustments?: CashAdjustment[];
}
export interface CashAdjustment { id: string; amount: string; note: string; at: string; opening?: true; openingCash?:string }
export const CASH_ADJUSTMENTS_MAX = 20;
// Reserved note prefixes preserve the v1 adjustment shape for older clients.
export const IMPORT_SALE_NOTE = '【匯入成交】';
export const IMPORT_BASIS_NOTE = '【匯入成本】';
export const isImportSaleAdjustment = (note: string) => note.startsWith(IMPORT_SALE_NOTE) || note.startsWith(IMPORT_BASIS_NOTE);
export interface ImportSale { symbol: string; price: string; id: string; basisId: string }
export interface CashLedgerTrade {
  /** Only set for the exact opening timestamp, from this owner's explicit reconciliation. */
  openingCashIncluded?:boolean;
  id: string;
  accountId: string;
  symbol: string;
  tradeDate: string;
  appliedAt: string;
  quantity: string;
  amount: string;
  side: 'buy' | 'sell';
  currency: 'TWD' | 'USD';
  before: string | null;
  after: string | null;
}
export interface CashLedgerSource {
  accountId: string;
  revision: number;
  status: 'ready' | 'unavailable' | 'loading';
  trades: readonly CashLedgerTrade[];
}

export interface Holding {
  id: string;
  accountId: string;
  symbol: string;
  market: HoldingMarket;
  quantity: string;
  averageCost: string;
  costCurrency: HoldingCurrency;
  source: HoldingSource;
  updatedAt: string;
}
export interface HoldingAccountState {
  account: HoldingAccount;
  holdings: Holding[];
  revision: number;
}
export interface HoldingsDocument {
  version: 1;
  accounts: HoldingAccountState[];
}
export class HoldingsError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}
function fail(): never {
  throw new HoldingsError(400, '持股資料格式不正確，請檢查欄位與數量。');
}
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
export function holdingsId(value: unknown): string {
  if (typeof value !== 'string' || !uuid.test(value)) fail();
  return value.toLowerCase();
}
export function holdingsObject(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) fail();
  return value as Record<string, unknown>;
}
function keys(row: Record<string, unknown>, allowed: string[]) {
  if (Object.keys(row).some((key) => !allowed.includes(key))) fail();
}
function choice<T extends string>(value: unknown, allowed: readonly T[]): T {
  if (!allowed.includes(value as T)) fail();
  return value as T;
}
export function holdingDecimal(value: unknown, zero = false): string {
  if (
    typeof value !== 'string' ||
    !/^(?:0|[1-9]\d{0,14})(?:\.\d{1,18})?$/.test(value) ||
    (!zero && !/[1-9]/.test(value))
  )
    fail();
  return value as string;
}
// Broker cash may be negative (margin/debit settlement); unlike principal, it is not a cost.
export function brokerOpeningCash(value:unknown):string {
  if(typeof value!=='string') fail();
  const negative=value.startsWith('-');
  const magnitude=holdingDecimal(negative ? value.slice(1) : value,true);
  return /[1-9]/.test(magnitude) ? (negative ? '-':'')+magnitude : '0';
}
export function accountMarket(account: HoldingAccount): HoldingMarket {
  return account.kind === 'tw-broker' ? 'TW' : account.kind === 'us-broker' ? 'US' : 'CRYPTO';
}
function ledgerTimestamp(value: unknown) {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(value)
      || !Number.isFinite(Date.parse(value)) || new Date(value).toISOString() !== value) fail();
  return value;
}
export function validateCashAdjustmentInput(value: unknown) {
  const row = holdingsObject(value);
  keys(row, ['id', 'amount', 'note']);
  const id = holdingsId(row.id);
  if (typeof row.amount !== 'string' || !/^-?(?:0|[1-9]\d{0,14})(?:\.\d{1,18})?$/.test(row.amount)
      || !/[1-9]/.test(row.amount) || typeof row.note !== 'string' || !row.note.trim()
      || row.note.length > 80 || /[\x00-\x1f\x7f]/.test(row.note)) fail();
  return { id, amount: row.amount, note: row.note.trim() };
}
export function validateImportSales(value: unknown): ImportSale[] {
  if (!Array.isArray(value) || !value.length || value.length > CASH_ADJUSTMENTS_MAX) fail();
  const sales = value.map(raw => {
    const row = holdingsObject(raw);
    keys(row, ['symbol','price','id','basisId']);
    if (typeof row.symbol !== 'string' || !/^[A-Z0-9][A-Z0-9./-]{0,31}$/.test(row.symbol)) fail();
    return { symbol: row.symbol, price: holdingDecimal(row.price), id: holdingsId(row.id), basisId: holdingsId(row.basisId) };
  });
  if (new Set(sales.map(row => row.symbol)).size !== sales.length
    || new Set(sales.flatMap(row => [row.id,row.basisId])).size !== 2 * sales.length) fail();
  return sales;
}
export function validateHoldingAccount(value: unknown): HoldingAccount {
  const row = holdingsObject(value);
  keys(row, ['id', 'name', 'kind', 'currency', 'broker', 'mapping', 'principal', 'principalSetAt', 'principalOpening', 'cashAdjustments']);
  const id = holdingsId(row.id);
  if (typeof row.name !== 'string' || !row.name.trim() || row.name.length > 40 || /[\x00-\x1f\x7f]/.test(row.name))
    fail();
  const kind = choice(row.kind, ['tw-broker', 'us-broker', 'crypto-exchange'] as const);
  const currency = choice(row.currency, ['TWD', 'USD', 'USDT'] as const);
  if (currency !== ({ 'tw-broker': 'TWD', 'us-broker': 'USD', 'crypto-exchange': 'USDT' } as const)[kind]) fail();
  const broker = choice(row.broker, ['cathay', 'sinopac', 'kgi', 'pocket', 'mexc', 'firstrade', 'other'] as const);
  let mapping: ColumnMapping | undefined;
  if (row.mapping !== undefined) {
    const m = holdingsObject(row.mapping);
    keys(m, ['fingerprint', 'symbol', 'quantity', 'average', 'total', 'unit']);
    if (typeof m.fingerprint !== 'string' || !/^[a-f0-9]{64}$/.test(m.fingerprint)) fail();
    for (const key of ['symbol', 'quantity', 'average', 'total'])
      if (m[key] !== undefined && (!Number.isInteger(m[key]) || Number(m[key]) < 0 || Number(m[key]) > 127)) fail();
    if (m.symbol === undefined || m.quantity === undefined || (m.average === undefined && m.total === undefined))
      fail();
    const columns = [m.symbol, m.quantity, m.average, m.total].filter((v) => v !== undefined);
    if (new Set(columns).size !== columns.length) fail();
    mapping = {
      fingerprint: m.fingerprint,
      symbol: Number(m.symbol),
      quantity: Number(m.quantity),
      ...(m.average === undefined ? {} : { average: Number(m.average) }),
      ...(m.total === undefined ? {} : { total: Number(m.total) }),
      unit: choice(m.unit, ['shares', 'lots'] as const),
    };
  }
  const principal = row.principal === undefined ? undefined : holdingDecimal(row.principal);
  const principalSetAt = row.principalSetAt === undefined ? undefined : ledgerTimestamp(row.principalSetAt);
  let principalOpening: HoldingAccount['principalOpening'];
  if (row.principalOpening !== undefined) {
    if (!principalSetAt || !principal || !Array.isArray(row.principalOpening) || row.principalOpening.length > 60) fail();
    principalOpening = row.principalOpening.map((item: unknown) => {
      if (!Array.isArray(item) || item.length !== 3 || typeof item[0] !== 'string'
          || !/^[A-Z0-9][A-Z0-9./-]{0,31}$/.test(item[0])) fail();
      return [item[0], holdingDecimal(item[1]), holdingDecimal(item[2], true)];
    });
    if (new Set(principalOpening.map(([symbol]) => symbol)).size !== principalOpening.length) fail();
  }
  let cashAdjustments: CashAdjustment[] | undefined;
  if (row.cashAdjustments !== undefined) {
    if (!Array.isArray(row.cashAdjustments) || row.cashAdjustments.length > CASH_ADJUSTMENTS_MAX) fail();
    cashAdjustments = row.cashAdjustments.map((item: unknown) => {
      const adjustment = holdingsObject(item);
      keys(adjustment, ['id', 'amount', 'note', 'at', 'opening', 'openingCash']);
      if (adjustment.opening !== undefined && adjustment.opening !== true) fail();
      // This marker is generated by the atomic starting-balance RPC; it is
      // not accepted by the manual adjustment input validator. A zero change
      // still records the owner's confirmed cash and timestamp.
      if(adjustment.openingCash!==undefined && adjustment.opening!==true) fail();
      const original=adjustment.openingCash===undefined?{}:{openingCash:brokerOpeningCash(adjustment.openingCash)};
      if (adjustment.opening === true && adjustment.note !== '券商起始現金') fail();
      if (adjustment.opening === true && adjustment.amount === '0') {
        return {id:holdingsId(adjustment.id), amount:'0', note:'券商起始現金', ...original,
          at:ledgerTimestamp(adjustment.at), opening:true as const};
      }
      return { ...validateCashAdjustmentInput({id: adjustment.id, amount: adjustment.amount, note: adjustment.note}),
        at: ledgerTimestamp(adjustment.at), ...original, ...(adjustment.opening === true ? {opening:true as const} : {}) };
    });
    if (new Set(cashAdjustments.map((item) => item.id)).size !== cashAdjustments.length) fail();
  }
  return { id, name: row.name.trim(), kind, currency, broker, ...(mapping ? { mapping } : {}),
    ...(principal === undefined ? {} : { principal }), ...(principalSetAt ? { principalSetAt } : {}),
    ...(principalOpening ? { principalOpening } : {}), ...(cashAdjustments ? { cashAdjustments } : {}) };
}
export function validateHolding(value: unknown, account?: HoldingAccount): Holding {
  const row = holdingsObject(value);
  keys(row, ['id', 'accountId', 'symbol', 'market', 'quantity', 'averageCost', 'costCurrency', 'source', 'updatedAt']);
  const id = holdingsId(row.id),
    accountId = holdingsId(row.accountId);
  const market = choice(row.market, ['TW', 'US', 'CRYPTO'] as const);
  const currency = choice(row.costCurrency, ['TWD', 'USD', 'USDT'] as const);
  if (
    typeof row.symbol !== 'string' ||
    !(
      market === 'TW'
        ? /^\d{4,6}[A-Z]?\.(TW|TWO)$/
        : market === 'US'
          ? /^[A-Z][A-Z0-9.-]{0,19}$/
          : /^[A-Z0-9]{1,20}\/USDT$/
    ).test(row.symbol)
  )
    fail();
  if (currency !== ({ TW: 'TWD', US: 'USD', CRYPTO: 'USDT' } as const)[market]) fail();
  if (account && (account.id !== accountId || accountMarket(account) !== market || account.currency !== currency))
    fail();
  if (
    typeof row.updatedAt !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}T/.test(row.updatedAt) ||
    !Number.isFinite(Date.parse(row.updatedAt))
  )
    fail();
  return {
    id,
    accountId,
    symbol: row.symbol,
    market,
    quantity: holdingDecimal(row.quantity),
    averageCost: holdingDecimal(row.averageCost, true),
    costCurrency: currency,
    source: choice(row.source, ['import', 'paste', 'manual', 'api'] as const),
    updatedAt: row.updatedAt,
  };
}
export function validateAccountState(value: unknown): HoldingAccountState {
  const row = holdingsObject(value),
    account = validateHoldingAccount(row.account);
  if (
    !Array.isArray(row.holdings) ||
    row.holdings.length > HOLDINGS_LIMITS.perAccount ||
    !Number.isSafeInteger(row.revision) ||
    Number(row.revision) < 0
  )
    fail();
  const holdings = (row.holdings as unknown[]).map((item) => validateHolding(item, account));
  if (
    new Set(holdings.map((item) => item.symbol)).size !== holdings.length ||
    new Set(holdings.map((item) => item.id)).size !== holdings.length
  )
    fail();
  return { account, holdings, revision: Number(row.revision) };
}
export function validateHoldingsDocument(value: unknown): HoldingsDocument {
  const row = holdingsObject(value);
  if (row.version !== 1 || !Array.isArray(row.accounts) || row.accounts.length > HOLDINGS_LIMITS.accounts) fail();
  const accounts = (row.accounts as unknown[]).map(validateAccountState);
  if (
    new Set(accounts.map((entry) => entry.account.id)).size !== accounts.length ||
    accounts.reduce((sum, a) => sum + a.holdings.length, 0) > HOLDINGS_LIMITS.total
  )
    fail();
  return { version: 1, accounts };
}
export function holdingsRevision(value: unknown): number | null {
  if (value === null) return null;
  if (!Number.isSafeInteger(value) || Number(value) < 0) fail();
  return Number(value);
}

interface HoldingsDatabase {
  rpc(name: string, params: Record<string, unknown>): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
}
/** Call only after requireCloudStorage. Ownership always comes from the verified session. */
export async function handleHoldings(db: HoldingsDatabase, owner: string, body: Record<string, unknown>) {
  const operation = String(body.action).slice('holdings.'.length);
  if (operation === 'initializeCash' || operation==='confirmCashBoundary') {
    const rev = holdingsRevision(body.expectedRevision);
    if (rev === null) fail();
    const shared={actor:owner,account_key:holdingsId(body.accountId),expected_revision:rev};
    if(operation==='confirmCashBoundary' && (typeof body.included!=='boolean'||typeof body.tradeId!=='string'
        ||body.tradeId.length>100||!/^[a-z]+:(?:TW|US):[^\x00-\x1f\x7f]{1,80}$/.test(body.tradeId))) fail();
    const {data,error} = operation==='initializeCash'
      ? await db.rpc('atlas_initialize_broker_cash',{...shared,cash_value:brokerOpeningCash(body.cash),receipt_key:holdingsId(body.receiptId)})
      : await db.rpc('atlas_broker_cash_boundary',{...shared,trade_ref:body.tradeId,basis_stamp:ledgerTimestamp(body.since),included:body.included});
    if (error) throw new HoldingsError(503,'現金起點未能儲存，請重新讀取帳戶。');
    const reply = holdingsObject(data);
    if (reply.status === 'conflict') throw new HoldingsError(409,'帳戶已變更，請先重新載入。');
    if (reply.status === 'limit') throw new HoldingsError(400,'起點資料超過可儲存範圍；既有資料未變更。');
    if (reply.status !== 'ok') throw new HoldingsError(400,'此帳戶無法設定新的券商現金起點。');
    return validateHoldingsDocument(reply.document);
  }
  if (operation === 'historySettings' || operation === 'historyLatest' || operation === 'historyClosed') {
    const account = body.accountId == null ? null : holdingsId(body.accountId);
    const after = body.after ?? null;
    if (operation === 'historyClosed' && (!account || (after !== null && (typeof after !== 'string' ||
      !/^\d{4}-\d\d-\d\d\|[A-Z0-9.\-]{1,32}\|\d{12}$/.test(after))))) fail();
    const fn = {historySettings:'atlas_history_settings', historyLatest:'atlas_history_latest',
      historyClosed:'atlas_history_closed'}[operation];
    const {data,error} = await db.rpc(fn, {actor:owner, account_key:account,
      ...(operation==='historyClosed' ? {after_key:after} : {})});
    if (error || !data) throw new HoldingsError(503,'無法讀取私人紀錄，請稍後再試。');
    return data;
  }
  if (operation === 'historyCapture') {
    if (typeof body.enabled !== 'boolean') fail();
    const {data, error} = await db.rpc('atlas_position_history_capture', {
      actor: owner, account_key: holdingsId(body.accountId), enabled: body.enabled,
    });
    if (error || data !== true) throw new HoldingsError(503, '無法變更此帳戶的歷史設定，請重新載入確認。');
    return {saved:true};
  }
  if (operation === 'historyWeek') {
    const week = body.week;
    if (typeof week !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(week)) fail();
    const date = new Date(week + 'T00:00:00Z');
    if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== week || date.getUTCDay() !== 1) fail();
    const after = body.after ?? null;
    if (after !== null && (typeof after !== 'string' || after.length > 180 || /[^a-zA-Z0-9.\-:|/]/.test(after))) fail();
    const { data, error } = await db.rpc('atlas_position_history_week', {
      actor: owner, monday: week, account_key: body.accountId == null ? null : holdingsId(body.accountId), after_key: after,
    });
    if (error || !data) throw new HoldingsError(503, '無法讀取持股歷史，請稍後重試或確認歷史服務已部署。');
    return data;
  }
  let payload: Record<string, unknown> = {},
    expected: number | null = null;
  if (operation === 'replaceAccount' || operation === 'replaceWithSales') {
    const account = validateHoldingAccount(body.account);
    const entry = validateAccountState({ account, holdings: body.holdings, revision: 0 });
    payload = { account: entry.account, holdings: entry.holdings };
    expected = holdingsRevision(body.expectedRevision);
    if (operation === 'replaceWithSales') {
      if (expected === null) fail();
      payload.sales = validateImportSales(body.sales);
    }
  } else if (operation === 'setPrincipal') {
    payload = { accountId: holdingsId(body.accountId), principal: body.principal === null ? null : holdingDecimal(body.principal) };
    expected = holdingsRevision(body.expectedRevision);
    if (expected === null) fail();
  } else if (operation === 'adjustCash') {
    const adjustment = validateCashAdjustmentInput(body.adjustment);
    if (isImportSaleAdjustment(adjustment.note)) fail();
    payload = { accountId: holdingsId(body.accountId), adjustment };
    expected = holdingsRevision(body.expectedRevision);
    if (expected === null) fail();
  } else if (operation === 'upsert') {
    const holding = validateHolding(body.holding);
    payload = { accountId: holding.accountId, holding };
    expected = holdingsRevision(body.expectedRevision);
    if (expected === null) fail();
  } else if (operation === 'delete' || operation === 'deleteAccount') {
    payload = {
      accountId: holdingsId(body.accountId),
      ...(operation === 'delete' ? { holdingId: holdingsId(body.holdingId) } : {}),
    };
    expected = holdingsRevision(body.expectedRevision);
    if (expected === null) fail();
  } else if (operation !== 'list') fail();
  let result: { data: unknown; error: { code?: string } | null };
  try {
    result = await db.rpc('atlas_holdings_action', {
      operation,
      owner_id: owner,
      payload,
      expected_revision: expected,
    });
  } catch {
    throw new HoldingsError(503, '無法確認持股操作結果，請重新載入持股。');
  }
  if (result.error) {
    if (['PGRST202', 'PGRST205', '42883', '42P01'].includes(result.error.code ?? ''))
      throw new HoldingsError(503, '雲端持股尚未啟用，請由維護者完成持股設定。');
    throw new HoldingsError(503, '持股服務暫時無法使用，請稍後重試。');
  }
  const data = holdingsObject(result.data);
  if (data.status === 'conflict') throw new HoldingsError(409, '持股已在其他裝置更新，請重新載入後再操作。');
  if (data.status === 'limit') throw new HoldingsError(400, '持股或帳戶數量已達上限。');
  if (data.status !== 'ok') throw new HoldingsError(400, '持股操作無法完成，請重新載入後再試。');
  return validateHoldingsDocument(data.document);
}
