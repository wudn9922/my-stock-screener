import { normalizeLive } from '../src/market-data/LiveQuotes';
import { earlierSydneyDailyBars } from '../src/market-data/foreignIndex';
import { worldWesternClose } from '../src/pages/worldWesternClose';
import { describe, expect, it, vi } from 'vitest';
import { relativeStrength } from '../src/pages/relativeStrength';
import {
  actualReturnRange,
  closeAtOrBefore,
  mapWithConcurrency,
  minusMonths,
  overlayRange,
  performanceRow,
  periodReturn,
  rebase,
  sortRows,
  windowStart,
  worldIndexClose,
  worldIndexDayReturn,
  worldRoundedDailyMove,
  formatWorldDayMove,
  worldClosedIndexQuote,
  withWorldConfirmedClose,
  worldSessionDay,
  yearStart,
  type CloseBar,
} from '../src/pages/worldPerformance';

// These fixed sessions are unrelated to the generated archive quarantine ledger.
vi.mock('../.inputs/compiled-kline-quarantine.json', () => ({ quarantined: [] }));

const day = (iso: string) => Date.parse(`${iso}T13:30:00Z`) / 1000;
const bars = (rows: [string, number][]): CloseBar[] => rows.map(([date, close]) => ({ time: day(date), close }));
const iso = (time: number) => new Date(time * 1000).toISOString().slice(0, 10);

describe('calendar windows', () => {
  it('subtracts months with end-of-month clamping and keeps the time of day', () => {
    expect(iso(minusMonths(day('2026-03-31'), 1))).toBe('2026-02-28');
    expect(iso(minusMonths(day('2024-03-31'), 1))).toBe('2024-02-29');
    expect(iso(minusMonths(day('2026-01-15'), 3))).toBe('2025-10-15');
    expect(minusMonths(day('2026-10-08'), 12) % 86400).toBe(day('2026-10-08') % 86400);
  });

  it('anchors 1M/3M/6M/1Y/YTD at the latest bar', () => {
    const latest = day('2026-10-08');
    expect(iso(windowStart('1M', latest))).toBe('2026-09-08');
    expect(iso(windowStart('3M', latest))).toBe('2026-07-08');
    expect(iso(windowStart('6M', latest))).toBe('2026-04-08');
    expect(iso(windowStart('1Y', latest))).toBe('2025-10-08');
    expect(windowStart('YTD', latest)).toBe(yearStart(latest));
    expect(iso(yearStart(latest))).toBe('2026-01-01');
  });
});

describe('rebasing', () => {
  const series = bars([
    ['2026-09-03', 100],
    ['2026-09-04', 102],
    // 2026-09-07: holiday
    ['2026-09-08', 110],
    ['2026-09-09', 99],
  ]);

  it('uses the last close at or before the window start (holiday → previous session)', () => {
    const rebased = rebase(series, day('2026-09-07'));
    expect(rebased.map((p) => iso(p.time))).toEqual(['2026-09-04', '2026-09-08', '2026-09-09']);
    expect(rebased[0]!.value).toBe(0);
    expect(rebased[1]!.value).toBeCloseTo((110 / 102 - 1) * 100, 10);
    expect(rebased[2]!.value).toBeCloseTo((99 / 102 - 1) * 100, 10);
  });

  it('starts at the first bar when history begins inside the window', () => {
    const rebased = rebase(series, day('2026-01-01'));
    expect(rebased).toHaveLength(4);
    expect(rebased[0]).toEqual({ time: day('2026-09-03'), value: 0 });
  });

  it('ignores invalid closes and returns [] without usable data', () => {
    expect(rebase([], day('2026-01-01'))).toEqual([]);
    expect(rebase([{ time: day('2026-01-02'), close: 0 }, { time: day('2026-01-03'), close: Number.NaN }], 0)).toEqual([]);
    expect(rebase([{ time: day('2026-01-02'), close: -5 }, { time: day('2026-01-05'), close: 10 }], day('2026-01-01'))).toEqual([
      { time: day('2026-01-05'), value: 0 },
    ]);
  });

  it('finds the close at or before a time', () => {
    expect(closeAtOrBefore(series, day('2026-09-07'))?.close).toBe(102);
    expect(closeAtOrBefore(series, day('2026-09-01'))).toBeNull();
    expect(closeAtOrBefore(series, day('2026-12-31'))?.close).toBe(99);
  });
});

