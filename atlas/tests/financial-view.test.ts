import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { barLayout, barPath, labelPlan, labelsThatFit, labelWidth } from '../src/ui/financials/barGeometry';
import {
  buildView,
  annualRoicSummary,
  overviewPeriod,
  changeCellText,
  keyChangeText,
  stripChangeText,
  cagrText,
  cagrPeriods,
  metricPeriodText,
  depthText,
  digitsFor,
  formatValue,
  moneyScale,
  oiFieldText,
  periodSourceText,
  provenanceText,
  revisionText,
  unitText,
  yoyText,
} from '../src/ui/financials/financialsView';

// Synthetic fixtures (made-up numbers), see tests/fixtures/financials/.
const fixture = (name: string) => {
  const result = parseFinancials(JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials', name), 'utf8')));
  if (result.status !== 'ok') throw new Error(name);
  return result.data;
};

describe('financials view model', () => {
  it('labels calculated annual EPS as an estimate rather than an SEC-reported per-share figure', () => {
    const raw = JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials/us-full.json'), 'utf8'));
    raw.annual.fieldSrc = raw.annual.end.map(() => ({ epsDiluted: 'estimated' }));
    raw.annual.yearBasis = raw.annual.end.map(() => ({ epsDiluted: 'estimated' }));
    const parsed = parseFinancials(raw);
    if (parsed.status !== 'ok') throw Error('invalid fixture');
    expect(parsed.data.annual.fieldSrc?.[0]?.epsDiluted).toBe('estimated');
    expect(parsed.data.annual.yearBasis?.[0]?.epsDiluted).toBe('estimated');
    expect(periodSourceText(parsed.data.annual, 0)).toContain('推算');
    expect(parsed.data.annual.filedListedEps?.[0]?.epsDiluted).not.toBe(true);
  });

  it('uses annual figures for annual filers with no quarterly income statement, but keeps complete interim earnings', () => {
    const input = JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials/us-full.json'), 'utf8'));
    input.foreignReporter = true;
    const at = (q: number, income: boolean) => {
      const raw = structuredClone(input);
      raw.quarterly = { end: input.quarterly.end.slice(-q).slice(0, q),
        values: income ? { revenue: [60], netIncome: [6] } : { equity: [100, 120] } };
      const loaded = parseFinancials(raw);
      if (loaded.status !== 'ok') throw Error('fixture');
      const { data } = loaded;
      return overviewPeriod(data, buildView(data, 'quarterly'), buildView(data, 'annual'));
    };
    for (const q of [0, 1, 2]) {
      const annual = at(q, false);
      expect(annual.kind).toBe('annual');
      expect(annual.metrics.grossMargin.latestIndex).not.toBeNull();
      expect(annual.metrics.revenue.latestIndex).not.toBeNull();
    }
    expect(at(1, true).kind).toBe('quarterly');
  });

  it('counts only supported ROIC years, identifying missing debt, and leaves an ordinary quarterly reporter unchanged', () => {
    const data = fixture('us-full.json');
    const regular = buildView(data, 'annual');
    expect(annualRoicSummary(data, regular).value).toBe(regular.metrics.roic.average?.value);
    data.foreignReporter = true;
    data.quarterly.end = [];
    data.annual.values.totalDebt = data.annual.end.map((_, i) => i < 2 ? 5 : null);
    const annual = buildView(data, 'annual');
    const summary = annualRoicSummary(data, annual);
    expect(summary.value).not.toBeNull();
    expect(summary.note).toContain('10 年中 2 年可計算');
    expect(summary.note).toContain('缺有息負債');
  });

  it('caps good for issuer filing / Yahoo-only EPS limitations but preserves limited and unrelated grades', () => {
    const raw = JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials/us-full.json'), 'utf8'));
    for (const [issue, level, expected] of [
      ['foreign-gaap', 'good', 'partial'], ['eps-yahoo-only', 'good', 'partial'],
      ['foreign-gaap', 'limited', 'limited'], ['foreign-currency', 'good', 'good'],
    ]) {
      const parsed = parseFinancials({ ...raw, quality: { ...raw.quality, issues: [issue], level } });
      expect(parsed.status === 'ok' && parsed.data.quality.level).toBe(expected);
    }
  });

  it('describes operating-income precedence without assigning a source to a mixed-period cell', () => {
    expect(oiFieldText({ oiField: 'operatingIncome', value: 5, basis: 'reported', formula: '', inputs: [], notes: [] }))
      .toBe('營業利益優先採列示欄，缺漏時採一般欄');
    expect(oiFieldText({ oiField: 'operatingIncomeReported', value: 5, basis: 'reported', formula: '', inputs: [], notes: [] }))
      .toBe('營業利益優先採列示欄，缺漏時採一般欄');
    expect(oiFieldText(undefined)).toBeNull();
  });

  it('only attributes missing quarterly values to an aligned SEC supplemental receipt', () => {
    const fixtureData = JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials/us-full.json'), 'utf8'));
    const q = fixtureData.quarterly;
    const i = q.end.length - 1;
    q.src[i] = 'sec';
    q.secEnd = q.end.map((end: string) => end);
    q.secIncomeFiling = q.end.map(() => null);
    q.secIncomeFiling[i] = { cik: '0001045810', accession: '0001045810-26-000101', filed: '2026-12-09', form: '10-Q' };
    q.values.operatingCashFlow[i] = null;
    const check = () => {
      const result = parseFinancials(fixtureData);
      if (result.status !== 'ok') throw new Error('invalid fixture');
      return buildView(result.data, 'quarterly');
    };
    expect(metricPeriodText(check(), 'operatingCashFlow')).toContain('SEC 補值尚無可驗證的單季數值（不以累計替代）');
    expect(metricPeriodText(check(), 'revenue')).not.toContain('SEC 補值');
    q.secIncomeFiling[i].filed = '2020-01-01';
    expect(metricPeriodText(check(), 'operatingCashFlow')).toContain('此欄位尚無資料');
  });

  it('charts the latest 10 years / 20 quarters and keeps every period for the table', () => {
    const us = fixture('us-full.json');
    const annual = buildView(us, 'annual');
    expect(annual.metrics.revenue.window).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);
    const quarterly = buildView(us, 'quarterly');
    expect(quarterly.metrics.revenue.window).toEqual(Array.from({ length: 15 }, (_, index) => index));
    expect(quarterly.metrics.revenue.values).toHaveLength(15);
    // Quarterly CAGR compares the same fiscal quarter (FY2023 Q3 → FY2025 Q3).
    expect(quarterly.metrics.revenue.cagr).toMatchObject({ from: '2022-06-25', to: '2025-06-28' });
    // Margins get a window average instead of a CAGR.
    expect(annual.metrics.grossMargin.cagr).toBeNull();
    expect(annual.metrics.grossMargin.average!.count).toBe(10);
  });

  it('latest value skips trailing gaps; loss-maker YoY and CAGR read 轉盈 / 期間有虧損', () => {
    const us = buildView(fixture('us-full.json'), 'annual');
    expect(us.metrics.interestCoverage.latestIndex).toBe(8);
    const loss = buildView(fixture('loss-maker.json'), 'annual');
    expect(yoyText(loss.metrics.netIncome.yoy, 'money')).toEqual({ text: '轉盈', tone: 'up' });
    expect(cagrText(loss.metrics.netIncome.cagr).text).toBe('期間有虧損，無法計算 CAGR');
    expect(cagrText(loss.metrics.revenue.cagr).text).toMatch(/^CAGR \+\d+\.\d%（4 年）$/);
    const bank = buildView(fixture('bank.json'), 'annual');
    expect(bank.metrics.grossMargin.latestIndex).toBeNull();
  });

  it('chip texts: growth in %, Chinese percentage points, multiples in 倍', () => {
    expect(yoyText({ value: 2.06, mode: 'growth', label: null, baseIndex: 0 }, 'money')).toEqual({ text: 'YoY +2.1%', tone: 'up' });
    const marginChange = { value: -1.24, mode: 'diff', label: null, baseIndex: 0 } as const;
    expect(yoyText(marginChange, 'pct')).toEqual({ text: 'YoY -1.2 個百分點', tone: 'down' });
    expect(stripChangeText(marginChange)).toEqual({ text: '-1.2 個百分點', tone: 'down' });
    expect(keyChangeText(marginChange)).toEqual({ text: '年增 -1.2 個百分點', tone: 'down' });
    expect(changeCellText(marginChange)).toEqual({ text: '-1.2 個百分點', tone: 'down' });
    expect(yoyText({ value: 0.1, mode: 'diff', label: null, baseIndex: 0 }, 'times').text).toBe('YoY +0.10倍');
    expect(yoyText({ value: -150, mode: 'growth', label: '轉虧', baseIndex: 0 }, 'money').text).toBe('轉虧 -150.0%');
    expect(yoyText(null, 'money').text).toBe('YoY —');
  });

  it('amounts in 億, or 兆 once a value reaches 1 兆, in the statement currency', () => {
    expect(moneyScale([3.93e11, null])).toEqual({ divisor: 1e8, unit: '億' });
    expect(moneyScale([2.894e12])).toEqual({ divisor: 1e12, unit: '兆' });
    expect(formatValue(3.93e11, 'money', moneyScale([3.93e11]))).toBe('3,930');
    expect(formatValue(2.894e12, 'money', moneyScale([2.894e12]))).toBe('2.89');
    expect(formatValue(-0.04, 'pct', moneyScale([]))).toBe('0.0'); // never "-0.0"
    expect(unitText('money', 'USD')).toBe('億美元');
    expect(unitText('money', 'TWD', { divisor: 1e12, unit: '兆' })).toBe('兆元');
    expect(unitText('money', 'DKK')).toBe('億 DKK');
    expect(unitText('eps', 'TWD')).toBe('元');
    expect(digitsFor([3930, 2140], 'money')).toBe(0);
    expect(digitsFor([8, 51], 'money')).toBe(1);
    expect(digitsFor([0.45, 1.2], 'times')).toBe(2);
  });

  it('honest depth and provenance notes', () => {
    const us = fixture('us-full.json');
    expect(depthText(us, 'annual')).toBe('含 SEC 申報歷史，共約 10 年（FY2015 起）；之後每季自動累積。');
    expect(provenanceText(us, 'annual')).toBe('資料來源：SEC EDGAR（FY2015–FY2020） ＋ Yahoo Finance（FY2021–FY2024）');
    const tsmc = fixture('tsmc-twd.json');
    expect(depthText(tsmc, 'annual')).toBe('目前約 4 年（FY2021 起）；Yahoo 只回溯約 4 年，之後每季自動累積。');
    expect(depthText(tsmc, 'quarterly')).toBe('目前 10 季（FY2023 Q1 起）；之後每季自動累積。');
    expect(provenanceText(tsmc, 'quarterly')).toBe('資料來源：Yahoo Finance');
    expect(revisionText(us, us.quality.revisions[0]!)).toBe('FY2020 營收：2,760.00億 → 2,815.00億（保留 SEC 值，Yahoo 不同）');
  });

  it('keeps interleaved SKYD-shaped quarterly filings in chronological, non-overlapping ranges', () => {
    const ends = ['2024-09-30', '2024-12-31', '2025-03-31', '2025-06-30', '2025-09-30',
      '2025-12-31', '2026-03-31', '2026-06-30', '2026-09-30'];
    const result = parseFinancials({ symbol: 'SKYD', quarterly: { end: ends,
      fq: [3, 4, 1, 2, 3, 4, 1, 2, 3], src: ['sec', 'sec', 'sec', 'sec', 'yahoo', 'yahoo', 'sec', 'sec', 'yahoo'],
      values: { revenue: ends.map(() => 10) } } });
    if (result.status !== 'ok') throw Error(result.status);
    expect(provenanceText(result.data, 'quarterly')).toBe(
      '資料來源：SEC EDGAR（FY2024 Q3–FY2025 Q2） ＋ Yahoo Finance（FY2025 Q3–FY2025 Q4） ＋ '
      + 'SEC EDGAR（FY2026 Q1–FY2026 Q2） ＋ Yahoo Finance（FY2026 Q3）',
    );
  });

  it('does not imply coverage across an absent quarter and keeps same-period supplements separate', () => {
    const result = parseFinancials({ symbol: '8027.TWO', market: 'TW',
      quarterly: { end: ['2014-03-31', '2014-09-30', '2014-12-31', '2015-03-31', '2015-09-30'],
        src: ['finmind', 'mops', 'mops', 'finmind', 'finmind'],
        fieldSrc: [null, { cash: 'finmind' }], values: { revenue: [1, 2, 3, 4, 5], cash: [null, 1] } } });
    if (result.status !== 'ok') throw Error(result.status);
    expect(provenanceText(result.data, 'quarterly')).toBe(
      '資料來源：公開資訊觀測站（FinMind）（FY2014 Q1） ＋ 公開資訊觀測站（MOPS）（FY2014 Q3–FY2014 Q4）'
      + ' ＋ 公開資訊觀測站（FinMind）（FY2015 Q1） ＋ 公開資訊觀測站（FinMind）（FY2015 Q3）'
      + '；公開資訊觀測站（FinMind） 季度欄位回補（FY2014 Q3：現金及短期投資），其餘欄位依原列來源',
    );
    expect(periodSourceText(result.data.quarterly, 1)).toBe('MOPS ＋ FinMind 欄位回補');
  });

  it('shows MOPS periods and MOPS fills in a FinMind period', () => {
    const result = parseFinancials({
      version: 1, symbol: '1234.TW', market: 'TW', currency: 'TWD',
      annual: {
        end: ['2018-12-31', '2019-12-31'],
        src: ['mops', 'finmind'],
        values: { revenue: [10, 20], netIncome: [1, 2] },
        fieldSrc: [null, { revenue: 'mops' }],
      },
    });
    if (result.status !== 'ok') throw new Error(result.status);
    expect(periodSourceText(result.data.annual, 0)).toBe('MOPS');
    expect(periodSourceText(result.data.annual, 1)).toBe('FinMind ＋ MOPS 欄位回補');
    expect(provenanceText(result.data, 'annual')).toContain('公開資訊觀測站（MOPS） 年度欄位回補');
  });
});

