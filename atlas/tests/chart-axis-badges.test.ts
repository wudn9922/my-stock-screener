import { beforeAll, expect, it, vi } from 'vitest';
import { ChartEngine } from '../src/chart/ChartEngine';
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
    revision: 1, maAxisLines: new Map(), candles, indicators });
  engine.syncIndicators([entry, { ...entry, type: 'SMA', id: 'warm' }, { ...entry, type: 'Volume', id: 'v' }], [{ time: 20 }, { time: 30 }], '1D');
  expect(candles.createPriceLine).toHaveBeenCalledExactlyOnceWith({ price: 98.25, color: '#abc', axisLabelVisible: true, lineVisible: false, title: '' });
  expect(indicators.valueAt).not.toHaveBeenCalledWith('v', 30);
  engine.syncIndicators([{ ...entry, color: '#def' }], [{ time: 30 }], '1D');
  expect(line.applyOptions).toHaveBeenCalledWith({ price: 98.25, color: '#def', axisLabelVisible: true });
  engine.symbol = '2330.TW';
  engine.compactPhone = { matches: true };
  engine.syncIndicators([{ ...entry, symbol: '2330.TW', color: '#def' }], [{ time: 30 }], '1D');
  expect(line.applyOptions).toHaveBeenLastCalledWith({ price: 98.25, color: '#def', axisLabelVisible: false });
  engine.symbol = 'AAPL';
  engine.compactPhone = { matches: false };
  engine.syncIndicators([{ ...entry, visible: false }], [{ time: 30 }], '1D');
  expect(candles.removePriceLine).toHaveBeenCalledWith(line);
  expect(engine.maAxisLines.size).toBe(0);
  engine.setPostPrice('MSFT', 110);
  expect(candles.createPriceLine).toHaveBeenCalledTimes(1);
  engine.setPostPrice('AAPL', 111.5);
  expect(candles.createPriceLine).toHaveBeenLastCalledWith(expect.objectContaining({ price: 111.5, lineVisible: false, title: '' }));
  engine.setPostPrice('AAPL', null);
  expect(engine.postAxisLine).toBeNull();
});
