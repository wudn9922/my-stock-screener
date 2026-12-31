import { describe, expect, it } from 'vitest';
import { getMarketProfile } from '../src/market-data/MarketProfile';
import { normalizeYahooResponse } from '../src/market-data/YahooNormalizer';
import { isVerifiedTaiwanAuction, taiwanCandleCoverage, taiwanClosingReadKey } from '../src/market-data/taiwanIntradayClock';
import { quoteStatus } from '../src/market-data/quoteStatus';
import { marketTimeOptions } from '../src/chart/MarketTimeLabels';
import type { TimeFormatterFn, Time, UTCTimestamp } from 'lightweight-charts';

const unix = (t: string) => Date.parse('2026-12-07T' + t + '+08:00') / 1000;
const symbol = '2327.TW';
const tw = getMarketProfile(symbol);
const raw = (times: string[], stock = symbol) => ({
  chart: { result: [{
    meta: { symbol: stock, currency: 'TWD', exchangeTimezoneName: 'Asia/Taipei', regularMarketTime: unix('13:10:00'), regularMarketPrice: 360.5 },
    timestamp: times.map(unix),
    indicators: {quote:[{
      open: times.map((_,i) => i === 0 ? 360 : 370), high: times.map((_,i) => i === 0 ? 361 : 370),
      low: times.map((_,i) => i === 0 ? 359.5 : 370), close:times.map((_,i) => i === 0 ? 360.5 : 370), volume:times.map((_,i) => i === 0 ? 418782 : 0),
    }]},
  }]},
});
const result = normalizeYahooResponse(raw(['13:05:00']), unix('13:30:47'), '5m', symbol);
describe('Taiwan native intraday bars and delayed coverage', () => {
  it('labels the observed Yageo interval, not the later quote time or 13:30:47 response time', () => {
    expect(result.bars).toEqual([{time:unix('13:05:00'), open:360, high:361, low:359.5, close:360.5, volume:418782}]);
    expect(taiwanCandleCoverage(result,'5m',tw,unix('13:30:47'))).toBe('最後 K 棒 12/07 13:05–13:10 台北 · 距收盤 20 分鐘');
    expect(quoteStatus(symbol, {asOf:unix('13:10:00'), dataState:'delayed'}, undefined, unix('13:30:47') * 1000)).toBe('已收盤 · 尚待收盤價（最近報價 12/07 13:10 台北）');
    const formatTime = marketTimeOptions(tw,'5m').localization?.timeFormatter as TimeFormatterFn<Time>;
    expect(formatTime(unix('13:05:00') as UTCTimestamp)).toBe('2026/12/07 13:05');
    expect(taiwanCandleCoverage(result,'5m',tw,unix('13:08:00'))).toContain('區間尚未結束');
    expect(taiwanCandleCoverage(result,'5m',tw,unix('13:30:47') + 86400)).not.toMatch(/距收盤|距現在/);
  });
  it('warns about Yahoo’s delay only on the day itself, never over a finished day', () => {
    const delayed = { ...result, realtime: { kind: 'yahoo', reason: 'legacy' } as const };
    expect(taiwanCandleCoverage(delayed,'5m',tw,unix('13:30:47'))).toBe('Yahoo 延遲約 20 分（即時來源未啟用） · 最後 K 棒 12/07 13:05–13:10 台北 · 距收盤 20 分鐘');
    expect(taiwanCandleCoverage(delayed,'5m',tw,unix('13:30:47') + 86400)).toBe('Yahoo · 最後 K 棒 12/07 13:05–13:10 台北');
  });
  it.each(['2454.TW','2330.TW','6488.TWO'])('does not publish, floor or merge a quote snapshot into %s candles', stock => {
    const packet = raw(['12:05:00','12:06:48','12:09:59','12:10:00'], stock);
    const bars = normalizeYahooResponse(packet,unix('13:30:47'),'5m',stock);
    expect(bars.bars.map(b => b.time)).toEqual(['12:05:00','12:10:00'].map(unix));
    expect(bars.bars[0]).toMatchObject({close:360.5, volume:418782});
    expect(bars.latestBarAt).toBe(unix('12:10:00'));
    expect(() => normalizeYahooResponse(raw(['12:06:48'], stock),unix('13:30:47'),'5m',stock)).toThrow(/No valid bars/);
  });
  it('retains a genuine half-hour close observation, off the 1H grid, without labeling it a 1H candle', () => {
    const receipt = normalizeYahooResponse(raw(['13:00:00','13:30:00']),unix('13:51:00'),'1H',symbol);
    expect(receipt.sessionCloseObservations).toEqual([unix('13:30:00')]);
    expect(taiwanCandleCoverage(receipt,'1H',tw,unix('13:51:00'))).toBe('收盤觀測點 12/07 13:30 台北');
    expect(taiwanClosingReadKey(receipt,'1H',symbol,unix('13:52:00'))).toBeNull();
  });
  it('keeps Yahoo zero-volume price-only observations separate from a measured 5m auction', () => {
    const receipt = normalizeYahooResponse(raw(['13:20:00','13:30:00']),unix('13:51:00'),'5m',symbol);
    expect(receipt.sessionCloseObservations).toEqual([unix('13:30:00')]);
    expect(isVerifiedTaiwanAuction(receipt.bars.at(-1)!, receipt, '5m', tw)).toBe(false);
    expect(taiwanCandleCoverage(receipt,'5m',tw,unix('13:51:00'))).toBe('收盤觀測點 12/07 13:30 台北');
  });
  it('keeps one narrow final-read window only for a delayed, incomplete chart of the current TW session', () => {
    expect(taiwanClosingReadKey(result,'5m',symbol,unix('13:45:00'))).toBeNull();
    expect(taiwanClosingReadKey(result,'5m',symbol,unix('13:51:00'))).toBe('2327.TW:5m:2026-12-07');
    expect(taiwanClosingReadKey({...result, asOf:unix('13:52:00')},'5m',symbol,unix('13:55:00'))).toBeNull();
    expect(taiwanClosingReadKey(result,'5m',symbol,unix('14:00:00'))).toBeNull();
    expect(taiwanClosingReadKey(result,'5m',symbol,unix('13:52:00')+86400)).toBeNull();
    expect(taiwanClosingReadKey(result,'5m',symbol,unix('13:52:00'),null)).toBeNull();
    expect(taiwanClosingReadKey(result,'1D',symbol,unix('13:52:00'))).toBeNull();
    expect(taiwanClosingReadKey(result,'5m','AAPL',unix('13:52:00'))).toBeNull();
  });
});