describe('bar geometry', () => {
  it('draws negatives below a zero baseline that sits inside the plot', () => {
    const layout = barLayout([10, -5, null, 20], 200, { plot: 120, labelPad: 16, axis: 18 });
    expect(layout.top).toBe(16);
    expect(layout.zeroY).toBeCloseTo(16 + (20 / 25) * 120);
    expect(layout.bars[0]!.yEnd).toBeLessThan(layout.zeroY);
    expect(layout.bars[1]!.negative).toBe(true);
    expect(layout.bars[1]!.yEnd).toBeCloseTo(136);
    expect(layout.bars[2]!.yEnd).toBe(layout.zeroY);
    expect(layout.height).toBe(136 + 16 + 18);
    expect(barPath(layout.bars[2]!, layout.zeroY)).toBe('');
    // Rounded at the data end only: the path starts and ends on the baseline.
    expect(barPath(layout.bars[1]!, layout.zeroY)).toMatch(new RegExp(`^M[\\d.]+,${layout.zeroY.toFixed(1).replace(/\.0$/, '')}`));
  });

  it('all-positive charts keep the baseline at the bottom; slots split the width', () => {
    const layout = barLayout([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 330);
    expect(layout.zeroY).toBe(layout.bottom);
    expect(layout.bars[9]!.slotX).toBeCloseTo(297);
    expect(layout.bars[0]!.width).toBeCloseTo(330 / 10 * 0.62);
  });

  it('labels every annual bar when they fit, the extremes otherwise; quarterly only latest / max / min', () => {
    const values = [3930, 2140, 2280, 2640, 2590, 2760, 3620, 3920, 3850, 3930];
    const texts = values.map((value) => value.toLocaleString('en-US'));
    expect(labelWidth('3,930', 10)).toBeLessThan(33);
    expect(labelPlan(texts, 33, 'all', values, 9).indices.size).toBe(10);
    const wide = ['-12,345', '12,345', '22,345'];
    expect(labelPlan(wide, 30, 'all', [-12345, 12345, 22345], null).indices).toEqual(new Set([2, 0]));
    const quarterly = labelPlan(['1', '5', '2', '9', '3'], 28, 'extremes', [1, 5, 2, 9, 3], 1);
    expect([...quarterly.indices].sort()).toEqual([0, 1, 3, 4]);
  });

  it('leaves out a label that would touch a more important one', () => {
    const labels = [0, 20, 40, 100].map((x) => ({ x, width: 30 }));
    expect(labelsThatFit(labels, [3, 2, 1, 0])).toEqual(new Set([3, 2, 0]));
    expect(labelsThatFit(labels, [1, 3, 2, 0])).toEqual(new Set([1, 3]));
  });
});


it('identifies each card’s real fiscal period and both actual endpoints of EPS CAGR (#7, #9)', () => {
  const synthetic = parseFinancials({
    symbol: 'NVDA',
    quarterly: {
      fy: [2026, 2027, 2027], fq: [3, 2, 3], end: ['2026-09-30', '2027-06-30', '2027-09-30'],
      values: { revenue: [10, 40, 50], epsDiluted: [1, 2, 3], operatingCashFlow: [2, 3, null] },
    },
  });
  if (synthetic.status !== 'ok') throw new Error(synthetic.status);
  const view = buildView(synthetic.data, 'quarterly');
  expect(metricPeriodText(view, 'revenue')).toBe('FY2027 Q3');
  expect(metricPeriodText(view, 'operatingCashFlow')).toBe('FY2027 Q3 此欄位尚無資料，顯示 FY2027 Q2');
  expect(cagrPeriods(view.metrics.eps.cagr, view.labels)).toBe('FY2026 Q3 – FY2027 Q3');
});

describe('SEC revenue comparisons on the stock page', () => {
  it.each([
    ['HGTY', '2025-09-30', '2026-09-30', 391417000, 354242000, -9.5],
    ['JEF', '2025-08-31', '2026-08-31', 2047432000, 2221934000, 8.5],
  ] as const)('compares the same presentation for %s and rejects a stale receipt', (symbol, baseEnd, end, stored, value, expected) => {
    const raw = JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials/us-full.json'), 'utf8'));
    raw.symbol = symbol;
    raw.quarterly = {
      end: [baseEnd, end], fy: [2025, 2026], fq: [3, 3], src: ['sec', 'sec'], values: { revenue: [stored, value] },
    };
    const read = () => {
      const result = parseFinancials(raw);
      if (result.status !== 'ok') throw new Error(symbol);
      return buildView(result.data, 'quarterly').metrics.revenue.changes.at(-1)?.value;
    };
    expect(read()).toBeCloseTo(expected, 1);
    raw.quarterly.yearBasis = [{ revenueScope: 'earlier' }, null];
    raw.quarterly.values.revenue[0] = 114000000;
    expect(read()).toBeNull();
    raw.quarterly.revenueComparison = [null, { baseEnd, end, stored: 114000000, value, comparable: stored }];
    expect(read()).toBeCloseTo(expected, 1);
    raw.quarterly.revenueComparison[1].stored += 1;
    expect(read()).toBeNull();
  });

  it('does not compare or chain insurance revenue under IFRS 17 with the revenue of earlier years', () => {
    const ends = ['2024-09-30', '2025-09-30', '2026-09-30'];
    const raw = {
      version: 1, symbol: '2816.TW', market: 'TW', currency: 'TWD', source: 'finmind', generatedAt: '2026-12-30T00:00:00Z', fyEndMonth: 12,
      annual: { end: ['2025-12-31'], fy: [2025], fq: [null], src: ['finmind'], values: { netIncome: [1] } },
      quarterly: {
        end: ends, fy: [2024, 2025, 2026], fq: [3, 3, 3], src: ['finmind', 'finmind', 'finmind'],
        values: { revenue: [2_700_000, 2_946_000, 3_864_000], netIncome: [300_000, 373_000, 510_000] },
        yearBasis: null as unknown,
      },
    };
    const metrics = () => {
      const result = parseFinancials(raw);
      if (result.status !== 'ok') throw new Error('unreadable');
      return buildView(result.data, 'quarterly').metrics;
    };
    expect(metrics().revenue.yoy!.value).toBeCloseTo(31.2, 1);
    raw.quarterly.yearBasis = [null, null, { revenueScope: 'ifrs17-insurance' }];
    const { revenue, netMargin, netIncome } = metrics();
    expect(revenue.values).toEqual(raw.quarterly.values.revenue);
    expect(revenue.yoy).toMatchObject({ value: null, reason: '營收的計算方式改變，不能直接比較' });
    expect(revenue.cagr!.value).toBeNull();
    expect(revenue.results[2]!.notes.join()).toContain('保險收入');
    expect(revenue.results[1]!.notes).toEqual([]);
    expect(netMargin.yoy!.value).toBeNull();
    expect(netMargin.changes[1]!.value).not.toBeNull();
    expect(netIncome.yoy!.value).toBeCloseTo(36.7, 1);
  });
});
