import { describe, expect, it } from 'vitest';
import { autoStop, stopLevels, type AutoStopOptions } from '../src/risk/autoStop';
import type { Bar } from '../src/market-data/MarketDataProvider';

/** 30 quiet days (high 101, low 99, close 100): ATR 2, prior high 101, no swing low. */
const flat = (count = 30, patch: Record<number, Partial<Bar>> = {}): Bar[] => Array.from({ length: count }, (_, i) =>
  ({ time: i * 86400, open: 100, high: 101, low: 99, close: 100, volume: 1, ...patch[i] }));
const stop = (bars: Bar[], options: Partial<AutoStopOptions>) => autoStop(bars, { entry: '100', tickRule: 'unverified', ...options });

describe('automatic stop', () => {
  it('breakout: entry above the high of the 20 sessions before the latest 3', () => {
    expect(stop(flat(), { entry: '102', ma: { value: 101, label: 'EMA 20' } })).toMatchObject({ ok: true, rule: 'breakout', level: 101, price: '99.485' });
    // The breakout day itself (one of the latest 3) does not raise the level it broke.
    expect(stop(flat(30, { 29: { high: 104, close: 103 } }), { entry: '103' })).toMatchObject({ rule: 'breakout', level: 101 });
    expect(stop(flat(30, { 26: { high: 104 } }), { entry: '103' })).toMatchObject({ rule: 'boxBottom', price: '99' });
    expect(stop(flat(), { entry: '101' })).not.toMatchObject({ rule: 'breakout' });
  });
  it('MA: at or above the MA and inside the distance threshold', () => {
    expect(stop(flat(), { ma: { value: 99, label: 'EMA 20' } })).toMatchObject({ ok: true, rule: 'ma', price: '97.515', reason: expect.stringContaining('EMA 20') });
    expect(stop(flat(), { ma: { value: 100, label: 'EMA 20' } })).toMatchObject({ rule: 'ma' });
    expect(stop(flat(), { ma: { value: 100.5, label: 'EMA 20' } })).not.toMatchObject({ rule: 'ma' });
    expect(stop(flat(), { ma: { value: 95, label: 'EMA 20' } })).not.toMatchObject({ rule: 'ma' });
    expect(stop(flat(), { ma: { value: 95, label: 'EMA 20' }, distancePct: '7' })).toMatchObject({ rule: 'ma' });
  });
  it('swing low: the latest one that is below the entry and has not been broken', () => {
    expect(stop(flat(30, { 10: { low: 94 }, 20: { low: 96 } }), {})).toMatchObject({ ok: true, rule: 'swingLow', price: '96', level: 96 });
    // Broken by a later lower low that is not yet a confirmed swing: use the 20-day low instead.
    expect(stop(flat(30, { 20: { low: 96 }, 29: { low: 95 } }), {})).toMatchObject({ rule: 'boxBottom', price: '95' });
    expect(stopLevels(flat(90, { 5: { low: 94 } }), 100).swingLow).toBeNull();
  });
  it('box bottom: the 20-day low when there is no swing low', () => {
    expect(stop(flat(30, { 28: { low: 97 } }), {})).toMatchObject({ rule: 'boxBottom', price: '97' });
  });
  it('2 ATR when every level is too near or too far', () => {
    expect(stop(flat(), { entry: '99.5' })).toMatchObject({ ok: true, rule: 'atr', price: '95.5', distancePct: expect.stringMatching(/^4\.02/) });
    // 12% away and more than 2 ATR.
    expect(stop(flat(60, { 40: { low: 88 } }), {})).toMatchObject({ rule: 'atr' });
  });
  it('a volatile stock may keep a level farther than 10%, up to 2 ATR', () => {
    const wild = Array.from({ length: 30 }, (_, i): Bar => ({ time: i, open: 100, high: 104, low: i === 20 ? 88 : 96, close: 100, volume: 1 }));
    expect(stop(wild, {})).toMatchObject({ rule: 'swingLow', price: '88' });
  });
  it('drawn levels replace the computed level of the same rule', () => {
    expect(stop(flat(), { entry: '100', drawn: { breakout: 98 } })).toMatchObject({ rule: 'breakout', level: 98, reason: expect.stringContaining('圖上') });
    expect(stop(flat(30, { 20: { low: 96 } }), { drawn: { swingLow: 95 } })).toMatchObject({ rule: 'swingLow', price: '95', reason: '圖上水平線' });
    expect(stop(flat(30, { 28: { low: 97 } }), { drawn: { boxBottom: 94 } })).toMatchObject({ rule: 'boxBottom', price: '94' });
  });
  it('short: every rule mirrored above the entry', () => {
    const short = (bars: Bar[], options: Partial<AutoStopOptions> = {}) => stop(bars, { side: 'short', ...options });
    expect(short(flat(), { entry: '98' })).toMatchObject({ rule: 'breakout', level: 99, price: '100.485', reason: expect.stringContaining('跌破') });
    expect(short(flat(), { ma: { value: 101, label: 'EMA 20' } })).toMatchObject({ rule: 'ma', price: '102.515' });
    expect(short(flat(), { ma: { value: 99.5, label: 'EMA 20' } })).not.toMatchObject({ rule: 'ma' });
    expect(short(flat(30, { 20: { high: 104 } }))).toMatchObject({ rule: 'swingLow', price: '104', reason: '最近的波段高點' });
    expect(short(flat(30, { 28: { high: 103 } }))).toMatchObject({ rule: 'boxBottom', price: '103', reason: '近 20 日最高價' });
    expect(short(flat(), { entry: '100.5' })).toMatchObject({ rule: 'atr', price: '104.5', reason: expect.stringContaining('加 2 倍 ATR') });
  });
  it('rounds down to a Taiwan tick', () => {
    expect(stop(flat(), { ma: { value: 99, label: 'EMA 20' }, tickRule: 'tw-stock' })).toMatchObject({ price: '97.5' });
  });
  it('asks for a manual stop when history or the entry is unusable', () => {
    expect(stop(flat(5), {})).toMatchObject({ ok: false });
    expect(stop(flat(), { entry: '' })).toMatchObject({ ok: false });
    expect(stop([], { ma: { value: 99, label: 'EMA 20' } })).toMatchObject({ ok: true, rule: 'ma' });
  });
  it('ignores Taiwan no-trade placeholders', () => {
    const halted: Bar = { time: 99, open: 100, high: 100, low: 100, close: 100, volume: 0, noTrade: true };
    expect(stopLevels([...flat(), halted, halted, halted], 100)).toEqual(stopLevels(flat(), 100));
  });
});
