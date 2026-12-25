import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { parseBreakoutWarning } from '../src/report/breakoutWarning';
import { WarningBody } from '../src/ui/BreakoutWarningCard';

const params = { windowDays: 21, observationDays: 5, minSignals: 15, rule: 'hold5', percentileWindow: 504, percentileMinValid: 252,
  lowPercentile: 10, horizonDays: 40, drawdown: 0.07, episodeGapDays: 20, jumpLimit: 0.3 };
const rows = [
  { date: '2026-11-17', rate: 0.52, n: 600, pct: 30.2, low: false },
  { date: '2026-11-18', rate: 0.40, n: 650, pct: 4.1, low: true },
  { date: '2026-11-19', rate: 0.385, n: 678, pct: 0.6, low: true },
];
const stats = { episodes: 11, hits: 5, avgDrawdown: -0.084, baseHitRate: 0.2445, baseAvgDrawdown: -0.052, pending: 1,
  list: [{ date: '2022-05-13', rate: 0.5723, pct: 8.6, drawdown: -0.1188, hit: true }, { date: '2026-11-03', rate: 0.41, pct: 3, drawdown: null, hit: null }] };
const tw = { asOf: '2026-11-19', index: { symbol: '^TWII', name: '加權指數' }, stocks: 1988, failedStocks: 0, note: '台股只採用突破20EMA。',
  methods: { ema20: { label: '突破20EMA', rows, latest: { ...rows[2]!, lowDays: 2 }, stats } },
  closes: rows.map((r, i) => ({ date: r.date, close: 38000 + i * 100 })) };
const payload = { version: 1, generatedAt: '2026-11-20T00:00:00Z', params, markets: { tw } };

describe('突破達成率警示資料契約', () => {
  it('separates archived, successfully read and actively traded stocks', () => {
    const data = parseBreakoutWarning({ ...payload, markets: { tw: { ...tw, stocks: 1990, failedStocks: 2 } } }).data!;
    const html = renderToStaticMarkup(createElement(WarningBody, { data, market: data.markets.tw! }));
    expect(html).toContain('現行名單共 1,990 檔，成功讀取 1,988 檔');
    expect(html).toContain('成交量大於零');
  });
  it('keeps the retained warning visible, but never labels it with another date or market’s coverage', () => {
    const report = (liquidity: object) => ({
      ...payload, markets: { tw, us: {
        ...tw, index: { symbol: '^GSPC', name: 'S&P 500' },
        update: { status: 'retained', reason: '美股覆蓋不足，沿用 2026-11-20（US current stocks 4880/5452 below 90%）' }, liquidity,
      } },
    });
    const dated = { rule: 'prior-completed-sessions-v1', market: 'us', asOf: tw.asOf,
      windowSessions: 20, minObservations: 16, minAverageShares: 5000,
      listed: 1988, excludedLow: 8, qualified: 1970, unknown: 10, coverageUniverse: 1980, evaluated: 1950 };
    expect(renderWarning(report(dated), 'us')).toContain('日均量須達 5,000 股');
    for (const invalid of [
      { ...dated, asOf: '2026-11-20' }, { ...dated, market: 'tw' }, { ...dated, coverageUniverse: 1970 },
      { ...dated, listed: 1989, coverageUniverse: 1981, unknown: 11 },
    ]) {
      const html = renderWarning(report(invalid), 'us');
      expect(html).toContain('<p class="bw-retained">沿用 <time dateTime="2026-11-19" title="2026-11-19">11/19</time> 的資料：這次美股資料不夠完整</p>');
      expect(html).not.toContain('4880/5452');
      expect(html).not.toContain('11/20');
      expect(html).toContain('38.5%');
      expect(html).not.toContain('日均量須達');
    }
  });
  it('接受只含部分口徑與部分市場的檔案', () => {
    const result = parseBreakoutWarning(payload);
    expect(result.error).toBeUndefined();
    expect(result.data?.markets.us).toBeUndefined();
    expect(result.data?.markets.tw?.methods.ema20?.latest.lowDays).toBe(2);
    expect(renderWarning(payload, 'tw')).not.toContain('bw-retained');
  });
  it('拒絕狀態與門檻不一致、日期錯亂', () => {
    const bad = (method: object) => ({ ...payload, markets: { tw: { ...tw, methods: { ema20: { ...tw.methods.ema20, ...method } } } } });
    expect(parseBreakoutWarning(bad({ rows: [rows[0], { ...rows[1], low: false }, rows[2]] })).error).toBeTruthy();
    expect(parseBreakoutWarning(bad({ rows: [rows[1], rows[0], rows[2]] })).error).toBeTruthy();
    expect(parseBreakoutWarning(bad({ latest: { ...rows[2], lowDays: 0 } })).error).toBeTruthy();
    expect(parseBreakoutWarning(bad({ latest: { ...rows[1], lowDays: 1 } })).error).toBeTruthy();
  });
  it.each([false, true])('保留四捨五入後 P10 的原始狀態 %s', low => {
    const latest = { ...rows[2]!, pct: 10, low, lowDays: low ? 2 : 0 };
    const method = { ...tw.methods.ema20, rows: [rows[0], rows[1], latest], latest };
    const input = { ...payload, markets: { tw: { ...tw, methods: { ema20: method } } } };
    const result = parseBreakoutWarning(input);
    expect(result.data?.markets.tw?.methods.ema20?.latest).toEqual(latest);
  });
  it.each([[9.9, false], [10.1, true], [null, true]] as const)('仍拒絕無法由門檻捨入解釋的狀態 %s / %s', (pct, low) => {
    const badRow = { ...rows[0]!, pct, low };
    const method = { ...tw.methods.ema20, rows: [badRow, ...rows.slice(1)] };
    expect(parseBreakoutWarning({ ...payload, markets: { tw: { ...tw, methods: { ema20: method } } } }).error)
      .toContain('狀態與門檻不一致');
  });
  it('保留正的期間最低價變動，不算跌幅命中', () => {
    const episode = { date: '2023-03-29', rate: .4396, pct: 9.7, drawdown: .0011, hit: false };
    const method = { ...tw.methods.ema20, stats: { ...stats, list: [...stats.list, episode] } };
    const data = parseBreakoutWarning({ ...payload, markets: { tw: { ...tw, methods: { ema20: method } } } }).data;
    expect(data?.markets.tw?.methods.ema20?.stats.list.at(-1)).toEqual(episode);
    const html = renderToStaticMarkup(createElement(WarningBody, { data: data!, market: data!.markets.tw! }));
    expect(html).toContain('最低價相對起點');
    expect(html).toContain('+0.11%');
  });
});

