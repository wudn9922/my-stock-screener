import { readFileSync } from 'node:fs';
import { describe, expect, it, vi } from 'vitest';
import { fetchSentiment, loadSentiment, parseSentiment, sentimentUrl } from '../src/report/sentiment';

const publishedSource = JSON.parse(readFileSync(new URL('../src/report/fixtures/sentiment.sample.json', import.meta.url), 'utf8'));

function version(bullish = 62.5) {
  const layer = { bullish_pct: bullish, bearish_pct: 16.7, neutral_pct: 83.3 - bullish,
    sample_size: 24, wow_change_pp: null };
  return {
    schema_version: 1, kind: 'report', sample_date: null, generated_at: '2026-12-20T22:04:00+08:00',
    period: { start: '2026-12-14', end: '2026-12-20' },
    markets: {
      tw: { retail: null, youtube: null, analysts: layer }, us: { retail: null, youtube: null, analysts: null },
    },
    highlights: [], notes: [],
  };
}

const source = {
  market: 'tw', stance: 'bullish', summary: '<text> plain text', source_name: '公開來源',
  date: '2026-12-19', url: 'https://example.com/source',
};

describe('weekly sentiment storage contract', () => {
  it('loads the exact built-in trial without fabricating unavailable observations', () => {
    const parsed = parseSentiment(publishedSource);
    expect(parsed.status).toBe('ok');
    if (parsed.status !== 'ok') throw new Error(parsed.message);
    expect(parsed.report.kind).toBe('sample');
    expect(parsed.report.sample_date).toBe('2026-12-14');
    expect(parsed.report.generated_at).toBeNull();
    expect(parsed.report.period).toBeNull();
    expect(parsed.report.highlights).toEqual([]);
    expect(parsed.report.markets.us.retail).toBeNull();
    expect(parsed.report.excluded.tw.retail).toBeNull();
    expect(parsed.report.markets.tw.retail).toMatchObject({
      sample_size: 6765, bearish_pct: 42.5, wow_change_pp: null, basis_note: expect.stringContaining('含離題'),
    });
    expect(parsed.report.markets.tw.analysts).toMatchObject({ sample_size: 24, bullish_pct: 62.5 });
    expect(parsed.report.markets.us.analysts).toMatchObject({ sample_size: 19, bearish_pct: 68.4 });
    expect(parsed.report.markets.tw.youtube).toMatchObject({ sample_size: 20, neutral_pct: 40 });
    expect(parsed.report.markets.us.youtube).toMatchObject({ sample_size: 13, neutral_pct: 62 });
  });

  it('distinguishes explicit zero from unknown in percentages, exclusions and weekly differences', () => {
    const raw = version();
    const layer = raw.markets.tw.analysts;
    const totals = { retail: null, youtube: null, analysts: 0 };
    expect(parseSentiment({
      ...raw, markets: { ...raw.markets, tw: {
        ...raw.markets.tw, analysts: {
          ...layer, bullish_pct: 0, bearish_pct: 100, neutral_pct: 0, wow_change_pp: { bullish: 0, bearish: 0, neutral: 0 },
        },
      } }, excluded: { tw: totals, us: totals },
    })).toMatchObject({
      status: 'ok', report: { summary: null, excluded: { tw: { retail: null, analysts: 0 } }, markets: {
        us: { retail: null }, tw: { analysts: { bullish_pct: 0, wow_change_pp: { bullish: 0 } } },
      } },
    });
  });

  it('rejects broken dates, mixed schema versions and misleading counts instead of guessing', () => {
    const raw = version();
    const updateLayer = (patch: object) => ({
      ...raw, markets: { ...raw.markets, tw: { ...raw.markets.tw, analysts: { ...raw.markets.tw.analysts, ...patch } } },
    });
    for (const changed of [
      { ...raw, schema_version: 2 }, { ...raw, generated_at: null }, { ...raw, generated_at: '2026-12-20T14:04:00Z' },
      { ...raw, period: { start: '2026-12-22', end: '2026-12-21' } },
      { ...raw, period: { start: '2026-12-14', end: '2026-12-21' } },
      { ...raw, period: { start: '2026-02-30', end: '2026-12-15' } },
      updateLayer({ sample_size: 0 }), updateLayer({ sample_size: 1.3 }),
      updateLayer({ bullish_pct: -1 }), updateLayer({ bullish_pct: 70 }),
    ]) expect(parseSentiment(changed).status).toBe('invalid');
    expect(parseSentiment({ ...raw, period: null }).status).toBe('ok');
  });

  it('only accepts safe direct HTTPS citation URLs and leaves plain text intact', () => {
    expect(parseSentiment({ ...version(), highlights: [source] })).toMatchObject({
      status: 'ok', report: { highlights: [source] },
    });
    for (const url of [
      'javascript:alert(1)', 'data:text/plain,test', '//example.com', 'http://example.com',
      'https://user:password@example.com', 'https://example.com\\@hidden.com', 'https://exa\nmple.com',
    ]) expect(parseSentiment({ ...version(), highlights: [{ ...source, url }] }).status).toBe('invalid');
  });
});

