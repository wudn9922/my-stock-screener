import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import type { CashLedgerSource, CashLedgerTrade, FxRate, HoldingAccount, HoldingAccountState, HoldingQuote } from '../src/holdings/model';
import type { MexcConnection } from '../src/holdings/mexc';
import * as stores from '../src/holdings/store';
import { brokerCapital, capitalAccounts, mexcCapital, pickCapital, withCombined, type CapitalOption, type MexcCapitalState } from '../src/risk/riskCapital';
import { useRiskCapital } from '../src/risk/useRiskCapital';

const since = '2026-12-17T03:00:00.000Z';
const account = (patch: Partial<HoldingAccount> = {}): HoldingAccount => ({ id: 'tw', name: '永豐', kind: 'tw-broker', currency: 'TWD', broker: 'sinopac',
  principal: '1000000', principalSetAt: since, principalOpening: [['2330.TW', '1000', '100']], ...patch });
const entry = (patch: Partial<HoldingAccount> = {}, quantity = '1000', averageCost = '100'): HoldingAccountState => {
  const owner = account(patch);
  return { account: owner, revision: 1, holdings: [{ id: 'h', accountId: owner.id, symbol: owner.currency === 'TWD' ? '2330.TW' : 'AAPL', market: owner.currency === 'TWD' ? 'TW' : 'US',
    quantity, averageCost, costCurrency: owner.currency, source: 'import', updatedAt: since }] };
};
const trade: CashLedgerTrade = { id: 't', accountId: 'tw', symbol: '2330.TW', tradeDate: '2026-12-21', appliedAt: '2026-12-21T09:00:00Z', quantity: '500', amount: '60000', side: 'sell', currency: 'TWD', before: '1000', after: '500' };
const ledger = (trades: CashLedgerTrade[] = [], status: CashLedgerSource['status'] = 'ready'): CashLedgerSource => ({ accountId: 'tw', revision: 1, status, trades });
const quote: HoldingQuote = { price: '110', previous: null, asOf: '2026-12-21', source: 'test' };
const quotes = new Map([['2330.TW', quote], ['AAPL', quote]]);

describe('broker account capital by ledger state', () => {
  it('verified: reconciled cash plus holdings', () => {
    expect(brokerCapital(entry({}, '500'), ledger([trade]), quotes)).toMatchObject({ status: 'verified', amount: '1015000', cash: '960000' });
    // A price from an old source is still a price, but no longer "verified".
    expect(brokerCapital(entry({}, '500'), ledger([trade]), new Map([['2330.TW', { ...quote, dated: true }]]))).toMatchObject({ status: 'estimated', amount: '1015000', note: expect.stringContaining('較早的收盤價') });
  });
  it('values every Taiwan account against the shared capital', () => {
    const kgi: HoldingAccountState = { ...entry({ id: 'kgi', broker: 'kgi', principal: undefined }), revision: 1 };
    expect(brokerCapital(entry({}, '500'), ledger([trade]), quotes, [kgi]))
      .toMatchObject({ status: 'estimated', amount: '1025000', cash: '860000', note: expect.stringContaining('共用總資金的 1 個台股帳戶') });
  });
  it.each([
    ['waiting-trades', entry(), ledger(), '還沒有成交紀錄', '1010000', '900000'],
    ['unreconciled with known cash', entry({}, '700'), ledger([trade]), '待核對', '1037000', '960000'],
    ['unlinked', entry(), undefined, '沒有連結對帳單', '1010000', '900000'],
  ])('%s: usable, labelled as an estimate with the reason', (_, row, source, note, amount, cash) => {
    expect(brokerCapital(row, source, quotes)).toMatchObject({ status: 'estimated', note: expect.stringContaining(note), amount, cash });
  });
  it.each([
    ['missing principal', entry({ principal: undefined }), undefined, '還沒設定本金'],
    ['basis', entry({ principalOpening: undefined }), ledger(), '尚未設定券商現金起點'],
    ['unavailable', entry(), ledger([], 'unavailable'), '讀取失敗'],
    ['opening-day trades pending', entry(), ledger([{ ...trade, tradeDate: '2026-12-17' }]), '起算日的成交還沒核對'],
  ])('%s: no number, one line that says what to do', (_, row, source, note) => {
    expect(brokerCapital(row, source, quotes)).toMatchObject({ status: 'unusable', amount: null, cash: null, note: expect.stringContaining(note) });
    expect(brokerCapital(row, source, quotes).note).toContain('我的 › 持股');
  });
  it('waits while the ledger or prices load, and never values a holding without a quote', () => {
    expect(brokerCapital(entry(), ledger([], 'loading'), quotes).status).toBe('loading');
    expect(brokerCapital(entry(), ledger(), null).status).toBe('loading');
    expect(brokerCapital(entry(), ledger(), new Map())).toMatchObject({ status: 'unusable', amount: null, note: expect.stringContaining('2330.TW') });
  });
});