describe('period returns', () => {
  it('computes 1D, 1W and 1M from the reference session', () => {
    const series = bars([
      ['2026-09-07', 90],
      ['2026-09-08', 100],
      ['2026-09-30', 104],
      ['2026-10-01', 120],
      ['2026-10-07', 125],
      ['2026-10-08', 132],
    ]);
    expect(periodReturn(series, '1D')).toBeCloseTo((132 / 125 - 1) * 100, 10);
    expect(periodReturn(series, '1W')).toBeCloseTo((132 / 120 - 1) * 100, 10);
    expect(periodReturn(series, '1M')).toBeCloseTo((132 / 100 - 1) * 100, 10);
  });

  it('measures YTD from the last session of the previous year, across a Dec 31 holiday', () => {
    const series = bars([
      ['2025-12-29', 95],
      ['2025-12-30', 100],
      // 2025-12-31 and 2026-01-01 closed
      ['2026-01-02', 103],
      ['2026-06-30', 120],
    ]);
    expect(periodReturn(series, 'YTD')).toBeCloseTo(20, 10);
  });

  it('returns null when history does not reach the reference or the gap is implausible', () => {
    expect(periodReturn(bars([['2026-01-05', 10], ['2026-03-01', 12]]), 'YTD')).toBeNull();
    // Last prior-year bar is months old (data gap): no YTD rather than a wrong one.
    expect(periodReturn(bars([['2025-06-30', 10], ['2026-02-02', 12]]), 'YTD')).toBeNull();
    expect(periodReturn(bars([['2026-10-08', 10]]), '1D')).toBeNull();
    expect(periodReturn(bars([['2026-08-01', 10], ['2026-10-08', 11]]), '1W')).toBeNull();
    expect(periodReturn([], '1M')).toBeNull();
  });

  it('builds a table row', () => {
    const row = performanceRow(bars([['2025-12-31', 100], ['2026-10-07', 110], ['2026-10-08', 121]]));
    expect(row.last).toBe(121);
    expect(row.r1d).toBeCloseTo(10, 10);
    expect(row.ytd).toBeCloseTo(21, 10);
    expect(row.r1w).toBeNull();
    expect(row.asOf).toBe(day('2026-10-08'));
  });
});

describe('table sorting and fetching', () => {
  const rows = [
    { name: '日經225', ytd: 5 as number | null },
    { name: '台灣加權', ytd: null },
    { name: 'S&P 500', ytd: 12 },
  ];

  it('sorts numerically with missing values last in both directions', () => {
    expect(sortRows(rows, 'ytd', 'desc').map((r) => r.name)).toEqual(['S&P 500', '日經225', '台灣加權']);
    expect(sortRows(rows, 'ytd', 'asc').map((r) => r.name)).toEqual(['日經225', 'S&P 500', '台灣加權']);
    expect(sortRows(rows, 'name', 'asc')).toHaveLength(3);
  });

  it('limits concurrency, keeps input order and isolates failures', async () => {
    let active = 0,
      peak = 0;
    const results = await mapWithConcurrency([1, 2, 3, 4, 5, 6, 7], 3, async (n) => {
      active++;
      peak = Math.max(peak, active);
      await new Promise((resolve) => setTimeout(resolve, 5 * (8 - n)));
      active--;
      if (n === 4) throw new Error('暫無資料');
      return n * 10;
    });
    expect(peak).toBe(3);
    expect(results.map((r) => (r.status === 'fulfilled' ? r.value : 'x'))).toEqual([10, 20, 30, 'x', 50, 60, 70]);
    expect(await mapWithConcurrency([], 4, async () => 1)).toEqual([]);
  });
});

