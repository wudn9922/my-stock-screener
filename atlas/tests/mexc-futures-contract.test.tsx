import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { validateMexcFutures } from '../../supabase/functions/user-settings/mexcFuturesContract';
import { MexcFuturesPanel, futuresReturn } from '../src/holdings/MexcFuturesPanel';
import { completePositions, contractSize } from '../src/holdings/mexcPositions';
import { parseMexcCatalog } from '../src/holdings/mexcCatalog';

const sample = () => ({
  status: 'ok' as const,
  skippedPositions: 0,
  account: { equity: '100', available: '80', positionMargin: '20', unrealized: '-2' },
  positions: [
    {
      symbol: 'BTC_USDT',
      side: 'long' as const,
      contracts: '1',
      size: '0.0001',
      entryPrice: '60000',
      markPrice: '59000',
      leverage: '10',
      margin: '20',
      unrealized: '-0.1',
      liquidationPrice: null,
      marginMode: 'isolated' as const,
    },
  ],
});
describe('separate futures response and display', () => {
  it('accepts signed unrealized values only and discards private extra fields', () => {
    const value = sample();
    expect(validateMexcFutures({ ...value, secret: 'never-render' })).toEqual(value);
    for (const field of ['equity', 'available', 'positionMargin'])
      expect(() => validateMexcFutures({ ...value, account: { ...value.account, [field]: '-1' } })).toThrow();
    for (const field of [
      'entryPrice',
      'markPrice',
      'size',
      'contracts',
      'leverage',
      'margin',
      'liquidationPrice',
    ])
      expect(() =>
        validateMexcFutures({ ...value, positions: [{ ...value.positions[0], [field]: '-1' }] }),
      ).toThrow();
    expect(() => validateMexcFutures({ ...value, account: { ...value.account, equity: 100 } })).toThrow();
    expect(() => validateMexcFutures({ ...value, skippedPositions: -1 })).toThrow();
    expect(() =>
      validateMexcFutures({ ...value, positions: Array.from({ length: 201 }, () => value.positions[0]) }),
    ).toThrow();
  });
  it('shows signed PnL, margin return and unavailable liquidation without inventing a zero price', () => {
    expect(futuresReturn('-0.5', '30')).toBe('-1.67%');
    expect(futuresReturn('1.25', '20')).toBe('+6.25%');
    expect(futuresReturn('0', '0')).toBe('—');
    const html = renderToStaticMarkup(<MexcFuturesPanel futures={sample()} />);
    expect(html).toContain('合約權益計入美股總計');
    expect(html).toContain('-0.10');
    expect(html).toContain('-0.50%');
    expect(html).toContain('強平價');
    expect(html).toContain('—');
    expect(html).not.toMatch(/Infinity|NaN/);
  });
  it.each([
    [{ status: 'no-permission' as const }, '這把 API Key 沒有合約讀取權限'],
    [{ status: 'unavailable' as const }, '合約資料暫時無法讀取。'],
    [{ ...sample(), positions: [] }, '目前沒有合約持倉'],
    [{ ...sample(), positions: [], skippedPositions: 2 }, '目前沒有可顯示的合約持倉'],
  ])('renders the appropriate state without a position card', (futures, expected) => {
    const html = renderToStaticMarkup(<MexcFuturesPanel futures={futures} />);
    expect(html).toContain(expected);
    expect(html).not.toContain('<article');
  });
  it('describes malformed rows as skipped data while retaining a valid position card', () => {
    const html = renderToStaticMarkup(<MexcFuturesPanel futures={{ ...sample(), skippedPositions: 1 }} />);
    expect(html).toContain('有 1 筆合約資料格式不支援，未顯示。');
    expect(html).toContain('BTC_USDT');
    expect(html).not.toContain('目前沒有合約持倉');
  });
});