describe('MEXC capital in USD', () => {
  const mexc: HoldingAccountState = { account: { id: 'mx', name: 'MEXC', kind: 'crypto-exchange', currency: 'USDT', broker: 'mexc' }, holdings: [], revision: 1 };
  const connection = { accountId: 'mx', syncedAt: '2026-12-21T06:05:00Z', quotes: {}, balances: [{ asset: 'USDT', symbol: 'USDT/USDT', free: '100', locked: '0', quantity: '100' }] } as unknown as MexcConnection;
  const ready: MexcCapitalState = { loading: false, connection, skippedAssets: 0,
    futures: { status: 'ok', account: { equity: '900', available: '400', positionMargin: '500', unrealized: '0' }, positions: [], skippedPositions: 0 } };
  const rates: FxRate[] = [{ currency: 'USD', twd: '32', asOf: '2026-12-21' }, { currency: 'USDT', twd: '31.68', asOf: '2026-12-21' }];
  it('converts equity and cash with the holdings FX rates and says so', () => {
    expect(mexcCapital(mexc, ready, rates)).toMatchObject({ status: 'estimated', amount: '990', cash: '495', note: expect.stringMatching(/0\.9900 USD.*12\/21\s14:05/) });
    expect(mexcCapital(mexc, { ...ready, skippedAssets: undefined }, rates)).toMatchObject({ amount: '990', note: expect.stringContaining('不支援的幣種未計入') });
  });
  it('counts priced assets the holdings cannot list and names the ones without a price', () => {
    expect(mexcCapital(mexc, { ...ready, skippedAssets: 2, skippedValue: { usdt: '100', unpriced: 1 } }, rates))
      .toMatchObject({ status: 'estimated', amount: '1089', note: expect.stringContaining('1 種資產沒有報價、未計入') });
  });
  it.each([[[]], [[rates[0]!]], [[rates[1]!]]])('never assumes 1:1 when a rate is missing', available => {
    expect(mexcCapital(mexc, ready, available)).toMatchObject({ status: 'unusable', amount: null, note: expect.stringContaining('匯率') });
  });
  it('leaves out and names a coin MEXC quotes nowhere, instead of having no total for as long as it is held', () => {
    const btc = { ...connection, balances: [...connection.balances, { asset: 'DUST', symbol: 'DUST/USDT', free: '1', locked: '0', quantity: '1' }] };
    expect(mexcCapital(mexc, { ...ready, connection: btc }, rates))
      .toMatchObject({ status: 'estimated', amount: '990', note: expect.stringContaining('1 種資產沒有報價、未計入') });
  });
  it('stays in USDT for a MEXC pair, needs no rate, and limits each venue to its own wallet', () => {
    expect(mexcCapital(mexc, ready, null, 'futures')).toMatchObject({ status: 'estimated', amount: '1000', cash: '400' });
    expect(mexcCapital(mexc, ready, null, 'spot')).toMatchObject({ amount: '1000', cash: '100' });
    expect(capitalAccounts([entry(), mexc, entry({ id: 'cathay', kind: 'us-broker', currency: 'USD', broker: 'cathay' })], 'MEXC').map(r => r.account.id)).toEqual(['mx']);
  });
  it('has no total without a connection or futures equity', () => {
    expect(mexcCapital(mexc, ready, null).status).toBe('loading');
    expect(mexcCapital(mexc, { ...ready, futures: undefined }, rates).status).toBe('loading');
    for (const state of [{ connection: undefined }, { futures: { status: 'no-permission' } }, { futuresFailed: true }, { spotFailed: true }, { skippedAssets: 2 }] as Partial<MexcCapitalState>[])
      expect(mexcCapital(mexc, { ...ready, ...state }, rates)).toMatchObject({ status: 'unusable', amount: null });
  });
});