describe('世界指數最新欄的行情日期', () => {
  const report = { close: 40963.46, asOf: '2026-12-04' };
  const history = performanceRow(bars([['2026-12-03', 40000]]));
  it('uses the actual daily bar session when the last price is from history', () => {
    expect(worldIndexClose({ ...report, asOf: '2026-12-03' }, history)).toEqual({ last: 40000, stamp: '日 K 2026-12-03' });
  });
  it('dates the report quote by its own session, not the archive date, report publish date or retrieval time', () => {
    for (const perf of [null, history]) {
      expect(worldIndexClose(report, perf, '2026-12-03')).toEqual({last: 40963.46, stamp: '日報 2026-12-04'});
    }
    expect(worldIndexClose({close: 42, asOf: null}, null)).toEqual({last: 42, stamp: '日報 日期不詳'});
    expect(worldIndexClose({close: null, asOf: '2026-12-04'}, null)).toEqual({last: null, stamp: null});
  });
});

describe('world one-day snapshot source follows the value, separately from the longer returns', () => {
  const report = { symbol: '^AXJO', close: 8500, changePct: 0.13, asOf: '2026-12-10' };
  const history = performanceRow([
    { time: Date.parse('2026-12-09T23:00:00Z') / 1000, close: 8200 },
    { time: Date.parse('2026-12-10T23:00:00Z') / 1000, close: 8000 },
  ]);
  const calendar = { recentSessions: () => ['2026-12-10', '2026-12-11'] };
  const close = { last: 8000, stamp: '日 K 2026-12-11' };
  const dayReturn = { r1d: history.r1d, dayStamp: '日 K 2026-12-11' };
  it('uses both values from a newer archive session, including Sydney across UTC midnight', () => {
    expect(worldIndexClose(report, history, '2026-12-11')).toEqual(close);
    expect(worldIndexDayReturn(report, history, '2026-12-11', calendar)).toEqual(dayReturn);
    expect(dayReturn.r1d).toBeCloseTo(-2.439, 3);
  });
  it.each(['2026-12-11', '2026-12-12', '2026-02-30', null])(
    'keeps the report when its date is equal, newer or not comparable: %s', (asOf) => {
      const input = { ...report, asOf };
      const stamp = '日報 ' + (asOf ?? '日期不詳');
      expect(worldIndexClose(input, history, '2026-12-11')).toEqual({ last: 8500, stamp });
      expect(worldIndexDayReturn(input, history, '2026-12-11')).toEqual({ r1d: 0.13, dayStamp: stamp });
    },
  );
  it('does not attribute a report value or a mismatched bar to a newer archive date', () => {
    for (const perf of [null, { ...history, asOf: null }, { ...history, asOf: NaN },
      { ...history, asOf: day('2026-12-08') }, { ...history, last: null, r1d: null }, { ...history, last: NaN, r1d: NaN }]) {
      expect(worldIndexClose(report, perf, '2026-12-11')).toEqual({ last: 8500, stamp: '日報 2026-12-10' });
      expect(worldIndexDayReturn(report, perf, '2026-12-11')).toEqual({ r1d: 0.13, dayStamp: '日報 2026-12-10' });
    }
  });
  it('falls back per field and distinguishes a missing return from zero', () => {
    const single = { ...history, r1d: null };
    expect(worldIndexClose(report, single, '2026-12-11')).toEqual(close);
    expect(worldIndexDayReturn(report, single, '2026-12-11')).toEqual({ r1d: 0.13, dayStamp: '日報 2026-12-10' });
    expect(worldIndexDayReturn(report, { ...history, r1d: 0 }, '2026-12-11', calendar)).toEqual({ ...dayReturn, r1d: 0 });
  });
  it('uses the Sydney session for native daily rows and labels a report-only fallback separately', () => {
    expect(worldIndexClose(report, history)).toEqual({ last: 8000, stamp: '日 K 2026-12-11' });
    expect(worldIndexDayReturn(report, history, undefined, calendar))
      .toEqual({ r1d: history.r1d, dayStamp: '日 K 2026-12-11' });
    expect(worldIndexDayReturn(report, { ...history, r1d: null })).toEqual({ r1d: 0.13, dayStamp: '日報 2026-12-10' });
    expect(worldIndexDayReturn({ ...report, asOf: null }, null)).toEqual({ r1d: 0.13, dayStamp: '日報 日期不詳' });
    expect(worldIndexDayReturn({ ...report, changePct: null }, null)).toEqual({ r1d: null, dayStamp: null });
  });
});

