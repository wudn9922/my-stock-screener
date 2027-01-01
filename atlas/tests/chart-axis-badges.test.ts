import { beforeAll, expect, it, vi } from 'vitest';
import { ChartEngine } from '../src/chart/ChartEngine';
import { CompactMaAxis, maLabelSlots } from '../src/chart/CompactMaAxis';
import { axisFontSize, compactAxisPrice, CrosshairTickMask } from '../src/chart/AxisAppearance';
import { postAxisUntil } from '../src/chart/PostMarketAxis';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import fixture from './fixtures/market-calendar.json';

const unix = (s: string) => Date.parse(s) / 1000;
const calendar = new MarketCalendarStore({ url: 'fixture', fetcher: async () => Response.json(fixture) });
beforeAll(async () => { await calendar.ensure(Date.parse('2026-11-27T18:01:00Z')); });
const post = (stamp: string) => ({ mode: 'post' as const, price: 102.5, asOf: unix(stamp) });

it('retains a confirmed post trade over a weekend only until the next regular open', () => {
  const trade = post('2026-11-27T18:05:00Z'); // Thanksgiving Friday: early 13:00 close in New York
  const open = unix('2026-11-30T14:30:00Z');
  expect(postAxisUntil(trade, open - 1, calendar)).toBe(open);
  expect(postAxisUntil(trade, open, calendar)).toBeNull();
  expect(postAxisUntil(post('2026-11-27T22:01:00Z'), open - 1, calendar)).toBeNull(); // after 17:00
  expect(postAxisUntil(post('2026-11-25T23:01:00Z'), open - 1, calendar)).toBeNull();
  expect(postAxisUntil(post('2026-11-26T23:01:00Z'), open - 1, calendar)).toBeNull(); // holiday
  expect(postAxisUntil({ ...trade, mode: 'pre' }, open - 1, calendar)).toBeNull();
  expect(postAxisUntil(trade, trade.asOf - 1, calendar)).toBeNull();
  expect(postAxisUntil(trade, trade.asOf, new MarketCalendarStore())).toBeNull();
});

it('uses actual last-bar MA values, reuses each line and removes hidden, wrong-period and warm-up badges', () => {
  const line = { applyOptions: vi.fn() };
  const candles = { createPriceLine: vi.fn(() => line), removePriceLine: vi.fn() };
  const entry = { symbol: 'AAPL', id: 'e', type: 'EMA', visible: true, color: '#abc' };
  const indicators = { sync: vi.fn(), valueAt: vi.fn((id: string, t: number) => id === 'e' && t === 30 ? 98.25 : null) };
  const engine = Object.assign(Object.create(ChartEngine.prototype), { symbol: 'AAPL', bars: [{ time: 30 }],
    revision: 1, maAxisLines: new Map(), candles, indicators,
    compactMaAxis: new CompactMaAxis({ y: p => p, latestY: () => 101, height: () => 250,
      fontSize: () => 12, format: p => p.toFixed(2) }) });
  engine.syncIndicators([entry, { ...entry, type: 'SMA', id: 'warm' }, { ...entry, type: 'Volume', id: 'v' }], [{ time: 20 }, { time: 30 }], '1D');
  expect(candles.createPriceLine).toHaveBeenCalledExactlyOnceWith({ price: 98.25, color: '#abc', axisLabelVisible: true, lineVisible: false, title: '' });
  expect(indicators.valueAt).not.toHaveBeenCalledWith('v', 30);
  engine.syncIndicators([{ ...entry, color: '#def' }], [{ time: 30 }], '1D');
  expect(line.applyOptions).toHaveBeenCalledWith({ price: 98.25, color: '#def', axisLabelVisible: true });
  engine.symbol = '2330.TW';
  engine.compactPhone = { matches: true };
  engine.syncIndicators([{ ...entry, symbol: '2330.TW', color: '#def' }], [{ time: 30 }], '1D');
  expect(candles.removePriceLine).toHaveBeenCalledWith(line); // custom TW badge, not a duplicate native line
  const compact = engine.compactMaAxis.priceAxisViews();
  expect(compact).toHaveLength(1);
  expect(compact[0].text()).toBe('98.25');
  expect(compact[0].backColor()).toBe('#def');
  expect(Math.abs(compact[0].fixedCoordinate() - 101)).toBeGreaterThanOrEqual(22);
  engine.symbol = 'AAPL';
  engine.compactPhone = { matches: false };
  engine.syncIndicators([{ ...entry, visible: false }], [{ time: 30 }], '1D');
  expect(candles.removePriceLine).toHaveBeenCalledWith(line);
  expect(engine.maAxisLines.size).toBe(0);
  expect(engine.compactMaAxis.priceAxisViews()).toHaveLength(0);
  engine.setPostPrice('MSFT', 110);
  expect(candles.createPriceLine).toHaveBeenCalledTimes(1);
  engine.setPostPrice('AAPL', 111.5);
  expect(candles.createPriceLine).toHaveBeenLastCalledWith(expect.objectContaining({ price: 111.5, lineVisible: false, title: '' }));
  engine.setPostPrice('AAPL', null);
  expect(engine.postAxisLine).toBeNull();
});

