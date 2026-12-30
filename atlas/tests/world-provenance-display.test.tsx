import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { Provenance } from '../src/ui/research/Common';

const asset = {
  methodVersion: 'research-v1' as const, source: 'ECB', sourceUrl: 'https://www.ecb.europa.eu/',
  status: 'ok' as const, asOf: '2001-10-29', publishedAt: null, fetchedAt: '2001-10-30T10:00:00-04:00',
  missingReason: '沿用 2001-10-29 的參考價',
};

describe('world provenance presentation', () => {
  it('keeps raw dates, other pages and verification independent from visible formatting', () => {
    const original = renderToStaticMarkup(<Provenance data={asset} />);
    expect(original).toContain('2001-10-29');
    const formatted = renderToStaticMarkup(<Provenance data={asset} formatDates={text =>
      text.replace(/(\d{4})-(\d{2})-(\d{2})/g, '$1/$2/$3')} />);
    expect(formatted).toContain('2001/10/30T10:00:00-04:00');
    expect(formatted).toContain('沿用 2001/10/29 的參考價');
    expect(formatted).not.toContain('2001-10-29');
    expect(original).toContain('資料較舊／沿用快照');
    expect(formatted).toContain('資料較舊／沿用快照');
    expect(asset.asOf).toBe('2001-10-29');
  });
});
