import type { SupabaseClient } from '@supabase/supabase-js';
import { HoldingsError, holdingDecimal, validateHoldingsDocument,
  type CashLedgerSource, type CashLedgerTrade } from './holdings.ts';

/**
 * E-mail statement sync (owner only): link a holdings account to one broker + market, read the
 * processing log, apply stored trades now, skip data blocked as out of order, or unlink. Trades arrive through the statement-sync
 * Cloud Run service; nothing here touches PDFs, passwords or Gmail.
 */
/** Broker → the market its supported e-mail report covers (國泰複委託日報告 = US, 永豐當日成交回報 = TW). */
export const STATEMENT_BROKERS: Record<string, 'TW' | 'US'> = { cathay: 'US', sinopac: 'TW' };
const KIND = { TW: 'tw-broker', US: 'us-broker' } as const;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const missingTable = (error: { code?: string } | null) => error?.code === '42P01' || error?.code === 'PGRST205' || error?.code === 'PGRST202';
const unavailable = () => new HoldingsError(503, '對帳單同步資料表尚未部署，請由維護者套用 atlas_statement_sync.sql。');
const invalid = () => new HoldingsError(400, '對帳單同步設定不正確。');

type Db = SupabaseClient;
interface Link { account_id: string; broker: string; market: 'TW' | 'US' }

async function links(db: Db, owner: string): Promise<Link[]> {
  const { data, error } = await db.from('atlas_statement_links').select('account_id,broker,market').eq('line_user_id', owner);
  if (error) throw missingTable(error) ? unavailable() : new HoldingsError(503, '對帳單同步暫時無法使用。');
  return (data ?? []) as Link[];
}

async function accounts(db: Db, owner: string): Promise<{ id: string; kind: string }[]> {
  const { data, error } = await db.rpc('atlas_holdings_action', { operation: 'list', owner_id: owner, payload: {}, expected_revision: null });
  if (error || data?.status !== 'ok') throw new HoldingsError(503, '持股服務暫時無法使用，請稍後重試。');
  return (data.document.accounts as { account: { id: string; kind: string } }[]).map((entry) => entry.account);
}

/** atlas_statement_apply, or atlas_statement_skip (which applies normally unless the data is out of order). */
async function apply(db: Db, owner: string, link: Link, fn: 'atlas_statement_apply' | 'atlas_statement_skip' = 'atlas_statement_apply') {
  const { data, error } = await db.rpc(fn, { owner_id: owner, broker_code: link.broker, market_code: link.market });
  if (error) throw missingTable(error) ? unavailable() : new HoldingsError(503, '對帳單同步暫時無法使用。');
  if (data?.status === 'skipped')
    return { status: 'skipped', trades: Number(data.trades ?? 0), snapshots: Number(data.snapshots ?? 0),
      ...(data.through ? { through: String(data.through) } : {}) };
  return { status: String(data?.status ?? 'service'), applied: Number(data?.applied ?? 0),
    snapshots: Number(data?.snapshots ?? 0), missingCost: Number(data?.missingCost ?? 0),
    ...(data?.symbol ? { symbol: String(data.symbol) } : {}),
    ...(data?.tradeDate ? { tradeDate: String(data.tradeDate) } : {}) };
}

async function status(db: Db, owner: string) {
  const current = await links(db, owner);
  const { data: messages, error } = await db.from('atlas_statement_messages')
    .select('broker,received_at,report_date,status,trades,processed_at').eq('line_user_id', owner)
    .order('processed_at', { ascending: false }).limit(20);
  if (error) throw missingTable(error) ? unavailable() : new HoldingsError(503, '對帳單同步暫時無法使用。');
  const pending = () => db.from('atlas_statement_trades')
    .select('trade_key', { count: 'exact', head: true }).eq('line_user_id', owner).is('applied_at', null);
  const exactCount = async (query: ReturnType<typeof pending>) => {
    const { count, error } = await query;
    if (error || count === null || !Number.isSafeInteger(count) || count < 0)
      throw new HoldingsError(503, '對帳單同步暫時無法使用。');
    return count;
  };
  // The SQL CHECK constraints bound broker and market, including legacy KGI.
  // Count the disjoint linked/unlinked scopes; never subtract across separate reads.
  const unlinkedScopes = ['cathay', 'sinopac', 'kgi'].flatMap(broker =>
    ['TW', 'US'].filter(market => !current.some(l => l.broker === broker && l.market === market))
      .map(market => `and(broker.eq.${broker},market.eq.${market})`));
  const [counts, unlinkedPending] = await Promise.all([
    Promise.all(current.map(l => exactCount(pending().eq('broker', l.broker).eq('market', l.market)))),
    !current.length ? exactCount(pending())
      : unlinkedScopes.length ? exactCount(pending().or(unlinkedScopes.join(','))) : 0,
  ]);
  return {
    links: current.map((l, i) => ({
      accountId: l.account_id, broker: l.broker, market: l.market, pending: counts[i],
    })),
    unlinkedPending,
    messages: (messages ?? []).map((m) => ({
      broker: m.broker, receivedAt: m.received_at, reportDate: m.report_date, status: m.status, trades: m.trades, processedAt: m.processed_at,
    })),
  };
}