it('discloses the exchange dates of the actual rebased points, not the intended calendar anchor', () => {
  const rebased = rebase(bars([['2026-09-14', 45862.52], ['2026-12-15', 36102.06]]), day('2026-09-15'));
  expect(actualReturnRange('^TWII', rebased)).toEqual({ start: '2026-09-14', through: '2026-12-15' });
  const sydney = [{ time: Date.parse('2026-10-04T23:00:00Z') / 1000, value: 0 }];
  expect(actualReturnRange('^AXJO', sydney)).toEqual({ start: '2026-10-05', through: '2026-10-05' });
  expect(actualReturnRange('^TWII', [])).toBeNull();
});

it('keeps a newer OTC report price and return together, then prefers daily data on the same date', () => {
  const report = { symbol: '^TWOII', asOf: '2026-12-15', close: 280.77, changePct: -2.16 };
  const history = bars([['2026-12-11', 290.7], ['2026-12-14', 286.98]]);
  expect(worldIndexClose(report, performanceRow(history))).toEqual({ last: 280.77, stamp: '日報 2026-12-15' });
  expect(worldIndexDayReturn(report, performanceRow(history))).toEqual({ r1d: -2.16, dayStamp: '日報 2026-12-15' });
  const sameDay = performanceRow([...history, {time: day('2026-12-15'), close: 281}]);
  expect(worldIndexClose(report, sameDay)).toEqual({ last: 281, stamp: '日 K 2026-12-15' });
  expect(worldIndexDayReturn(report, sameDay)).toMatchObject({ dayStamp: '日 K 2026-12-15' });
});

it('extends period math and the chart to a verified same-session close without altering raw bars', () => {
  const symbol = '^TWII';
  const asOf = Date.parse('2026-12-15T13:33:00+08:00') / 1000;
  const live = { symbol, bars: [], retrievedAt: asOf + 60,
    quote: { symbol, asOf, price: 36102.06, changePercent: -2.5, change: -926.11, dataState: 'live' as const } };
  const history = bars([['2025-12-31', 30000], ['2026-11-13', 40000], ['2026-11-16', 39000], ['2026-12-14', 37028.17]]);
  const verified = worldClosedIndexQuote(symbol, '2026-12-14', live, asOf + 120);
  const closes = withWorldConfirmedClose(symbol, history, verified);
  const row = performanceRow(closes);
  expect(row.r1m).toBeCloseTo((36102.06 / 40000 - 1) * 100, 10);
  expect(row.ytd).toBeCloseTo((36102.06 / 30000 - 1) * 100, 10);
  expect(worldSessionDay(symbol, row.asOf)).toBe('2026-12-15');
  expect(rebase(closes, windowStart('1M', row.asOf!)).at(-1)?.value).toBe(row.r1m);
  const sharedBars = closes.slice(1).map(bar => ({ ...bar, open: bar.close, high: bar.close, low: bar.close, volume: 1 }));
  const sameWindow = relativeStrength(sharedBars, sharedBars, '2330.TW', symbol, 3);
  expect(sameWindow?.start).toBe('2026-11-13');
  expect(sameWindow?.end).toBe('2026-12-15');
  expect(sameWindow?.benchmarkReturn).toBe(row.r1m);
  expect(history.at(-1)?.close).toBe(37028.17);
  expect(withWorldConfirmedClose(symbol, closes, verified)).toBe(closes);
  expect(withWorldConfirmedClose(symbol, history, worldClosedIndexQuote(symbol, null,
    { ...live, quote: { ...live.quote, asOf: asOf - 3600 } }, asOf + 120))).toBe(history);
  expect(worldClosedIndexQuote('^TWOII', null, live, asOf + 120)).toBeNull();
  expect(worldClosedIndexQuote(symbol, null, live, asOf - 1)).toBeNull();
  const newer = [...closes, { time: day('2026-12-16'), close: 37000 }];
  expect(withWorldConfirmedClose(symbol, newer, verified)).toBe(newer);
});


