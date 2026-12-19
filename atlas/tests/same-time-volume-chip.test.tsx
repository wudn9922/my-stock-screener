import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { SameTimeVolumeChip } from '../src/ui/SameTimeVolumeChip';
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

it.each([['unknown', 1_800_000, 1_500_000, '1,800,000', '1,500,000'], ['nominal lots', 2_160, 1_800, '2,160', '1,800']] as const)(
  'retains same-time ratio and source units on TWII when the fixture scale is %s',
  (_, currentVolume, previousVolume, currentText, previousText) => {
    const date = '2026-10-08';
    const ratio: SameTimeVolume = { status: 'ok', ratio: 1.2, currentVolume, previousVolume,
      date, previousDate: '2026-10-07', cutoff: '10:30', source: 'fixture', stale: false };
    const caption = (comparison: SameTimeVolume) => renderToStaticMarkup(
      <SameTimeVolumeChip symbol="^TWII" ratio={comparison} indexVolumeMissing={false}
        indexVolume={{ status: 'ok', date, volume: currentVolume, ratio: 1, checkedSessions: 2 }} />,
    );
    const intraday = caption(ratio);
    expect(intraday).toContain('1.20×');
    expect(intraday).toContain(`累計 ${currentText} 單位`);
    expect(intraday).toContain(`同時段 ${previousText} 單位`);
    expect(intraday).toContain('未轉成股或張');
    const settled = caption({ ...ratio, comparison: 'full-session' });
    expect(settled).toContain(`全日成交量 ${currentText} 單位`);
    expect(settled).toContain(`全日成交量 ${previousText} 單位`);
    for (const html of [intraday, settled]) expect(html).not.toMatch(/[\d,]+ [股張]/);
  },
);
