import { expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { fullSessionVolume } from '../src/market-data/SameTimeVolume';
import type { BarResult, Quote } from '../src/market-data/MarketDataProvider';
import { StockHeaderSymbol, StockHeaderStar, StockHeaderShare } from '../src/ui/StockHeaderIdentity';
import { indexPreviewPriceFormat, indexPreviewVolumeFormat } from '../src/ui/MiniChart';
import { ForeignPaneLegend } from '../src/ui/ForeignPaneLegend';
import { showForeignFlow } from '../src/ui/ForeignFlowRegion';
import { sparseHoldingScale } from '../src/ui/ForeignOwnershipTrend';
import { bandAxisFormat } from '../src/ui/ForeignPaneLegend';
import { averageText, cagrText } from '../src/ui/financials/financialsView';
import { SameTimeVolumePanel } from '../src/ui/research/SameTimeVolumePanel';
import type { MarketDataProvider } from '../src/market-data/MarketDataProvider';
import { SameTimeVolumeChip } from '../src/ui/SameTimeVolumeChip';
import { quoteStatus } from '../src/market-data/quoteStatus';
import { VolumeRatios } from '../src/ui/research/VolumeRatios';
import { eventGroups } from '../src/chart/CorporateEventRail';

const t = (iso: string) => Date.parse(iso) / 1000;

it('B25–26: distinguishes regular trading, a pending close and two verified all-day volumes', () => {
  const symbol = '2330.TW', date = '2026-12-15', previous = '2026-12-14', close = t(date + 'T05:30:00Z');
  const calendar = { recentSessions: () => [previous, date], session: () => ({ open: t(date + 'T01:00:00Z'), close, earlyClose: false }) };
  const quote = { symbol, price: 100, asOf: close, dataState: 'delayed', change: 0, changePercent: 0 } satisfies Quote;
  expect(quoteStatus(symbol, { ...quote, asOf: close - 15 * 60 }, undefined, (close + 1) * 1000)).toContain('尚待收盤價');
  expect(quoteStatus(symbol, quote, undefined, close * 1000 + 1000)).not.toContain('延遲');
  const daily = {
    bars: [previous, date].map((day, i) => ({
      time: t(day + 'T01:00:00Z'), open: 90, high: 101, low: 89, close: 100, volume: [5_000, 12_000][i]!,
    })),
    asOf: close + 60, quote, source: 'Yahoo 日 K',
  } satisfies Partial<BarResult> & Pick<BarResult, 'bars' | 'quote' | 'source'>;
  const ratio = fullSessionVolume(daily, symbol, close + 120, calendar);
  expect(ratio).toMatchObject({ status: 'ok', ratio: 2.4, date, previousDate: previous, comparison: 'full-session' });
  expect(fullSessionVolume(daily, symbol, close - 1, calendar).status).toBe('unavailable');
  expect(fullSessionVolume({ ...daily, quote: { ...quote, asOf: close - 1 } }, symbol, close + 120, calendar).status).toBe('unavailable');
  expect(fullSessionVolume({ ...daily, missingVolumeAt: [daily.bars[1]!.time] }, symbol, close + 120, calendar).status).toBe('unavailable');
  const result = renderToStaticMarkup(<SameTimeVolumeChip symbol={symbol} ratio={ratio} indexVolume={null} indexVolumeMissing={false} />);
  expect(result).toContain('量比（全日）');
  expect(result).toContain('包含收盤集合競價');
  expect(result).toContain('12,000 股');
  const provider = {} as MarketDataProvider;
  const remaining = renderToStaticMarkup(<SameTimeVolumePanel symbol={symbol} provider={provider} fullDay={ratio} />);
  expect(remaining).toContain('全日量比');
  expect(remaining).toContain('2.40 倍');
  expect(result).toContain('2.40');
  expect(remaining).toContain('含收盤集合競價');
  expect(remaining).not.toContain('累計至');
  const intraday = renderToStaticMarkup(<SameTimeVolumePanel symbol={symbol} provider={provider} />);
  expect(intraday).toContain('前一交易日同時間量比');
});

it('B27: absolute holdings never borrow the signed flow formatter or a negative tick', () => {
  expect(bandAxisFormat([], true).formatter(-500)).toBe('');
  expect(bandAxisFormat([], true).formatter(17_489_871.123)).toBe('17,489,871');
  expect(sparseHoldingScale(() => ({ priceRange: { minValue: 0, maxValue: .3 } }))?.priceRange?.minValue).toBe(0);
});

it('B28: has one dated legend line and labels different daily observations separately', () => {
  const announcements: string[] = [];
  const legend = new ForeignPaneLegend(text => announcements.push(text));
  legend.setFlow({ color: 'red', text: '外資 +2,186 張', date: '2026-12-14' });
  legend.setHolding({ color: 'blue', text: '持股 17,489,871 張（67.44%）', date: '2026-12-14' });
  expect(announcements.at(-1)).toBe('2026/12/14 外資 +2,186 張 · 持股 17,489,871 張（67.44%）');
  legend.setHolding({ color: 'blue', text: '持股 17,489,871 張', date: '2026-12-11' });
  expect(announcements.at(-1)).toBe('2026/12/14 外資 +2,186 張 · 持股 17,489,871 張（2026/12/11）');
  legend.setFlow({color: 'red', text: '外資 +2,186 張', date: '2026-12-10', isDataDate: true});
  expect(announcements.at(-1)).toBe('資料日 2026/12/10 外資 +2,186 張 · 持股 17,489,871 張（2026/12/11）');
});

it('B39: gates the portal on the actual chart view before a quote can even resolve', () => {
  expect(showForeignFlow('chart', true, true, true)).toBe(true);
  for (const view of ['volume', 'research', 'financials'] as const)
    expect(showForeignFlow(view, true, true, true)).toBe(false);
  expect(showForeignFlow('chart', false, true, true)).toBe(false);
  expect(showForeignFlow('chart', true, true, false)).toBe(false);
});

it('B31: gives the last event a wide on-screen hit target without clipping or discarding it', () => {
  const entry = { time: 2, type: 'dividend', value: 7 } as const;
  const markers = eventGroups([{ x: 270, event: { ...entry, time: 1 } }, { x: 389, event: entry }], 390);
  const right = markers.at(-1)!;
  expect(right.entries).toEqual([entry]);
  expect(right.mode).not.toBe('dot');
  expect(right.x + right.width / 2).toBe(390);
  expect(right.x - right.width / 2).toBeGreaterThan(markers[0]!.x + markers[0]!.width / 2);
});

it('B35: shared stock identity exposes stable search, membership and share names', () => {
  const html = renderToStaticMarkup(<><StockHeaderSymbol ticker="2330" suffix=".TW" compact name="台積電" market="上市" />
    <StockHeaderStar symbol="2330.TW" inList open={false} ready onOpen={() => undefined} />
    <StockHeaderShare onShare={() => undefined} /></>);
  expect(html).toContain('切換股票（目前 2330.TW）');
  expect(html).toContain('台積電');
  expect(html).toContain('已在清單中，管理 2330.TW 的清單');
  expect(html).toContain('分享個股連結');
});

it('B37: reports years as integers and distinguishes years from quarters', () => {
  expect(cagrText({ value: 20, years: 9, from: '2017-12-31', to: '2026-12-31' }).text).toBe('CAGR +20.0%（9 年）');
  expect(averageText({ value: 5, count: 10 }, 'pct', 'TWD', 'annual').text).toBe('10 年平均 5.0%');
  expect(averageText({ value: 5, count: 10 }, 'pct').text).toBe('10 季平均 5.0%');
});

it('B41: keeps the four directional ratios in one grid', () => {
  const html = renderToStaticMarkup(<VolumeRatios features={[]}>說明</VolumeRatios>);
  expect(html).toContain('volume-ratios-grid');
  for (const name of ['上漲縮量比例', '下跌放量比例', '上漲放量比例', '下跌縮量比例']) expect(html).toContain(name);
});

it('B43: groups index price and volume ticks without unnecessary fractional shares', () => {
  expect(indexPreviewPriceFormat(36102.06).formatter(36102.06)).toBe('36,102');
  expect(indexPreviewPriceFormat(321.38).formatter(321.38)).toBe('321.38');
  expect(indexPreviewVolumeFormat.formatter(1200.00)).toBe('1,200');
});