it.each([
  ['^STOXX50E', 6075.4300, 6075.1499, 6075.15],
  ['^BSESN', 84605.1875, 84602.5469, 84602.55],
])('refines the archived %s near-zero return without accepting copied or different-day data', (symbol, prior, last, published) => {
  const closing = Date.parse('2026-12-14') / 1000;
  const input = { symbol, close: published, asOf: '2026-12-14', changePct: 0 };
  const performance = performanceRow([{ time: closing - 3 * 86400, close: prior }, { time: closing, close: last }]);
  const refined = worldRoundedDailyMove(input, performance, '2026-12-14', false);
  expect(refined?.dayStamp).toBe('日 K 2026-12-14');
  expect(refined?.r1d).toBeCloseTo((last / prior - 1) * 100, 8);
  expect(formatWorldDayMove(refined!.r1d!)).toBe('小跌 <0.01%');
  expect(worldRoundedDailyMove(input, performance, '2026-12-14', true)).toBeNull();
  expect(worldRoundedDailyMove(input, performance, '2026-12-15', false)).toBeNull();
  expect(worldRoundedDailyMove({ ...input, close: published + 1 }, performance, '2026-12-14', false)).toBeNull();
  expect(worldRoundedDailyMove(input, { ...performance, r1d: -0.5 }, '2026-12-14', false)).toBeNull();
});
it('does not confuse a confirmed flat close, a negative signed zero, and a missing price', () => {
  expect(formatWorldDayMove(0)).toBe('0.00%');
  expect(formatWorldDayMove(-0)).toBe('小跌（幅度未核）');
  expect(formatWorldDayMove(0.004)).toBe('小漲 <0.01%');
  expect(formatWorldDayMove(-0.005)).toBe('-0.01%');
  expect(formatWorldDayMove(null)).toBe('—');
});

it('does not confuse a missing Monday with a tiny move on Tuesday or suppress a verified flat close', () => {
  const input = { symbol: '^STOXX50E', asOf: '2026-12-15', close: 6075.15, changePct: 0 };
  const gap = performanceRow(bars([['2026-12-11', 6075.43], ['2026-12-15', 6075.15]]));
  expect(worldRoundedDailyMove(input, gap, '2026-12-15', false)).toBeNull();
  expect(worldIndexDayReturn(input, gap, '2026-12-15')).toEqual({ r1d: null, dayStamp: null });
  expect(worldIndexDayReturn(input, gap)).toEqual({ r1d: null, dayStamp: null });
  expect(worldIndexClose(input, gap, '2026-12-15').last).toBe(6075.15);

  const confirmedFlat = performanceRow(bars([['2026-12-14', 6075.15], ['2026-12-15', 6075.15]]));
  expect(worldIndexDayReturn(input, confirmedFlat, '2026-12-15').r1d).toBe(0);
  const confirmedSmall = performanceRow(bars([['2026-12-14', 6075.43], ['2026-12-15', 6075.15]]));
  expect(formatWorldDayMove(worldRoundedDailyMove(input, confirmedSmall, '2026-12-15', false)!.r1d)).toBe('小跌 <0.01%');

  const spoofedFri = performanceRow(bars([['2026-12-11', 6075.36], ['2026-12-14', 6075.15]]));
  expect(worldRoundedDailyMove({ ...input, asOf: '2026-12-14' }, spoofedFri, '2026-12-14', false)).toBeNull();
});

it('keeps a confirmed close but not a near-zero live index return when its prior session is missing', () => {
  const symbol = '^STOXX50E';
  const retrievedAt = day('2026-12-16');
  const barsFor = (previousDay: string, previous: number) => bars([[previousDay, previous], ['2026-12-15', 6075.15]])
    .map((bar, index) => ({ ...bar, open: 6070, high: 6080, low: 6060, volume: 100 + index }));
  const close = (previousDay: string, previous: number) => worldClosedIndexQuote(symbol, null,
    { symbol, bars: barsFor(previousDay, previous), retrievedAt }, retrievedAt);
  expect(close('2026-12-11', 6075.43)).toMatchObject({ day: '2026-12-15', last: 6075.15, r1d: null });
  expect(close('2026-12-14', 6075.15)).toMatchObject({ day: '2026-12-15', last: 6075.15, r1d: 0 });
  expect(close('2026-12-14', 6075.43)?.r1d).toBeCloseTo(-0.0046087);
});