describe('account selection', () => {
  const option = (key: string, status: CapitalOption['status'] = 'verified', amount = '100'): CapitalOption =>
    ({ key, name: key, status, note: '', amount: status === 'verified' || status === 'estimated' ? amount : null, cash: status === 'verified' || status === 'estimated' ? '10' : null });
  it('lists only accounts of the market, the main broker first and MEXC last', () => {
    const rows = [entry({ id: 'mx', kind: 'crypto-exchange', currency: 'USDT', broker: 'mexc' }), entry({ id: 'first', kind: 'us-broker', currency: 'USD', broker: 'firstrade' }),
      entry({ id: 'cathay', kind: 'us-broker', currency: 'USD', broker: 'cathay' }), entry({ id: 'kgi', broker: 'kgi' }), entry()];
    expect(capitalAccounts(rows, 'US').map(r => r.account.id)).toEqual(['cathay', 'first', 'mx']);
    expect(capitalAccounts(rows, 'TW').map(r => r.account.id)).toEqual(['tw', 'kgi']);
  });
  it('preselects the first usable account and reports the ones it skipped', () => {
    expect(pickCapital([option('a', 'estimated'), option('b')], null)).toMatchObject({ kind: 'account', option: { key: 'a' }, skipped: [] });
    expect(pickCapital([option('a', 'unusable'), option('b')], null)).toMatchObject({ option: { key: 'b' }, skipped: [{ key: 'a' }] });
    expect(pickCapital([option('a', 'loading'), option('b')], null)).toEqual({ kind: 'loading' });
    expect(pickCapital([option('a', 'unusable')], null)).toMatchObject({ kind: 'manual', skipped: [{ key: 'a' }] });
    expect(pickCapital([], null)).toEqual({ kind: 'manual', skipped: [] });
  });
  it('honours the saved choice, and falls back when that account is gone or unusable', () => {
    const options = [option('a'), option('b')];
    expect(pickCapital(options, 'b')).toMatchObject({ option: { key: 'b' } });
    expect(pickCapital(options, 'manual')).toEqual({ kind: 'manual', skipped: [] });
    expect(pickCapital(options, 'gone')).toMatchObject({ option: { key: 'a' } });
    expect(pickCapital([option('a'), option('b', 'unusable')], 'b')).toMatchObject({ option: { key: 'a' }, skipped: [{ key: 'b' }] });
  });
  it('offers the combined total only when every account of the market is usable, and never preselects it', () => {
    const both = withCombined([option('a', 'verified', '102000.38'), option('b', 'estimated', '1.62')]);
    expect(both.at(-1)).toMatchObject({ key: 'all', amount: '102002', cash: '20', status: 'estimated' });
    expect(pickCapital(both, null)).toMatchObject({ option: { key: 'a' } });
    expect(pickCapital(both, 'all')).toMatchObject({ option: { key: 'all' } });
    expect(withCombined([option('a'), option('b', 'unusable')])).toHaveLength(2);
    expect(withCombined([option('a')])).toHaveLength(1);
  });
  it('does not open the holdings store before an account is signed in', () => {
    const opened = vi.spyOn(stores, 'holdingsStore');
    try {
      const Manual = () => useRiskCapital('US').options.length === 0 ? '手動輸入' : '帳戶';
      expect(renderToStaticMarkup(createElement(Manual))).toBe('手動輸入');
      expect(opened).not.toHaveBeenCalled();
    } finally { opened.mockRestore(); }
  });
});
