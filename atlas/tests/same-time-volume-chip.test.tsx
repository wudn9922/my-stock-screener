import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { SameTimeVolumeChip } from '../src/ui/SameTimeVolumeChip';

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