describe('突破達成率警示卡片', () => {
  it('顯示偏低狀態、歷史命中與風險說明', () => {
    const data = parseBreakoutWarning(payload).data!;
    const html = renderToStaticMarkup(createElement(WarningBody, { data, market: data.markets.tw! }));
    expect(html).toContain('▼ 偏低提醒 · 已連續 2 個交易日');
    expect(html).toContain('38.5%');
    expect(html).toContain('P0.6');
    expect(html).toContain('過去 11 次提醒，40 個交易日內大盤跌 7% 以上 <b>5 次</b>');
    expect(html).toContain('任一天約 24%');
    expect(html).toContain('另有 1 次尚在觀察中');
    expect(html).toContain('不是賣出訊號');
    expect(html).toContain('台股只採用突破20EMA。');
    expect(html).toContain('觀察中');
  });
});

const v2Stats = {
  ...stats,
  byDay: [
    { day: 1, n: 12, hit7: 5, retest: 4, bearSwingAny: 7, bearSwingDay40: 3, bearTrend: 2 },
    { day: 11, n: 8, hit7: 4, retest: 3, bearSwingAny: 5, bearSwingDay40: 2, bearTrend: 1 },
    { day: 21, n: 0, hit7: 0, retest: 0, bearSwingAny: 0, bearSwingDay40: 0, bearTrend: 0 },
  ],
  base: { n: 500, hit7Rate: 0.25, retestRate: 0.125, bearSwingAnyRate: 0.4, bearSwingDay40Rate: 0.2, bearTrendRate: 0.05 },
  byStart: [
    { group: 'hot', n: 3, hit7: 2, retest: 1, bearSwingDay40: 1 },
    { group: 'neutral', n: 0, hit7: 0, retest: 0, bearSwingDay40: 0 },
    { group: 'cold', n: 5, hit7: 2, retest: 1, bearSwingDay40: 1 },
    { group: 'above-10', n: 5, hit7: 2, retest: 1, bearSwingDay40: 1 },
    { group: 'at-or-below-10', n: 3, hit7: 2, retest: 1, bearSwingDay40: 1 },
  ],
  list: [
    { ...stats.list[0]!, retest: true, bearSwingAny: true, bearSwingDay40: false, bearTrend: false, fromHigh60: -0.138,
      margin: { heatPct: 96.77, coldMdd: -0.01, state: 'hot' } },
    { ...stats.list[1]!, retest: null, bearSwingAny: false, bearSwingDay40: null, bearTrend: null, fromHigh60: null, margin: null },
  ],
};
const v2Method = { ...tw.methods.ema20, latest: { ...tw.methods.ema20.latest, episodeStart: '2026-10-23', episodeDay: 20, active: true }, stats: v2Stats };
const v2Market = { ...tw, methods: { ema20: v2Method }, context: {
  fromHigh60: -0.138, margin: { heatPct: 80, coldMdd: -0.01, state: 'neutral' },
  byMethod: { ema20: { fromHigh60: -0.15, margin: { heatPct: 10, coldMdd: -0.33, state: 'cold' } } },
}, longHistory: [
  { fromHigh: 'between-15-and-10', marginCold: true, n: 6, hit7: 2, retest: 1, bearSwingDay40: 1 },
  { fromHigh: 'at-or-below-15', marginCold: false, n: 0, hit7: 0, retest: 0, bearSwingDay40: 0 },
] };
const v2 = { ...payload, params: { ...params, activeDays: { tw: 20, us: 40 } }, markets: { tw: v2Market } };
function renderWarning(raw: unknown, marketKey: 'tw' | 'us' = 'tw') {
  const parsed = parseBreakoutWarning(raw);
  expect(parsed.error).toBeUndefined();
  const data = parsed.data!;
  return renderToStaticMarkup(createElement(WarningBody, { data, market: data.markets[marketKey]!, marketKey }));
}

