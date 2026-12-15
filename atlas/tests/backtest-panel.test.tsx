import { describe, expect, it } from 'vitest';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import { renderToStaticMarkup } from 'react-dom/server';
import { BacktestPanel, verifiedBacktestDaily } from '../src/ui/BacktestPanel';

describe('backtest percentage-band controls', () => {
  it('offers one reference MA and independent percentage inputs without the retired MA-cross strategy', () => {
    const html = renderToStaticMarkup(<BacktestPanel symbol="AAPL" timeframe="1D" result={null} onResult={() => undefined} />);
    expect(html).toContain('均線百分比進出場');
    expect(html).toContain('aria-label="參考均線類型"');
    expect(html).toContain('aria-label="參考均線週期"');
    expect(html).toContain('aria-label="均線上方百分比"');
    expect(html).toContain('aria-label="均線下方百分比"');
    expect(html).not.toContain('均線交叉');
    expect(html).not.toContain('快線');
    expect(html).not.toContain('慢線');
  });
});


it('defaults only Taiwan to NT$1M, editable 14.25 bp per side and 30 bp sell tax (#5, #6)', () => {
  const render = (symbol: string) => renderToStaticMarkup(<BacktestPanel symbol={symbol} timeframe="1D" result={null} onResult={() => undefined} />);
  expect(render('2330.TW')).toMatch(/name="capital"[^>]*value="1000000"/);
  expect(render('2330.TW')).toMatch(/name="commission"[^>]*value="14.25"/);
  expect(render('2330.TW')).toMatch(/name="sellTax"[^>]*value="30"/);
  expect(render('AAPL')).toMatch(/name="capital"[^>]*value="10000"/);
  expect(render('AAPL')).toMatch(/name="commission"[^>]*value=""/);
  expect(render('AAPL')).not.toContain('name="sellTax"');
});

it('accepts the verified 13:30 Taiwan close after 30 minutes but rejects 13:25 partial data (#4)', () => {
  const unix = (time: string) => Date.parse('2026-12-15T' + time + '+08:00') / 1000;
  const market = getMarketProfile('2330.TW');
  const snapshot: BarResult = {
    bars: [{ time: unix('09:00:00'), open: 2000, high: 2020, low: 1990, close: 2005, volume: 1000 }],
    source: 'Yahoo', adjusted: false, delayed: true, session: 'regular', asOf: unix('14:00:00'),
    quote: { symbol: '2330.TW', price: 2005, change: 5, changePercent: .25, asOf: unix('13:30:00') },
  };
  expect(verifiedBacktestDaily(snapshot, market, '2026-12-15')).toBe(true);
  expect(verifiedBacktestDaily({ ...snapshot, quote: { ...snapshot.quote!, asOf: unix('13:25:00') } }, market, '2026-12-15')).toBe(false);
  expect(verifiedBacktestDaily({ ...snapshot, asOf: unix('13:25:00') }, market, '2026-12-15')).toBe(false);
  expect(verifiedBacktestDaily({ ...snapshot, quote: undefined }, market, '2026-12-15')).toBe(false);
  expect(verifiedBacktestDaily({ ...snapshot, quote: { ...snapshot.quote!, asOf: unix('13:30:00') - 86_400 } }, market, '2026-12-15')).toBe(false);
  expect(verifiedBacktestDaily({ ...snapshot, quote: { ...snapshot.quote!, price: 2000 } }, market, '2026-12-15')).toBe(false);
  expect(verifiedBacktestDaily({ ...snapshot, quote: { ...snapshot.quote!, asOf: unix('14:10:00') } }, market, '2026-12-15')).toBe(false);
  const published: BarResult = { ...snapshot, quote: undefined, archive: { status: 'archive', lastDate: '2026-12-15' } };
  expect(verifiedBacktestDaily(published, market, '2026-12-15')).toBe(true);
  expect(verifiedBacktestDaily({ ...published, closedSessions: ['2026-12-15'] }, market, '2026-12-15')).toBe(false);
  const saturday = Date.parse('2026-12-19T09:00:00+08:00') / 1000;
  expect(verifiedBacktestDaily({ ...published, archive: { status: 'archive', lastDate: '2026-12-19' },
    bars: [{ ...published.bars[0]!, time: saturday }] }, market, '2026-12-19')).toBe(false);

});
