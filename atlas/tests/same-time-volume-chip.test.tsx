import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { SameTimeVolumeChip } from '../src/ui/SameTimeVolumeChip';
import { withIntradayIndexVolume } from '../src/market-data/IntradayVolume';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import type { SameTimeVolume } from '../src/market-data/SameTimeVolume';

const render = (symbol: string, missing = true) => renderToStaticMarkup(
  <SameTimeVolumeChip symbol={symbol} ratio={null} indexVolumeMissing={missing}
    indexVolume={{ status: 'unavailable', reason: '今日尚無盤中 5 分 K' }} />,
);

describe('index volume source attribution', () => {
  it.each(['^GDAXI', '^STOXX50E', '^GSPC', '^RUT'])('does not attribute %s missing volume to Taiwan MIS', symbol => {
    const html = render(symbol);
    expect(html).toContain('今日尚無盤中 5 分 K');
    expect(html).toContain('今日量：盤中來源未提供');
    expect(html).not.toContain('MIS');
    expect(html).not.toContain('0 股');
  });

  it.each(['^TWII', '^TWOII'])('retains the verified Taiwan MIS limitation for %s', symbol => {
    expect(render(symbol)).toContain('台灣交易所 MIS');
  });

  it('does not show unavailable volume if the daily candle already has source volume', () => {
    expect(render('^GDAXI', false)).toBe('');
  });
});

it('uses the reconstructed TWII candle unit in the comparison, not an unverified parallel estimate', () => {
  const symbol = '^TWII';
  const date = '2026-10-08';
  const estimate = { status: 'ok' as const, date, volume: 1_800_000, ratio: 1, checkedSessions: 2 };
  const ratio: SameTimeVolume = { status: 'ok', ratio: 1.2, currentVolume: estimate.volume, previousVolume: 1_500_000,
    date, previousDate: '2026-10-07', cutoff: '10:30', source: 'fixture', stale: false };
  const bar = { time: Date.parse(date + 'T01:00:00Z') / 1000, open: 33_000, high: 33_100, low: 33_000, close: 33_050, volume: 0 };
  const daily: BarResult = { bars: [bar], source: 'fixture', dataState: 'live', session: 'regular', delayed: false, adjusted: false };
  const rebuilt = withIntradayIndexVolume(daily, estimate, symbol).bars[0]!;
  const caption = (latestIndexBar = rebuilt, comparison: SameTimeVolume = ratio) => renderToStaticMarkup(
    <SameTimeVolumeChip symbol={symbol} ratio={comparison} indexVolumeMissing={false}
      indexVolume={estimate} latestIndexBar={latestIndexBar} />,
  );

  expect(caption()).toMatch(/累計 1,800 張，.*同時段 1,500 張/);
  // Structurally identical numbers without the actual reconstruction provenance are still source units.
  expect(caption({ ...rebuilt })).toMatch(/累計 1,800,000 單位，.*同時段 1,500,000 單位/);
  expect(caption(rebuilt, { ...ratio, date: '2026-10-07' })).toContain('單位');

  // A previous day's tagged candle can have the same volume as today's estimate.
  // Check its actual market date before borrowing the legend's lot unit.
  const priorDate = '2026-10-07';
  const prior = withIntradayIndexVolume({ ...daily, bars: [{
    ...bar, time: Date.parse(priorDate + 'T01:00:00Z') / 1000,
  }] }, { ...estimate, date: priorDate }, symbol).bars[0]!;
  expect(prior.volume).toBe(estimate.volume);
  expect(caption(prior)).toMatch(/累計 1,800,000 單位，.*同時段 1,500,000 單位/);
});