const LEDGER_MAX_TRADES = 1000;

async function ledgerAccounts(db: Db, owner: string) {
  const { data, error } = await db.rpc('atlas_holdings_action', {
    operation: 'list', owner_id: owner, payload: {}, expected_revision: null,
  });
  if (error || data?.status !== 'ok') throw unavailable();
  return validateHoldingsDocument(data.document).accounts;
}

/** The existing admin/owner and cloud gates apply. Return only settled trades
 * attached to these exact owned, linked accounts. No messages or raw statements. */
async function cashLedgers(db: Db, owner: string): Promise<{ accounts: CashLedgerSource[] }> {
  const [current, entries] = await Promise.all([links(db, owner), ledgerAccounts(db, owner)]);
  const known = new Map(entries.filter(e => e.account.principal !== undefined).map(e => [e.account.id, e]));
  const scoped = new Map(current.filter(l => known.get(l.account_id)?.account.kind === KIND[l.market])
    .map(l => [l.account_id,l]));
  if (!scoped.size) return { accounts: [] };
  const result = new Map([...scoped.keys()].map(accountId => [accountId, {
    accountId, revision: known.get(accountId)!.revision, status: 'ready' as const, trades: [] as CashLedgerTrade[],
  }]));
  // Two calendar days of padding cover both exchange-local dates. The
  // client applies the exact cutoff; never count imports by received mail date.
  // An uninitialized linked broker has no cutoff. Don't fetch the owner's historical
  // fills just to display the opening-cash form (an old, large history is not a failure).
  const initialized = [...scoped.keys()].filter(id => {
    const a=known.get(id)!.account;
    return a.principalSetAt && a.principalOpening;
  });
  if (!initialized.length) return {accounts:[...result.values()]};
  const earliest = Math.min(...initialized.map(id => Date.parse(known.get(id)!.account.principalSetAt!)));
  const fromDay = new Date(earliest - 2 * 86400000).toISOString().slice(0, 10);
  const { data, count, error } = await db.from('atlas_statement_trades')
    .select('account_id,broker,market,trade_key,trade_date,applied_at,symbol,side,quantity::text,amount::text,currency,book_before::text,book_after::text,disposition,opening_cash_cutoff,opening_cash_included', { count: 'exact' })
    .eq('line_user_id', owner).in('account_id', initialized)
    .or('disposition.eq.applied,disposition.is.null').not('applied_at', 'is', null).gte('trade_date', fromDay)
    .order('trade_date').order('trade_key').limit(LEDGER_MAX_TRADES);
  const fallback = () => ({accounts:[...result.values()].map(item => initialized.includes(item.accountId)
    ? {accountId:item.accountId,revision:item.revision,status:'unavailable' as const,trades:[]} : item)});
  if (error || !Array.isArray(data) || count === null || count !== data.length || count > LEDGER_MAX_TRADES)
    return fallback();
  try {
    for (const row of data as unknown as Record<string, unknown>[]) {
      const accountId = String(row.account_id);
      const source = scoped.get(accountId);
      const currency = known.get(accountId)?.account.currency;
      if (!source || source.broker !== row.broker || source.market !== row.market || currency !== row.currency
          || (currency !== 'TWD' && currency !== 'USD') || !['buy','sell'].includes(String(row.side))
          || typeof row.symbol !== 'string' || !/^[A-Z0-9][A-Z0-9.\-]{0,31}$/.test(row.symbol)
          || typeof row.trade_key !== 'string' || !row.trade_key.length || row.trade_key.length > 80
          || typeof row.trade_date !== 'string' || !/^\d{4}-\d\d-\d\d$/.test(row.trade_date)
          || !Number.isFinite(Date.parse(row.trade_date)) || new Date(row.trade_date).toISOString().slice(0,10) !== row.trade_date
          || typeof row.applied_at !== 'string' || !Number.isFinite(Date.parse(row.applied_at))) return fallback();
      const cutoff=known.get(accountId)?.account.principalSetAt;
      if(!cutoff||Date.parse(row.applied_at)<=Date.parse(cutoff))continue;
      // A null marker predates the explicit applied/skipped distinction. It is not
      // proof of booking: only accept exact stored before/after share evidence.
      if(row.disposition!=='applied'){
        const localDay=new Date(cutoff).toLocaleDateString('sv-SE',{timeZone:currency==='USD'?'America/New_York':'Asia/Taipei'});
        if(row.trade_date<localDay) continue;
        const units=(n:unknown)=>{const [whole,frac='']=holdingDecimal(n,true).split('.');return BigInt(whole!+frac.padEnd(18,'0'));};
        if(row.disposition!==null||row.book_before==null||row.book_after==null||
            units(row.book_after)!==units(row.book_before)+(row.side==='buy'?1n:-1n)*units(row.quantity)) return fallback();
      }
      const openingCashIncluded=typeof row.opening_cash_cutoff==='string'&&Date.parse(row.opening_cash_cutoff)===Date.parse(cutoff)
        && typeof row.opening_cash_included==='boolean' ? row.opening_cash_included : undefined;
      result.get(accountId)!.trades.push({...(openingCashIncluded===undefined?{}:{openingCashIncluded}),
        id: `${source.broker}:${source.market}:${row.trade_key}`, accountId, symbol: row.symbol,
        tradeDate: row.trade_date, appliedAt: row.applied_at, currency, side: row.side as 'buy' | 'sell',
        quantity: holdingDecimal(row.quantity), amount: holdingDecimal(row.amount,true),
        before: row.book_before == null ? null : holdingDecimal(row.book_before,true),
        after: row.book_after == null ? null : holdingDecimal(row.book_after,true),
      });
    }
  } catch { return fallback(); }
  const [freshLinks,fresh] = await Promise.all([links(db,owner),ledgerAccounts(db,owner)]);
  return { accounts: [...result.values()].map(item => fresh.some(e => e.account.id === item.accountId && e.revision === item.revision)
    && freshLinks.some(l => l.account_id === item.accountId && l.broker === scoped.get(item.accountId)?.broker
      && l.market === scoped.get(item.accountId)?.market) ? item
      : { accountId:item.accountId,revision:item.revision,status:'unavailable',trades:[] }) };
}