it('keeps full trade / MA decimals but strips padding from ticks only, even below one cent', () => {
  const full = (p: number) => p.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  expect(full(2600)).toBe('2,600.00');
  expect(compactAxisPrice(full(2600))).toBe('2,600');
  expect(compactAxisPrice(full(290))).toBe('290');
  expect(compactAxisPrice(full(10.10))).toBe('10.1');
  expect(compactAxisPrice((0.000000001023).toFixed(13))).toBe('0.000000001023');
  expect([10, 20.10].map(compactAxisPrice)).toEqual(['10', '20.1']); // LWC maps its initial formatter over marks
  expect(axisFontSize(() => true)).toBe(12);
});

it('keeps separated MAs, places colliding MAs beside the pinned latest price, and clips no in-pane label', () => {
  const centers = maLabelSlots([1, 34, 47, 49, 88, -5, 150], 101, 51, 16);
  expect(centers[0]).toBe(8);
  expect(centers[1]).toBe(34);
  expect(centers[4]).toBe(88);
  expect(centers.slice(5)).toEqual([null, null]);
  const shown = [...centers.filter((y): y is number => y !== null), 51].sort((a,b) => a-b);
  for (let i = 1; i < shown.length; ++i) expect(shown[i]! - shown[i-1]!).toBeGreaterThanOrEqual(16);
  expect(centers[2] !== null || centers[3] !== null).toBe(true);
  expect(maLabelSlots([55, 90], 100, null, 16)).toEqual([55, 90]);
});

it('reprojects axis badges on scaling and removes an out-of-range price without moving its line or a live close', () => {
  let scale = 1;
  const p = new CompactMaAxis({ y: v => v * scale, latestY: () => 50, height: () => 120,
    format: v => v.toFixed(2), fontSize: () => 12 });
  p.set([{price: 17, color: '#333333'}, {price: 48, color: '#ddccee'}]);
  const first = p.priceAxisViews();
  expect(first.map(v => v.text())).toEqual(['17.00', '48.00']);
  expect(first[0]!.textColor()).not.toBe(first[1]!.textColor());
  expect(first[0]!.fixedCoordinate?.()).toBe(17);
  expect(first[1]!.fixedCoordinate?.()).toBe(72);
  expect(p.priceAxisViews()).toBe(first);
  scale = 3;
  expect(p.priceAxisViews().map(v => v.text())).toEqual(['17.00']);
  expect(p.priceAxisViews()[0]!.fixedCoordinate?.()).toBe(72);
  p.set([]);
  expect(p.priceAxisViews()).toHaveLength(0);
});

it.each(['WNW', '2330.TW', '6221.TWO', '^R123'])(
  'formats the main series ticks for %s without resizing any pane', symbol => {
    const applyOptions = vi.fn();
    const engine = Object.assign(Object.create(ChartEngine.prototype), { symbol, candles: { applyOptions },
      crosshairTicks: new CrosshairTickMask(() => null, () => 12), renderHeader: vi.fn() });
    engine.setPricePrecision(2);
    const [{ priceFormat }] = applyOptions.mock.calls[0]!;
    // Research price charts can represent signed quantities (e.g. oil futures).
    const negatives = symbol.startsWith('^') ? ['-1', '-0.5'] : ['', ''];
    expect(priceFormat.tickmarksFormatter([-1, -0.5, 0, 0.5, 2150])).toEqual([...negatives, '0', '0.5', '2,150']);
    expect(priceFormat.formatter(0.5)).toBe('0.50');
  },
);

it('suppresses only overlapping background tick text and does not rebuild on every cursor move', () => {
  const mask = new CrosshairTickMask(p => p, () => 12);
  const points = [20, 60, 100];
  const format = (p: number) => String(p);
  expect(mask.format(points, format)).toEqual(['20', '60', '100']);
  expect(mask.move(35)).toBe(true);
  expect(mask.format(points, format)).toEqual(['', '60', '100']);
  expect(mask.move(31)).toBe(false);
  expect(mask.move(60)).toBe(true);
  expect(mask.format(points, format)).toEqual(['20', '', '100']);
  expect(mask.move(null)).toBe(true);
  expect(mask.format(points, format)).toEqual(['20', '60', '100']);
  expect(mask.move(null)).toBe(false);
});