describe('Sydney XASX source-confirmed close', () => {
  const seconds = (iso: string) => Date.parse(iso) / 1000;
  it('shows a newer archive close but not a multi-session change as the daily return', () => {
    const quoted = { symbol: '^AXJO', asOf: '2026-12-16', close: 100, changePct: 1 };
    const history = performanceRow([{ time: seconds('2026-12-16T00:00:00Z'), close: 100 },
      { time: seconds('2026-12-18T00:00:00Z'), close: 104 }]);
    expect(worldIndexClose(quoted, history, '2026-12-18')).toEqual({ last: 104, stamp: '日 K 2026-12-18' });
    expect(worldIndexDayReturn(quoted, history, '2026-12-18', { recentSessions: () => ['2026-12-17', '2026-12-18'] }))
      .toEqual({ r1d: null, dayStamp: null });
  });
  it('keeps forming Sydney bars out of archive-unavailable history even when UTC is still yesterday', () => {
    const prior = { time: seconds('2026-12-17T00:00:00Z'), close: 100 };
    const forming = { time: seconds('2026-12-17T23:00:00Z'), close: 104 };
    expect(earlierSydneyDailyBars([prior, forming], seconds('2026-12-17T23:05:00Z'))).toEqual([prior]);
    expect(earlierSydneyDailyBars([prior, forming], NaN)).toEqual([]);
  });
  const sameVenue = { symbol: '^AXJO', currency: 'AUD', exchangeTimezoneName: 'Australia/Sydney', instrumentType: 'INDEX', dataGranularity: '1d' };
  const row = (time: number, close: number) => ({ time, open: close - 1, high: close + 1, low: close - 2, close, volume: 100 });
  const source = (metadata: object, bars: ReturnType<typeof row>[]) => ({
    chart: { result: [{ meta: metadata, timestamp: bars.map(row => row.time),
      indicators: { quote: [Object.fromEntries<Array<number | null>>((['open', 'high', 'low', 'close', 'volume'] as const)
        .map(key => [key, bars.map(row => row[key])]))] } }] },
  });
  for (const [day, prior, close, print, received, earlyClose] of [
    ['2026-12-18','2026-12-17','2026-12-18T05:00:00Z','2026-12-18T05:11:00Z','2026-12-18T05:16:00Z',false],
    ['2026-12-24','2026-12-23','2026-12-24T03:10:00Z','2026-12-24T03:12:00Z','2026-12-24T03:26:00Z',true],
    ['2026-12-29','2026-12-24','2026-12-29T05:00:00Z','2026-12-29T05:11:00Z','2026-12-29T05:16:00Z',false],
  ] as const) {
    const open = seconds(day + 'T00:00:00Z') - 3600, previousOpen = seconds(prior + 'T00:00:00Z') - 3600;
    const closeAt = seconds(close), asOf = seconds(print), retrievedAt = seconds(received);
    const calendar = {
      sessionForDate: (market: string, date: string) =>
        market === 'AU' && date === day ? { open, close: closeAt, earlyClose } : null,
      recentSessions: (market: string, date: string) => market === 'AU' && date === day ? [prior, day] : [],
    };
    const bars = [row(previousOpen, 100), row(open, 104)];
    const raw = { ...sameVenue, regularMarketPrice: 104, regularMarketTime: asOf,
      currentTradingPeriod: { regular: { start: open, end: closeAt } } };
    const check = (meta: object = raw, rows = bars, observedAt = retrievedAt) => {
      const live = normalizeLive(source(meta, rows), '^AXJO', observedAt);
      return live && worldWesternClose('^AXJO', live, observedAt, calendar);
    };

    it(`verifies Sydney ${day} using the post-auction print and previous XASX session`, () => {
      const confirmed = check();
      expect(confirmed).toMatchObject({ day, last: 104, sourceDayOnly: true });
      expect(confirmed?.r1d).toBeCloseTo(4);
      expect(withWorldConfirmedClose('^AXJO', [bars[0]!], confirmed).at(-1)?.close).toBe(104);
      expect(check(raw, bars, closeAt + 899)).toBeNull();
      expect(check({ ...raw, regularMarketPrice: 103 })).toBeNull();
      expect(check({ ...raw, currentTradingPeriod: undefined })).toBeNull();
      const live = normalizeLive(source(raw, bars), '^AXJO', retrievedAt)!;
      expect(worldWesternClose('^AXJO', live, retrievedAt, { ...calendar, sessionForDate: () => null })).toBeNull();
      expect(worldWesternClose('^AXJO', live, retrievedAt, { ...calendar, sessionForDate: () => undefined })).toBeNull();
      const auction = earlyClose ? closeAt : closeAt + 600;
      expect(check({ ...raw, regularMarketTime: auction })).toBeNull();
    });

    it(`does not advance ${day} with weak provenance or invent its 1D return`, () => {
      for (const bad of [{ currency: undefined }, { currency: 'USD' }, { instrumentType: undefined },
        { instrumentType: 'EQUITY' }, { exchangeTimezoneName: 'America/New_York' }, { symbol: '^N225' }]) {
        expect(check({ ...raw, ...bad })).toBeNull();
      }
      expect(check(raw, [row(previousOpen - 86400, 99), bars[1]!])).toMatchObject({ day, last: 104, r1d: null });
      expect(check(raw, [bars[1]!])).toMatchObject({ day, last: 104, r1d: null });
    });

    it(`does not promote intraday, repaired or non-unique raw Sydney candles on ${day}`, () => {
      const current = bars[1]!;
      for (const dataGranularity of ['5m', undefined]) {
        expect(check({ ...raw, dataGranularity }, [bars[0]!, row(closeAt + 300, 104)])).toBeNull();
      }
      expect(check(raw, [bars[0]!, { ...current, high: current.close - 0.2 }])).toBeNull();
      const missingClose = source(raw, bars);
      missingClose.chart.result[0]!.indicators.quote[0] = { ...missingClose.chart.result[0]!.indicators.quote[0],
        close: [bars[0]!.close, null] };
      const healed = normalizeLive(missingClose, '^AXJO', retrievedAt)!;
      expect(healed.healedDailyCloseAt).toBe(current.time);
      expect(worldWesternClose('^AXJO', healed, retrievedAt, calendar)).toBeNull();
      expect(check(raw, [bars[0]!, current, row(open + 300, 104)])).toBeNull();
      expect(check(raw, [bars[0]!, current, current])).toBeNull();
      expect(check({ ...raw, atlasIntradayFill: [day] })).toBeNull();
      expect(check({ ...raw, atlasIntradayFill: ['2026-12-99'] })).toBeNull();
      expect(check({ ...raw, atlasIntradayFill: [prior] })).toMatchObject({ day, last: 104, r1d: null });
      // Even a malformed sibling lost during normalization proves the session is ambiguous.
      expect(check(raw, [bars[0]!, current, { ...current, time: open + 300, high: NaN }])).toBeNull();
      expect(check(raw, [bars[0]!, row(previousOpen + 300, 98), current])).toMatchObject({ day, last: 104, r1d: null });
    });
  }
});

describe('overlayRange', () => {
  const leftPixels = (bars: number, width: number) => {
    const { from, to } = overlayRange(bars, width);
    return (-from / (to - from)) * width;
  };
  it.each([23, 65, 130, 250])('keeps %i bars close to the left edge on a wide screen without cutting the first label', bars => {
    for (const width of [700, 1000, 1220]) {
      expect(leftPixels(bars, width)).toBeGreaterThanOrEqual(38);
      expect(leftPixels(bars, width)).toBeLessThanOrEqual(90);
    }
  });
  it('leaves the phone range as it was', () => {
    expect(overlayRange(65, 280)).toEqual({ from: -11, to: 68 });
    expect(overlayRange(250, 280)).toEqual({ from: -40, to: 264 });
  });
  it('still leaves room before the chart has a width', () => {
    expect(overlayRange(65, 0)).toEqual({ from: -11, to: 68 });
  });
});
