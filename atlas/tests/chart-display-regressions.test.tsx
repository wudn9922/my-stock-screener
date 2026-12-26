import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';
import { watchSignalReturn } from '../src/ui/MonitorSignals';
import { Watchlist } from '../src/ui/Watchlist';
import { formatPrice } from '../src/ui/format';
import { figuresForSymbol } from '../src/ui/WatchlistDetailTable';
import type { PeFigures } from '../src/fundamentals/peFigures';
import { Signed } from '../src/holdings/Signed';
import { HoldingsTotals } from '../src/holdings/HoldingsTotals';
import { valueHolding, type Holding } from '../src/holdings/model';
import { barDateText } from '../src/ui/barDateText';
import { drawingLabel, drawingPrice } from '../src/ui/drawingLabel';
import { WORLD_ASSETS } from '../src/market-data/worldAssets';
import type { Drawing } from '../src/drawing/DrawingModel';

afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

it('only triggers one background refresh on visible return after a minute', () => {
  vi.useFakeTimers();
  const doc = Object.assign(new EventTarget(), { visibilityState: 'hidden' });
  vi.stubGlobal('document', doc);
  vi.stubGlobal('window', new EventTarget());
  const refresh = vi.fn();
  const stop = watchSignalReturn({ current: Date.now() }, refresh);
  vi.advanceTimersByTime(61_000);
  doc.dispatchEvent(new Event('visibilitychange'));
  expect(refresh).not.toHaveBeenCalled();
  doc.visibilityState = 'visible';
  doc.dispatchEvent(new Event('visibilitychange'));
  window.dispatchEvent(new Event('focus'));
  expect(refresh).toHaveBeenCalledTimes(1);
  stop();
  vi.advanceTimersByTime(61_000);
  doc.dispatchEvent(new Event('visibilitychange'));
  expect(refresh).toHaveBeenCalledTimes(1);
});

it.each(['0.001', '-0.001'])('rounds %s before deciding P&L colour and sign', value => {
  const html = renderToStaticMarkup(<Signed value={value} percent />);
  expect(html).toContain('class="flat">0.00%</span>');
});

it('distinguishes full costs from quoted-only market value and neutralises tiny total losses', () => {
  const holding: Holding = { accountId: 'a', id: 'h', market: 'TW', symbol: '2330.TW', quantity: '1',
    averageCost: '100', costCurrency: 'TWD', source: 'manual', updatedAt: '2026-12-11T00:00:00Z' };
  const missing = { ...holding, id: 'm', symbol: '2317.TW' };
  const result = valueHolding(holding, { price: '99.999', previous: null, source: 'test', asOf: holding.updatedAt });
  const html = renderToStaticMarkup(<HoldingsTotals rows={[{ holding, result }, { holding: missing, result: valueHolding(missing, undefined) }]}
    futures={[]} rates={[]} pending={false} hidden={0} />);
  expect(html).toContain('含未報價持股成本');
  expect(html).toContain('200.00 TWD');
  expect(html).toContain('100.00 TWD');
  expect(html).toContain('class="flat">0.00 TWD');
  expect(html).not.toContain('-0.00 TWD');
});

it('lists only the markets in use in the holdings total', () => {
  const render = (symbol: string, market: 'TW' | 'US' | 'CRYPTO', costCurrency: 'TWD' | 'USD' | 'USDT', pending = false) => {
    const holding: Holding = { accountId: 'a', id: 'h', market, symbol, quantity: '1', averageCost: '100', costCurrency,
      source: 'manual', updatedAt: '2026-12-11T00:00:00Z' };
    const result = valueHolding(holding, { price: '110', previous: null, source: 'test', asOf: holding.updatedAt });
    return renderToStaticMarkup(<HoldingsTotals rows={[{ holding, result }]} futures={[]} rates={[]} pending={pending} hidden={0} />);
  };
  const tw = render('2330.TW', 'TW', 'TWD');
  expect(tw).toContain('台股總計');
  expect(tw).not.toContain('美股總計');
  expect(tw).not.toContain('無 USDT/TWD 匯率');
  const us = render('NVDA', 'US', 'USD');
  expect(us).toContain('美股總計');
  expect(us).not.toContain('台股總計');
  expect(us).not.toContain('無 USDT/TWD 匯率');
  expect(render('BTC/USDT', 'CRYPTO', 'USDT')).toContain('USDT 分列總計');
  // An account that is still loading may turn out to hold the other market.
  expect(render('2330.TW', 'TW', 'TWD', true)).toContain('美股總計');
});

it('keeps the previous P/E across price changes only for the same symbol', () => {
  const previous = { symbol: 'AAPL', result: { peTtm: 22 } as PeFigures };
  expect(figuresForSymbol(previous, 'AAPL')?.peTtm).toBe(22);
  expect(figuresForSymbol(previous, 'NVDA')).toBeUndefined();
});

it.each([['live', '即時'], ['simulated', '模擬'], ['delayed', '延遲']] as const)('shows %s quote state and shared price format', (dataState, label) => {
  const symbol = '2330.TW';
  const html = renderToStaticMarkup(<Watchlist symbols={[symbol]} active={symbol} onSelect={vi.fn()} onChange={vi.fn()}
    quotes={{ [symbol]: { symbol, price: 2010, asOf: 100, change: 1, changePercent: 0.1, dataState } }} />);
  expect(html).toContain('2,010.00');
  expect(html).toContain('· ' + label);
});

it('uses the original drawing number and FX precision even after filtering eligible alerts', () => {
  const drawings = [{ type: 'trend' }, { type: 'ray' }] as Drawing[];
  const [eligible] = drawings.filter(d => d.type === 'ray');
  expect(drawingLabel(drawings, eligible)).toBe('水平射線 2');
  expect(drawingPrice(WORLD_ASSETS.find(a => a.id === 'eurusd')!.symbol, 1.1234)).toBe('1.1234');
});

it('labels alert and backtest dates by exchange, not the device locale', () => {
  const daily = Date.parse('2026-12-11T00:00Z') / 1000;
  for (const timeframe of ['1D', '1W', '1M'] as const)
    expect(barDateText(daily, 'NVDA', timeframe)).toBe('2026-12-11');
  expect(barDateText(daily + 14.5 * 3600, 'NVDA', '5m')).toContain('09:30 紐約');
  expect(barDateText(daily + 3600, '2330.TW', '5m')).toContain('09:00 台北');
  expect(barDateText(daily - 3600, '^AXJO', '1D')).toBe('2026-12-11');
});

it('retains default two/four digits at size boundaries and honours explicit precision', () => {
  expect([1000, 1, 0.51, -0.99].map(v => formatPrice(v))).toEqual(['1,000.00', '1.00', '0.5100', '-0.9900']);
  expect(formatPrice(1.1234, 4)).toBe('1.1234');
});
