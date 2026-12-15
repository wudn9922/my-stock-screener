import { afterEach, expect, it, vi } from 'vitest';
import { loadScreenerSpark, screenerSparkStroke } from '../src/pages/ScreenerSparkline';

const getDaily = vi.hoisted(() => vi.fn());
vi.mock('../src/market-data/KlineArchive', () => ({ klineArchive: () => ({ getDaily }) }));

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  getDaily.mockReset();
});

it('uses the last 60 archived sessions for both the line and the direction across New Year', async () => {
  const to = Date.UTC(2027, 0, 15) / 1000;
  vi.spyOn(Date, 'now').mockReturnValue(to * 1000);
  const signal = new AbortController().signal;
  const bars = [500, ...Array.from({ length: 60 }, (_, i) => 100 + i)].map(close => ({ close }));
  getDaily.mockResolvedValueOnce({ bars });
  const spark = await loadScreenerSpark('NVDA', signal);
  expect(getDaily).toHaveBeenCalledExactlyOnceWith('NVDA', { from: to - 180 * 86400, to }, signal);
  expect(spark).toMatchObject({ symbol: 'NVDA', stroke: 'var(--up)', sessions: 60 });
  expect(spark!.line.match(/[ML]/g)).toHaveLength(60);
  expect(spark!.line).toMatch(/^M2 34.*L76 2$/);
});

it.each([[12, 10, 'var(--down)'], [10, 10, 'var(--text-2)']] as const)(
  'uses semantic colors for %i to %i even on a short listing history', async (start, end, stroke) => {
    getDaily.mockResolvedValueOnce({ bars: [{ close: start }, { close: end }] });
    expect(await loadScreenerSpark('2330.TW', new AbortController().signal)).toMatchObject({ stroke, sessions: 2 });
  },
);

it('does not consult a proxy or invent a trend on missing, partial or one-day archives', async () => {
  const fetch = vi.fn();
  vi.stubGlobal('fetch', fetch);
  getDaily.mockResolvedValueOnce(null)
    .mockResolvedValueOnce({ archive: { incomplete: true }, bars: [{ close: 1 }, { close: 2 }] })
    .mockResolvedValueOnce({ bars: [{ close: 1 }] });
  for (const symbol of ['NEW', 'PARTIAL', 'DAY']) {
    expect(await loadScreenerSpark(symbol, new AbortController().signal)).toBeNull();
  }
  expect(fetch).not.toHaveBeenCalled();
});

it('matches the row change, including known zero; only an absent change uses the archived trend', () => {
  expect(screenerSparkStroke(-2.38, 'var(--up)')).toBe('var(--down)');
  expect(screenerSparkStroke(2.38, 'var(--down)')).toBe('var(--up)');
  expect(screenerSparkStroke(0, 'var(--up)')).toBe('var(--text-2)');
  for (const missing of [null, undefined, NaN]) {
    expect(screenerSparkStroke(missing, 'var(--down)')).toBe('var(--down)');
  }
});