describe('latest weekly file loading', () => {
  it('preserves the site base path and sees a same-URL file replacement on the next read', async () => {
    const url = sentimentUrl('/my-stock-screener/atlas', 'https://example.com');
    expect(url).toBe('https://example.com/my-stock-screener/sentiment/sentiment-latest.json');
    expect(sentimentUrl('/', 'https://example.com')).toBe('https://example.com/sentiment/sentiment-latest.json');
    const second = { ...version(40), generated_at: '2026-12-27T22:03:00+08:00' };
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(version()))
      .mockResolvedValueOnce(Response.json(second));
    const signal = new AbortController().signal;
    expect(await fetchSentiment(url, fetcher, signal)).toMatchObject({
      status: 'ok', report: { markets: { tw: { analysts: { bullish_pct: 62.5 } } } },
    });
    expect(await fetchSentiment(url, fetcher, signal)).toMatchObject({
      status: 'ok', report: { generated_at: second.generated_at, markets: { tw: { analysts: { bullish_pct: 40 } } } },
    });
    expect(fetcher.mock.calls).toEqual([[url, { cache: 'no-store', signal }], [url, { cache: 'no-store', signal }]]);
  });

  it('only falls back to the trial for HTTP 404 and sees a later successful publication', async () => {
    const published = version();
    const url = '/my-stock-screener/sentiment/sentiment-latest.json';
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response('', { status: 404 }))
      .mockResolvedValueOnce(Response.json(published))
      .mockResolvedValueOnce(new Response('invalid JSON'))
      .mockRejectedValueOnce(new TypeError('offline'));
    expect(await loadSentiment(url, fetcher)).toMatchObject({
      status: 'ok', report: { kind: 'sample', sample_date: '2026-12-14' },
    });
    expect(await loadSentiment(url, fetcher)).toMatchObject({
      status: 'ok', report: { kind: 'report', generated_at: published.generated_at },
    });
    expect(await loadSentiment(url, fetcher)).toMatchObject({ status: 'invalid' });
    expect(await loadSentiment(url, fetcher)).toMatchObject({ status: 'error' });
    expect(fetcher.mock.calls.every(([path]) => path === url)).toBe(true);
  });

  it('distinguishes absence, HTML fallback, server failure and network failure', async () => {
    const fetcher = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response('', { status: 404 }))
      .mockResolvedValueOnce(new Response('<html>site fallback</html>'))
      .mockResolvedValueOnce(new Response('busy', { status: 503 }))
      .mockRejectedValueOnce(new TypeError('offline'));
    const url = '/sentiment/sentiment-latest.json';
    for (const status of ['missing', 'invalid', 'error', 'error'])
      expect(await fetchSentiment(url, fetcher)).toMatchObject({ status, url });
  });
});

it('rejects internal copy before publication but preserves valid numbers and independent sentences in old reports', () => {
  const value = { ...publishedSource, notes: ['本週樣本不同。wow_change_pp全填null。'], summary: '觀察以科技業為主。缺口如實揭露、未灌水。' };
  expect(parseSentiment(value, '', true).status).toBe('invalid');
  const result = parseSentiment(value);
  expect(result.status).toBe('ok');
  if (result.status === 'ok') {
    expect(result.report.notes).toEqual(['本週樣本不同。']);
    expect(result.report.summary).toBe('觀察以科技業為主。');
    expect(result.report.markets.tw.retail?.bearish_pct).toBe(value.markets.tw.retail.bearish_pct);
  }
});