describe('突破達成率警示 v2（相容 version 1）', () => {
  it('preserves optional fields and rejects invalid v2 values', () => {
    const parsed = parseBreakoutWarning(v2);
    expect(parsed.data?.markets.tw?.methods.ema20?.stats.byDay).toEqual(v2Stats.byDay);
    expect(parsed.data?.markets.tw?.context?.byMethod?.ema20?.margin?.coldMdd).toBe(-0.33);
    expect(parsed.data?.markets.tw?.longHistory).toEqual(v2Market.longHistory);
    expect(parseBreakoutWarning({ ...v2, markets: { tw: { ...v2Market, context: { fromHigh60: 0.1 } } } }).error).toBeTruthy();
    expect(parseBreakoutWarning({ ...v2, markets: { tw: { ...v2Market, methods: { ema20: {
      ...v2Method, latest: { ...v2Method.latest, episodeDay: 0 },
    } } } } }).error).toBeTruthy();
  });

  it('uses the 20-day active window, context, current d11, base and group rows', () => {
    const html = renderWarning(v2);
    expect(html).toContain('▼ 提醒中 · 第 20／20 天（<time dateTime="2026-10-23" style="white-space:nowrap">2026/10/23</time> 起）');
    expect(html).toContain('<time dateTime="2026-11-19" style="white-space:nowrap">2026/11/19</time> 分位 P0.6（仍偏低）');
    expect(html).toContain('1／1 項提醒中');
    expect(html).toContain('風險升高');
    expect(html).toContain('之後大約 20 個交易日內');
    expect(html).toContain('過冷 −33%');
    expect(html).toContain('不熱不冷 P80');
    expect(html).toContain('過熱 P97');
    expect(html).toContain('−13.8%');
    expect(html).toContain('提醒第 N 天時，之後 40 個交易日');
    expect(html).toMatch(/<tr[^>]*data-current="true"[^>]*><th scope="row">第 11 天<\/th>/);
    expect(html.match(/data-current="true"/g)).toHaveLength(1);
    expect(html).toContain('4/8');
    expect(html).toContain('無樣本');
    expect(html).toContain('任一天');
    expect(html).toContain('12.5%');
    expect(html).toContain('依提醒開始時的狀態分組');
    expect(html).toContain('2007 年起：大盤已跌深時，融資冷不冷的差別');
    expect(html).toContain('曾轉：未知');
    expect(html).toContain('第 40 天：未知');
    expect(html).toContain('第 40 天：否');
  });

  it.each([
    { active: true, low: true, status: '風險升高', count: 1 },
    { active: false, low: true, status: '提醒期已結束，目前達成率仍偏低', count: 0 },
    { active: false, low: false, status: '目前沒有進行中的提醒', count: 0 },
  ])('separates the reminder window from the current percentile: $status', ({ active, low, status, count }) => {
    const last = { ...rows[2]!, low, pct: low ? 3.2 : 25 };
    const latest = { ...v2Method.latest, ...last, active, episodeDay: active ? 20 : 23, lowDays: low ? 2 : 0 };
    const ema20 = { ...v2Method, latest, rows: [...rows.slice(0, -1), last] };
    const html = renderWarning({ ...v2, markets: { tw: { ...v2Market, methods: { ema20 } } } });
    const summary = html.split('</button>')[0]!;
    const score = html.split('class="bw-score">')[1]!.split('</div>')[0]!;
    expect(summary.includes(`<b>${count}</b><small>／1 項提醒中`)).toBe(active);
    expect(summary.includes('仍偏低')).toBe(!active && low);
    expect(score).toContain(`<b>${status}</b>`);
    expect(score.includes(`${count}／1 項提醒中`)).toBe(active);
    expect(summary).toContain('日頻資料日');
  });

  it('explicit false overrides low=true, while missing active retains the legacy snapshot', () => {
    const make = (latest: object) => ({ ...v2, markets: { tw: { ...v2Market, methods: { ema20: { ...v2Method, latest } } } } });
    const expired = renderWarning(make({ ...v2Method.latest, active: false, episodeDay: 23 }));
    expect(expired).toContain('上次提醒 <time dateTime="2026-10-23" title="2026-10-23">10/23</time> 開始，至資料日已過 23 個交易日');
    expect(expired).toContain('提醒期已結束');
    expect(expired).not.toContain('0／1 項提醒中');
    expect(expired).not.toContain('風險升高');
    expect(expired).not.toContain('今天');
    expect(expired).not.toContain('≤ P10 提醒');
    expect(expired).toContain('偏低門檻：≤ P10');
    expect(expired).toContain('提醒期另依最近一次提醒起算的交易日數判定。');
    expect(expired).toContain('目前達成率仍偏低（P0.6）');
    expect(expired).toContain('<dt>資料日 <time dateTime="2026-11-19" style="white-space:nowrap">2026/11/19</time></dt>');
    const legacy = renderWarning(payload);
    expect(legacy).toContain('1／1 項偏低');
    expect(legacy).toContain('▼ 偏低提醒 · 已連續 2 個交易日');
    expect(legacy).not.toContain('提醒第 N 天時');
    expect(legacy).not.toContain('融資（開始時）');
    const partial = renderWarning(make(tw.methods.ema20.latest));
    expect(partial).toContain('▼ 偏低提醒 · 已連續 2 個交易日');
    expect(partial).toContain('風險升高');
  });

  it('keeps the US active after recovery without rendering any financing fields or groups', () => {
    const recovered = { ...rows[2]!, pct: 25, low: false };
    const usMethod = { ...v2Method, rows: [...rows.slice(0, -1), recovered],
      latest: { ...recovered, lowDays: 0, active: true, episodeStart: '2026-10-23', episodeDay: 20 } };
    const us = { ...v2Market, methods: { ema20: usMethod }, context: {
      fromHigh60: -0.138, margin: null, byMethod: { ema20: { fromHigh60: null, margin: null } },
    }, longHistory: null };
    const html = renderWarning({ ...v2, markets: { us } }, 'us');
    expect(html).toContain('第 20／40 天');
    expect(html).toContain('<time dateTime="2026-11-19" style="white-space:nowrap">2026/11/19</time> 分位 P25（已回升）');
    expect(html).toContain('風險升高');
    expect(html).toContain('−13.8%');
    expect(html).toContain('大盤離 60 日高點：資料不足');
    expect(html).not.toContain('融資：');
    expect(html).not.toContain('融資（開始時）');
    expect(html).not.toContain('依提醒開始時的狀態分組');
    expect(html).not.toContain('2007 年起：');
  });

  it('never warned and no-sample base do not fabricate percentages or a current row', () => {
    const recovered = { ...rows[2]!, pct: 25, low: false };
    const method = { ...v2Method, rows: [...rows.slice(0, -1), recovered],
      latest: { ...recovered, lowDays: 0, active: false, episodeStart: null, episodeDay: null },
      stats: { ...v2Stats, base: { n: 0, hit7Rate: null, retestRate: null, bearSwingAnyRate: null,
        bearSwingDay40Rate: null, bearTrendRate: null } } };
    const html = renderWarning({ ...v2, markets: { tw: { ...v2Market, methods: { ema20: method }, context: null, longHistory: null } } });
    expect(html).toContain('● 未偏低');
    expect(html).toContain('目前沒有進行中的提醒');
    expect(html).not.toContain('data-current=');
    expect(html).toContain('<th scope="row">任一天</th><td>無樣本</td>');
    expect(html).toContain('融資：資料不足');
  });
});
