import { expect, it } from 'vitest';
import { chartRefreshFeedback } from '../src/app/chartRefreshFeedback';
import type { Bar, BarResult } from '../src/market-data/MarketDataProvider';

const at = (iso: string) => Date.parse(iso) / 1000;
const bar = { time: at('2026-12-08T03:55:00Z'), open: 99, high: 104, low: 98, close: 100, volume: 101 };
const response = (...bars: Bar[]): BarResult => ({
  bars, asOf: at('2026-12-08T04:20:38Z'), source: 'Yahoo · 11/26 量柱異常', session: 'regular', adjusted: false, delayed: true,
});
const report = (next: BarResult, prior: Bar | undefined) => chartRefreshFeedback('2327.TW', '5m', prior, next);

it('reports an unchanged trading interval, not retrieval time or historical source warnings', () => {
  const result = report(response(bar), bar);
  expect(result.display).toBe(true);
  expect(result.text).toContain('沒有較新的 K 線');
  expect(result.text).toContain('11:55–12:00 台北');
  expect(result.text).not.toMatch(/12:20|11\/26|量柱異常/);
});
it('distinguishes first load, a later interval, and a revision within the same interval', () => {
  expect(report(response(bar), undefined).text).toContain('已載入');
  expect(report(response({ ...bar, time: bar.time + 300 }), bar).text).toMatch(/較新的 K 線.*12:00–12:05 台北/);
  expect(report(response({ ...bar, volume: 150 }), bar).text).toContain('最後一根價量已更新');
});
it('does not replace a chart with an empty or older series', () => {
  expect(report(response(), bar)).toEqual({ display: false, text: '2327.TW 5m：來源沒有回傳 K 線，保留原圖。' });
  expect(report(response(), undefined).text).not.toContain('保留');
  expect(report(response({ ...bar, time: bar.time - 300 }), bar)).toMatchObject({ display: false, text: expect.stringContaining('11:55 台北') });
});
it('uses exchange time for intraday and the stored canonical date for daily buckets', () => {
  const us = { ...bar, time: at('2026-12-07T14:35:00Z') };
  expect(chartRefreshFeedback('NVDA', '5m', us, response(us)).text).toContain('09:35 紐約');
  const day = { ...bar, time: at('2026-12-07T00:00:00Z') };
  expect(chartRefreshFeedback('NVDA', '1D', day, response(day)).text).toContain('2026-12-07');
});