export async function handleStatement(db: Db, owner: string, adminId: string | null, body: Record<string, unknown>) {
  if (!adminId || owner !== adminId) throw new HoldingsError(403, '此帳號無對帳單同步權限。');
  const action = body.action;
  if (action === 'holdings.statement.status') return status(db, owner);
  if (action === 'holdings.statement.cashLedger') return cashLedgers(db, owner);
  const accountId = typeof body.accountId === 'string' && uuid.test(body.accountId) ? body.accountId.toLowerCase() : null;
  if (!accountId) throw invalid();
  if (action === 'holdings.statement.link') {
    const broker = body.broker;
    const market = typeof broker === 'string' && Object.hasOwn(STATEMENT_BROKERS, broker) ? STATEMENT_BROKERS[broker]! : null;
    if (!market || body.market !== market) throw invalid();
    const known = await accounts(db, owner);
    const account = known.find((a) => a.id === accountId);
    if (!account || account.kind !== KIND[market]) throw new HoldingsError(400, '請先建立相同市場的持股帳戶。');
    const current = await links(db, owner);
    // A link left behind by a deleted account must not block linking a new one.
    const stale = current.filter((l) => l.broker === broker && l.market === market && !known.some((a) => a.id === l.account_id));
    for (const l of stale) await db.from('atlas_statement_links').delete().eq('line_user_id', owner).eq('account_id', l.account_id);
    if (current.some((l) => l.account_id !== accountId && l.broker === broker && l.market === market && !stale.includes(l)))
      throw new HoldingsError(409, '這家券商的此市場已連結另一個帳戶。');
    const { error } = await db.from('atlas_statement_links')
      .upsert({ line_user_id: owner, account_id: accountId, broker, market }, { onConflict: 'line_user_id,account_id' });
    if (error) throw missingTable(error) ? unavailable() : new HoldingsError(409, '這家券商的此市場已連結另一個帳戶。');
    return apply(db, owner, { account_id: accountId, broker: broker as string, market });
  }
  const link = (await links(db, owner)).find((l) => l.account_id === accountId);
  if (action === 'holdings.statement.apply') {
    if (!link) throw new HoldingsError(404, '此帳戶尚未連結對帳單同步。');
    return apply(db, owner, link);
  }
  if (action === 'holdings.statement.skip') {
    if (!link) throw new HoldingsError(404, '此帳戶尚未連結對帳單同步。');
    return apply(db, owner, link, 'atlas_statement_skip');
  }
  if (action === 'holdings.statement.unlink') {
    const { error } = await db.from('atlas_statement_links').delete().eq('line_user_id', owner).eq('account_id', accountId);
    if (error) throw new HoldingsError(503, '對帳單同步暫時無法使用。');
    return { unlinked: !!link };
  }
  throw invalid();
}
