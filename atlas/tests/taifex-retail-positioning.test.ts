import { describe, expect, it, vi } from 'vitest';
import {
  fetchTaifexRetailPositioning,
  parseTaifexRetailPositioning,
  taifexRetailPercentileBand,
  taifexRetailPositioningUrl,
  taifexRetailTrend,
  type TaifexRetailReport,
} from '../src/report/taifexRetailPositioning';

const micro = { totalOi: 94606, institutionalLong: 9784, institutionalShort: 57571, retailLong: 84822, retailShort: 37035, ratioPct: 50.511595, weekChangePp: 5.75, percentile1y: 88.2 };
const mini = { totalOi: 34289, institutionalLong: 11232, institutionalShort: 7825, retailLong: 23057, retailShort: 26464, ratioPct: -9.936131, weekChangePp: null, percentile1y: null };
const datum = (date: string) => ({ date, TMF: { ...micro }, MTX: { ...mini } });
const payload = (): TaifexRetailReport => ({
  schemaVersion: 1, inception: '2024-07-29', asOf: '2026-12-11',
  history: [datum('2024-07-29'), datum('2026-12-11')],
});

describe('期貨散戶資料前端合約', () => {
  it('uses the generated report path, independent from the weekly sentiment report', () => {
    expect(taifexRetailPositioningUrl('/my-stock-screener/atlas/', undefined, 'https://example.test')).toBe('https://example.test/my-stock-screener/report/taifex-retail-positioning.json');
    expect(taifexRetailPositioningUrl('/atlas/', 'https://assets.example.test/week/latest.json', 'https://example.test')).toBe('https://assets.example.test/week/taifex-retail-positioning.json');
  });

  it('parses exact official anchor counts, both contracts, dates and optional comparisons', () => {
    const valid = payload();
    expect(parseTaifexRetailPositioning(valid)).toEqual({ status: 'ok', report: valid });
    expect(parseTaifexRetailPositioning({ ...valid, history: [...valid.history].reverse() }).status).toBe('invalid');
    expect(parseTaifexRetailPositioning({ ...valid, history: [valid.history[1], valid.history[1]] }).status).toBe('invalid');
    expect(parseTaifexRetailPositioning({ ...valid, asOf: '2026-12-12' }).status).toBe('invalid');
    expect(parseTaifexRetailPositioning({ ...valid, history: [{ ...valid.history[1], MTX: null }] }).status).toBe('invalid');
    expect(parseTaifexRetailPositioning({ ...valid, history: [{ ...valid.history[1], TMF: { ...micro, retailLong: 0 } }] }).status).toBe('invalid');
    expect(parseTaifexRetailPositioning({ ...valid, history: [{ ...valid.history[1], TMF: { ...micro, ratioPct: 21 } }] }).status).toBe('invalid');
  });

  it('never turns missing, HTML-shell or server errors into fabricated positions', async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response('', { status: 404 }))
      .mockResolvedValueOnce(new Response('<!doctype html><title>Atlas</title>'))
      .mockResolvedValueOnce(new Response('', { status: 503 }))
      .mockRejectedValueOnce(new TypeError('network down'));
    const url = taifexRetailPositioningUrl();
    const signal = new AbortController().signal;
    for (const status of ['missing', 'invalid', 'error', 'error']) {
      expect(await fetchTaifexRetailPositioning(url, fetcher, signal)).toMatchObject({ status, message: expect.any(String) });
    }
    expect(fetcher).toHaveBeenCalledWith(url, { cache: 'no-cache', signal });
  });
});

describe('期貨散戶指標展示', () => {
  it('uses descriptive inclusive percentile bands and leaves insufficient data unknown', () => {
    expect([null, 20, 20.01, 79.99, 80].map(taifexRetailPercentileBand)).toEqual([null, '偏低', '正常', '正常', '偏高']);
  });

  it('uses calendar distance, joins across weekends, and never bridges a missing weekday', () => {
    const history = ['2026-12-04', '2026-12-07', '2026-12-09', '2026-12-11'].map(datum);
    const { segments, ticks } = taifexRetailTrend(history, 'TMF', 70, 120);
    expect(segments.map(segment => segment.map(({ x }) => x))).toEqual([[0, 30], [50], [70]]);
    expect(ticks).toEqual([60, 30, 0, -30, -60]);
    expect(segments[0][0].y).toBeLessThan(60);
    const miniTrend = taifexRetailTrend([history[0]], 'MTX', 70, 120);
    expect(miniTrend.segments[0][0].x).toBe(35);
    expect(miniTrend.segments[0][0].y).toBeGreaterThan(60);
  });
});