it('shows loading and last successful data time beside a failure while rounding displayed PnL to two places', () => {
  const data = sample();
  data.positions[0]!.unrealized = '-0.123456789012345679';
  const html = renderToStaticMarkup(
    <MexcFuturesPanel futures={data} loading failed updatedAt="2026-11-08T00:00:00Z" />,
  );
  expect(html).toContain('合約部位讀取中…');
  expect(html).toContain('合約資料暫時無法讀取，保留上次成功資料。');
  expect(html).toContain('合約資料時間');
  expect(html).toContain('-0.12');
  expect(html).toContain('title="-0.123456789012345679"');
  expect(html).toContain('BTC_USDT');
});

describe('positions the exchange answered only in part', () => {
  const partial = (...changes: Partial<Record<'symbol' | 'size' | 'markPrice' | 'unrealized' | 'contracts' | 'side', string | null>>[]) =>
    validateMexcFutures({ ...sample(), positions: changes.map((change) => ({ ...sample().positions[0], ...change })) });
  it('still lists the position with its contracts, and dashes for what is unknown', () => {
    const html = renderToStaticMarkup(<MexcFuturesPanel futures={partial({ size: null, markPrice: null, unrealized: null, contracts: '7' })} />);
    expect(html).toContain('BTC_USDT');
    expect(html).toContain('數量（張）');
    expect(html).toContain('<dd>7</dd>');
    expect(html).not.toMatch(/null|NaN|0\.00 <small>USDT/);
  });
  it('fills size and PnL from published contract sizes', () => {
    const result = completePositions(
      partial({ size: null, unrealized: null, contracts: '5' }, { size: null, unrealized: null, contracts: '5', side: 'short' }),
      new Map([['BTC_USDT', '0.0001']]));
    expect(result).toMatchObject({ positions: [{ size: '0.0005', unrealized: '-0.5' }, { size: '0.0005', unrealized: '0.5' }] });
  });
  it('takes the last unknown PnL from the account total, and never splits it between two', () => {
    expect(completePositions(partial({ size: null, unrealized: null }))).toMatchObject({ positions: [{ size: null, unrealized: '-2' }] });
    expect(completePositions(partial({ unrealized: '-0.5' }, { size: null, unrealized: null }))).toMatchObject({ positions: [{ unrealized: '-0.5' }, { unrealized: '-1.5' }] });
    expect(completePositions(partial({ size: null, unrealized: null }, { size: null, unrealized: null })))
      .toMatchObject({ positions: [{ unrealized: null }, { unrealized: null }] });
    expect(completePositions({ ...partial({ size: null, unrealized: null }), skippedPositions: 1 } as never)).toMatchObject({ positions: [{ unrealized: null }] });
  });
  it('reads only well-formed contract sizes from the catalogue', () => {
    const catalog = parseMexcCatalog({ version: 1, asOf: '2026-12-25', rows: [{ market: 'futures', pair: 'TSTOCK_USDT', symbol: 'T' }],
      contractSizes: { TSTOCK_USDT: '0.1', BTC_USDT: 0.0001, ETH_USDT: '-1', SOL_USDT: '0' } }, Date.parse('2026-12-25T12:00:00Z'));
    expect([...catalog!.contractSizes]).toEqual([['TSTOCK_USDT', '0.1']]);
  });
});

it('shows the entry amount and the margin apart in the compact row, and never guesses an unknown size', () => {
  const text = (futures: ReturnType<typeof sample>) => renderToStaticMarkup(<MexcFuturesPanel futures={futures} />).replace(/<[^>]+>/g, '');
  const data = sample();
  data.positions[0]!.size = '0.002';
  expect(text(data)).toContain('進場金額 120.00，其中保證金 20.00 USDT');
  expect(text({ ...data, positions: [{ ...data.positions[0]!, size: null as never }] })).toContain('進場金額 —，其中保證金 20.00 USDT');
});
it('finds the coins in one contract from the position, else from the catalogue', () => {
  const position = { symbol: 'BTC_USDT', size: '0.0005', contracts: '5' };
  expect(contractSize(position)).toBe('0.0001');
  expect(contractSize({ ...position, size: null }, new Map([['BTC_USDT', '0.0001']]))).toBe('0.0001');
  expect(contractSize({ ...position, size: null })).toBeNull();
});
