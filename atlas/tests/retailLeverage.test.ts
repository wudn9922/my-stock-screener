import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { loadRetailLeverage, parseRetailLeverage } from '../src/report/retailLeverage';
import { RetailLeverageText } from '../src/ui/RetailLeverageLine';

const payload = {
  version: 1, asOf: '2026-12-22',
  params: { funds: ['00631L'], sumDays: 20, percentileWindow: 504, hotPercentile: 95, horizonDays: 40, drawdown: 0.07 },
  latest: { date: '2026-12-22', netBuy: -230_000_000, ratio: -0.001, pct: 43.34, hot: false, hotDays: 0 },
  stats: { since: '2015-12-08', episodes: 13, hits: 7, baseHitRate: 0.2056, list: [
    { date: '2026-06-08', drawdown: -0.0947, complete: true, hit: true },
    { date: '2026-11-04', drawdown: -0.1886, complete: false, hit: true }] },
};
const text = (raw: unknown) => renderToStaticMarkup(createElement(RetailLeverageText, { result: parseRetailLeverage(raw) })).replace(/<[^>]+>/g, '');

describe('散戶正二買超', () => {
  it('顯示狀態、金額與歷史次數，並說明不是訊號', () => {
    const shown = text(payload);
    expect(shown).toContain('散戶正二買超：正常');
    expect(shown).toContain('P43');
    expect(shown).toContain('淨賣出台股正二 ETF 約 2 億元');
    expect(shown).toContain('過去 13 次過熱');
    expect(shown).toContain('7 次');
    expect(shown).toContain('另有 1 次尚在觀察中，其中 1 次已跌逾 7%');
    expect(shown).toContain('不是買進或賣出訊號');
  });
  it('分位不進位，門檻下方不會顯示成 P95', () => {
    expect(text({ ...payload, latest: { ...payload.latest, pct: 94.9 } })).toContain('P94');
    expect(text({ ...payload, latest: { ...payload.latest, pct: 95, hot: true, hotDays: 1 } })).toContain('過熱');
  });
  it('拒絕狀態與門檻不符、日期不一致的資料', () => {
    expect(parseRetailLeverage({ ...payload, latest: { ...payload.latest, hot: true, hotDays: 1 } }).error).toBeTruthy();
    expect(parseRetailLeverage({ ...payload, asOf: '2026-12-21' }).error).toBeTruthy();
    expect(text({})).toBe('散戶正二買超：資料格式錯誤');
  });
  it('讀取失敗時回報原因，不丟出例外', async () => {
    expect(await loadRetailLeverage(undefined, async () => new Response('', { status: 404 }))).toEqual({ error: '資料暫時無法取得' });
    expect(await loadRetailLeverage(undefined, async () => { throw new Error('offline'); })).toEqual({ error: '資料暫時無法取得' });
  });
});
