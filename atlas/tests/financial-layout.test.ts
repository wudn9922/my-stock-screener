import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { parseFinancials, parseSeries, type FinancialHistory } from '../src/fundamentals/FinancialHistory';
import { METRIC_GROUPS, METRICS } from '../src/fundamentals/financialMetrics';
import {
  addedUpNote,
  quarterSumGaps,
  bankRevenueNote,
  buildView,
  cardSummaryLine,
  keyMetricsSummary,
  quarterStrip,
  summaryChipsLine,
} from '../src/ui/financials/financialsView';
import { QuarterStrip as QuarterStripCard } from '../src/ui/financials/QuarterStrip';
import { StatementTable } from '../src/ui/financials/StatementTable';
import { MetricCard } from '../src/ui/financials/MetricCard';

type Row = { end: string; [key: string]: string | number | null | undefined };

/** Builds a history through the real parser (synthetic numbers; quarter ends given explicitly). */
function history(annual: Row[], quarterly: Row[] = []): FinancialHistory {
  const block = (rows: Row[]) => {
    const values: Record<string, (number | null)[]> = {};
    for (const row of rows)
      for (const key of Object.keys(row)) if (key !== 'end') values[key] = rows.map((r) => (r[key] ?? null) as number | null);
    return { end: rows.map((row) => row.end), values };
  };
  const result = parseFinancials({
    version: 1,
    symbol: 'SYN',
    market: 'US',
    currency: 'USD',
    annual: block(annual),
    quarterly: block(quarterly),
  });
  if (result.status !== 'ok') throw new Error(result.message);
  return result.data;
}

/** Quarterly rows for 2021–2022 with revenue, net income, EPS and gross profit; `skip` leaves quarters out. */
function quarters(skip: string[] = [], eps: (end: string) => number | null = () => 1.5): Row[] {
  const ends = ['2021-03-31', '2021-06-30', '2021-09-30', '2021-12-31', '2022-03-31', '2022-06-30', '2022-09-30', '2022-12-31'];
  // Values follow the calendar position (not the row), so a skipped quarter leaves the others unchanged.
  return ends
    .map((end, i) => ({ end, i }))
    .filter(({ end }) => !skip.includes(end))
    .map(({ end, i }) => ({
      end,
      revenue: 1000 + i * 100,
      netIncome: 100 + i * 10,
      grossProfit: 400 + i * 40,
      epsDiluted: eps(end),
    }));
}

describe('card order on the financials page', () => {
  it('growth leads with EPS, then revenue, then net income', () => {
    expect(METRIC_GROUPS.find((group) => group.id === 'growth')!.metrics).toEqual(['eps', 'revenue', 'netIncome']);
  });

  it('profitability lists the ratios before the amounts', () => {
    const metrics = METRIC_GROUPS.find((group) => group.id === 'profitability')!.metrics;
    expect(metrics.slice(0, 3)).toEqual(['grossMargin', 'operatingMargin', 'netMargin']);
    for (const id of metrics.slice(3)) expect(METRICS[id].unit).not.toBe('pct');
    expect(metrics.slice(0, 3).every((id) => METRICS[id].unit === 'pct')).toBe(true);
  });
});

describe('financial chart metric disclosure', () => {
  const disclosedEnd = '2026-09-26';
  const alignedEnd = '2026-09-30';
  const receipt = { epsDiluted: 'C' as const, epsDilutedSource: 'SEC 8-K EX-99.1' as const, epsDilutedEnd: disclosedEnd };
  const group = METRIC_GROUPS.find((item) => item.id === 'growth')!;
  function renderMetric(data: FinancialHistory, view: ReturnType<typeof buildView>, metric: 'eps' | 'revenue') {
    return renderToStaticMarkup(createElement(MetricCard, { group, history: data, view, metric, onMetric: () => {}, defaultOpen: true }));
  }

  it('uses the actual disclosed period and source only for EPS, not the aligned period or the revenue source', () => {
    const data = history([], [{ end: alignedEnd, epsDiluted: 2.1, revenue: 200, netIncome: 105 }]);
    data.quarterly.epsQuality = [receipt];
    for (const basis of ['reported', 'restated'] as const) {
      const view = buildView(data, 'quarterly', 'all', basis);
      expect(view.metrics.eps.results[0]).toMatchObject({ value: 2.1, basis: 'reported', epsDisclosure: { end: disclosedEnd } });
      const eps = renderMetric(data, view, 'eps');
      expect(eps).toContain('公告期末 2026/09/26');
      expect(eps).toContain('fin-source sec">SEC 8-K EX-99.1');
      expect(eps).not.toContain('期末 2026/09/30');
      const revenue = renderMetric(data, view, 'revenue');
      expect(revenue).toContain('期末 2026/09/30');
      expect(revenue).toContain('fin-source yahoo">Yahoo');
      expect(revenue).not.toContain('SEC 8-K EX-99.1');
    }
  });

  it('does not attach a diluted receipt to basic fallback or a missing EPS', () => {
    for (const basic of [1.8, null]) {
      const data = history([], [{ end: alignedEnd, epsDiluted: null, epsBasic: basic, revenue: 200 }]);
      data.quarterly.epsQuality = [receipt];
      const view = buildView(data, 'quarterly');
      expect(view.metrics.eps.results[0]?.value).toBe(basic);
      expect(view.metrics.eps.results[0]?.epsDisclosure).toBeUndefined();
      expect(renderMetric(data, view, 'eps')).not.toContain('SEC 8-K EX-99.1');
      expect(renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly: view }))).not.toContain('SEC 8-K EX-99.1');
    }
  });

  it('keeps SEC attribution on the original announcement, not on the split-adjusted EPS', () => {
    const data = history([], [
      { end: alignedEnd, epsDiluted: 2.1, netIncome: 210 },
      { end: '2026-12-31', epsDiluted: 1.05, netIncome: 210 },
    ]);
    data.split = { adjusted: false, events: [{ date: '2026-11-01', ratio: 2 }] };
    data.quarterly.epsQuality = [receipt, null];
    const view = buildView(data, 'quarterly');
    expect(view.metrics.eps.results[0]).toMatchObject({ value: 1.05, basis: 'restated', reported: 2.1 });
    view.metrics.eps.window = [0]; // SSR starts with the visible period.
    const eps = renderMetric(data, view, 'eps');
    expect(eps).toContain('期末 2026/09/30');
    expect(eps).toContain('fin-source yahoo">Yahoo');
    expect(eps).toContain('公告 2.10（SEC 8-K EX-99.1，公告期末 2026/09/26）');
  });
});

describe('当季财报 strip', () => {
  it('shows the newest quarter with its EPS, revenue, margins and same-quarter changes, in that order', () => {
    const data = history([], quarters());
    const strip = quarterStrip(buildView(data, 'quarterly'), data.currency);
    expect(strip.cells.map((cell) => cell.id)).toEqual(['eps', 'revenue', 'grossMargin', 'netMargin']);
    expect(strip.period).toBe(buildView(data, 'quarterly').labels[7]!.long);
    const revenue = strip.cells.find((cell) => cell.id === 'revenue')!;
    // Q4 2022 (1700) against Q4 2021 (1300): +30.8%, the same fiscal quarter a year earlier.
    expect(revenue.change.text).toBe('年增 +30.8%');
    expect(revenue.change.tone).toBe('up');
    expect(strip.cells.find((cell) => cell.id === 'eps')!.value).toBe('1.50');
  });

  it('labels a Yahoo-aligned quarter with the reviewed SEC EPS and its true period end', () => {
    const parsed = parseFinancials({ version: 1, symbol: 'AAPL', market: 'US', currency: 'USD', quarterly: {
      end: ['2026-09-30'], fy: [2026], fq: [4], src: ['yahoo'],
      epsQuality: [{ epsDiluted: 'C', epsDilutedFiled: '2026-11-02', epsDilutedEnd: '2026-09-26', epsDilutedSource: 'SEC 8-K EX-99.1' }],
      values: { epsDiluted: [2.10], revenue: [114_477_000_000], netIncome: [30_711_000_000] },
    } });
    if (parsed.status !== 'ok') throw new Error(parsed.message);
    const data = parsed.data;
    const quarterly = buildView(data, 'quarterly');
    const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly }));
    expect(quarterStrip(quarterly, data.currency).cells[0]?.value).toBe('2.10');
    expect(html).toContain('期末日 2026/09/30');
    expect(html).toContain('稀釋 EPS：SEC 8-K EX-99.1，公告期末 2026/09/26');
    expect(data.quarterly.end).toEqual(['2026-09-30']);
  });

  it('a quarter without EPS keeps a dash and its reason; no expectation or estimate fills the gap', () => {
    const data = history([], quarters([], (end) => (end === '2022-12-31' ? null : 1.5)));
    const strip = quarterStrip(buildView(data, 'quarterly'), data.currency);
    const eps = strip.cells.find((cell) => cell.id === 'eps')!;
    expect(strip.period).toBe(buildView(data, 'quarterly').labels[7]!.long);
    expect(eps.value).toBe('—');
    expect(eps.unit).toBe('');
    expect(eps.reason).toEqual(expect.any(String));
    expect(eps.change.text).toBe('年增 —');
  });

  it('counts fields from the latest usable quarter without mixing periods, including a genuine zero EPS', () => {
    const prior = quarters();
    for (const [row, countMissing, missing] of [
      [{ end: '2023-03-31', epsDiluted: 0 }, 3, '營收、毛利率、淨利率'],
      [prior.at(-1)!, 0, null],
    ] as const) {
      const data = history([], [...prior.slice(0, -1).map(item => ({ ...item, netIncome: null })), row]);
      const quarterly = buildView(data, 'quarterly');
      const strip = quarterStrip(quarterly, data.currency);
      expect(strip.index).toBe(quarterly.labels.length - 1);
      expect(strip.period).toBe(quarterly.labels.at(-1)!.long);
      const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly }));
      if (missing) expect(html).toContain(`本季缺 ${countMissing} 個欄位（${missing}）`);
      else expect(html).not.toContain('本季缺');
    }
  });

  it('falls back as a unit when US EPS arrives first, skipping partial quarters but not a real zero', () => {
    const data = history([], [
      ...quarters(),
      { end: '2023-03-31', epsDiluted: 1.23, revenue: 3000 },
      { end: '2023-06-30', epsDiluted: 0 },
    ]);
    const quarterly = buildView(data, 'quarterly');
    const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly }));
    expect(html).toContain(`${quarterly.labels.at(-1)!.long} 僅有 EPS 0.00，改列最近完整季度 ${quarterly.labels.at(-3)!.long}`);
    expect(html).not.toContain('本季缺');
    expect(html).toContain('期末日 2022/12/31');
    expect(html).toContain('年增 +30.8%');
    expect(quarterly.metrics.eps.latestIndex).toBe(9);
  });

  it('uses the previous complete quarter when the latest only has equity', () => {
    const data = history([], [...quarters(), { end: '2023-03-31', equity: 50 }]);
    const quarterly = buildView(data, 'quarterly');
    const strip = quarterStrip(quarterly, data.currency);
    expect(strip.index).toBe(quarterly.labels.length - 2);
    expect(strip.period).toBe(quarterly.labels.at(-2)!.long);
    const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly }));
    expect(html).toContain('最新期無主要欄位，顯示最近可用季度；');
    expect(html).not.toContain('本季缺');
  });

  it('reports no usable headline data if none of the registered quarters has it', () => {
    const data = history([], [{ end: '2023-03-31', equity: 50 }]);
    const quarterly = buildView(data, 'quarterly');
    const strip = quarterStrip(quarterly, data.currency);
    expect(strip.index).toBeNull();
    expect(strip.period).toBeNull();
    const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly }));
    expect(html).toContain('這檔股票沒有可用的季度主要數字');
    expect(html).not.toContain('本季主要欄位可用');
  });

  it('does not count a bank’s inapplicable gross margin as missing', () => {
    const data = history([], quarters().map((row) => ({ ...row, grossProfit: null })));
    data.quality.issues.push('financial-sector-format');
    const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly: buildView(data, 'quarterly') }));
    expect(html).toContain('金融業毛利率不適用');
  });

  it('says how the revenue of a bank that files no total was added up, and only then', () => {
    const data = history([], quarters());
    const strip = () => renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly: buildView(data, 'quarterly') }));
    const note = '銀行營收＝淨利息收入＋非利息收入';
    expect(strip()).not.toContain(note);
    expect(bankRevenueNote(data, 'quarterly')).toBeNull();
    data.quarterly.bankRevenue = data.quarterly.end.map((_, i, all) => i === all.length - 1);
    expect(strip()).toContain(note);
    expect(renderToStaticMarkup(createElement(StatementTable, { history: data, view: buildView(data, 'quarterly') }))).toContain(note);
    expect(bankRevenueNote(data, 'quarterly', 0)).toBeNull();
    expect(bankRevenueNote(data, 'annual')).toBeNull();
    expect(parseSeries({ end: ['2025-12-31', '2026-03-31'], revenueConcept: ['InterestIncomeExpenseNet+NoninterestIncome', null], values: {} },
      'quarterly').bankRevenue).toEqual([true, false]);
  });

  it('names the fiscal years whose four quarters do not add up to the year', () => {
    const year = (end: string, revenue: number, netIncome: number) => ({ end, revenue, netIncome, epsDiluted: 1 });
    const scaled = (rows: Row[]) => rows.map(row => ({ ...row, revenue: (row.revenue as number) * 1e6, netIncome: (row.netIncome as number) * 1e6 }));
    const dated = (annual: Row[], quarterly: Row[]) => {
      const data = history(annual, quarterly);
      for (const kind of ['annual', 'quarterly'] as const) {
        data[kind].fy = data[kind].end.map(end => Number(end.slice(0, 4)));
        data[kind].fq = data[kind].end.map(end => kind === 'annual' ? null : Number(end.slice(5, 7)) / 3);
      }
      return data;
    };
    const table = (data: FinancialHistory) => renderToStaticMarkup(createElement(StatementTable, { history: data, view: buildView(data, 'annual') }));
    const agrees = dated([year('2021-12-31', 4.6e9, 4.6e8), year('2022-12-31', 6.2e9, 6.2e8)], scaled(quarters()));
    expect(quarterSumGaps(agrees)).toEqual([]);
    expect(table(agrees)).not.toContain('四季加總和全年不同');
    const differs = dated([year('2021-12-31', 4.63e9, 4e8), year('2022-12-31', 5e9, 6.2e8)], scaled(quarters()));
    expect(quarterSumGaps(differs)).toEqual([
      { year: 'FY2022', text: '營收四季共 62.0億、全年 50.0億' }, { year: 'FY2021', text: '淨利四季共 4.60億、全年 4.00億' },
    ]);
    expect(table(differs)).toContain('四季加總和全年不同（2 年）');
    // A quarter that is not filed is a gap, not a difference.
    expect(quarterSumGaps(dated([year('2021-12-31', 9e9, 9e8)], scaled(quarters(['2021-06-30']))))).toEqual([]);
  });

  it('says when an EPS was added up from continuing and discontinued operations', () => {
    const data = history([], quarters());
    const strip = () => renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly: buildView(data, 'quarterly') }));
    const note = 'EPS＝持續營業＋停業部門（公司分兩筆申報，由本站相加）';
    expect(strip()).not.toContain(note);
    data.quarterly.addedEps = data.quarterly.end.map((_, i, all) => i === all.length - 1);
    expect(strip()).toContain(note);
    expect(renderToStaticMarkup(createElement(StatementTable, { history: data, view: buildView(data, 'quarterly') }))).toContain(note);
    expect(addedUpNote(data, 'quarterly', 0)).toBeNull();
    expect(addedUpNote(data, 'annual')).toBeNull();
    expect(parseSeries({ end: ['2025-09-30', '2025-12-31', '2026-03-31'], values: {},
      lineTotals: [{ epsDiluted: 'A+B' }, { epsDiluted: 'A', operatingCashFlow: 'C+D' }, null] }, 'quarterly').addedEps).toEqual([true, false, false]);
  });

  it('recognizes gross margin as not applicable when all quarters lack gross profit, even without a sector flag', () => {
    const data = history([], quarters().map(row => ({ ...row, grossProfit: null })));
    const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly: buildView(data, 'quarterly') }));
    expect(html).toContain('毛利率不適用');
    expect(html).not.toContain('目前缺');
  });

  it('keeps a missing latest margin in the count when an earlier quarter had one', () => {
    for (const priorGrossFields of [{ grossProfit: 400 }, { grossProfit: null, costOfRevenue: 500 }]) {
      const data = history([], [
        { end: '2023-03-31', revenue: 1000, netIncome: 50, epsDiluted: 1, ...priorGrossFields },
        { end: '2023-06-30', revenue: 1100, netIncome: 70, epsDiluted: 2 },
      ]);
      for (const sector of [[], ['financial-sector-format']]) {
        data.quality.issues = sector;
        const html = renderToStaticMarkup(createElement(QuarterStripCard, { history: data, quarterly: buildView(data, 'quarterly') }));
        expect(html).toContain('本季缺 1 個欄位（毛利率）');
        expect(html).not.toContain('毛利率不適用');
      }
    }
  });

  it('without quarterly data the strip is empty and says so', () => {
    const data = history([{ end: '2023-12-31', revenue: 100, netIncome: 10 }]);
    const strip = quarterStrip(buildView(data, 'quarterly'), data.currency);
    expect(strip.index).toBeNull();
    expect(strip.period).toBeNull();
    expect(strip.cells.every((cell) => cell.value === '—')).toBe(true);
    expect(strip.cells[0]!.reason).toBe('這檔股票沒有季度資料');
  });
});

describe('same-quarter YoY when a quarter is missing', () => {
  it('pairs each quarter with the same fiscal quarter a year earlier, never with the array neighbour', () => {
    // 2021 Q2 is missing: 2022 Q2 has no year-earlier base, 2022 Q3 must still compare with 2021 Q3 (index 2 → 3 in the array)
    const data = history([], quarters(['2021-06-30']));
    const view = buildView(data, 'quarterly');
    const revenue = view.metrics.revenue.changes;
    const ends = data.quarterly.end;
    const index = (end: string) => ends.indexOf(end);
    expect(revenue[index('2022-06-30')]).toMatchObject({ value: null, baseIndex: null });
    expect(revenue[index('2022-09-30')]!.baseIndex).toBe(index('2021-09-30'));
    expect(revenue[index('2022-09-30')]!.value).toBeCloseTo(((1600 - 1200) / 1200) * 100, 6);
    expect(revenue[index('2022-12-31')]!.baseIndex).toBe(index('2021-12-31'));
    // The quarter after a gap is paired with the quarter a year before it, not with the previous row.
    expect(revenue[index('2022-03-31')]!.baseIndex).toBe(index('2021-03-31'));
    expect(revenue[index('2022-03-31')]!.baseIndex).not.toBe(index('2021-12-31'));
  });

  it('the EPS series keeps its YoY continuous once a Q4 EPS is filled (NFLX-like: the Q4 2021 base is 0.50)', () => {
    const data = history([], quarters([], (end) => (end === '2021-12-31' ? 0.5 : 1.5)));
    const eps = buildView(data, 'quarterly').metrics.eps.changes;
    const ends = data.quarterly.end;
    for (const end of ['2022-03-31', '2022-06-30', '2022-09-30', '2022-12-31']) {
      expect(eps[ends.indexOf(end)]!.value).not.toBeNull();
    }
    expect(eps[ends.indexOf('2022-12-31')]!.value).toBeCloseTo(((1.5 - 0.5) / 0.5) * 100, 6);
    expect(eps[ends.indexOf('2022-12-31')]!.baseIndex).toBe(ends.indexOf('2021-12-31'));
  });
});

describe('folded section summaries', () => {
  const data = history(
    [
      { end: '2020-12-31', revenue: 100, netIncome: 10, epsDiluted: 1, equity: 200, cash: 20 },
      { end: '2021-12-31', revenue: 120, netIncome: 12, epsDiluted: 1.2, equity: 210, cash: 25 },
      { end: '2022-12-31', revenue: 144, netIncome: 15, epsDiluted: 1.5, equity: 220, cash: 30 },
    ],
    quarters(),
  );
  it('key metrics line: the newest period with revenue, net income and EPS', () => {
    const line = keyMetricsSummary(buildView(data, 'quarterly'), 'USD');
    expect(line).toMatch(/^FY2022 Q4：EPS 1\.50美元、營收 .+$/);
  });

  it('summary chips line uses the annual window', () => {
    expect(summaryChipsLine(buildView(data, 'annual'))).toMatch(/^營收 CAGR \+\d+\.\d%/);
  });

  it('uses only values from the newest period in a folded card, including a reported zero', () => {
    const view = buildView(history([], [
      { end: '2025-03-31', operatingCashFlow: 100_000_000, capex: 700_000_000 },
      { end: '2025-06-30', operatingCashFlow: null, capex: 0 },
    ]), 'quarterly');
    expect(cardSummaryLine(view, ['operatingCashFlow', 'capex'], 'TWD')).toBe('資本支出 0.00億元（CY2025 Q2）');
  });

  it('a card line names the first two metrics that have a value, or says there is none', () => {
    const view = buildView(data, 'annual');
    expect(cardSummaryLine(view, ['eps', 'revenue', 'netIncome'], 'USD')).toMatch(/^EPS 1\.50美元、營收 .+（FY2022）$/);
    const empty = buildView(history([{ end: '2022-12-31', revenue: 1 }]), 'annual');
    expect(cardSummaryLine(empty, ['eps', 'netIncome'], 'USD')).toBe('沒有可用的數字');
  });
});

describe('statement table cells', () => {
  it.each(['annual', 'quarterly'] as const)('labels only low-confidence %s EPS values in the table', (kind) => {
    const rows = [
      { end: '2018-12-31', epsDiluted: 1.01 },
      { end: '2019-12-31', epsDiluted: 1.02, epsBasic: 2.02 },
      { end: '2020-12-31', epsDiluted: 1.03 },
      { end: '2021-12-31', epsDiluted: 1.04 },
      { end: '2022-12-31', epsDiluted: 1.05 },
      { end: '2023-12-31', epsBasic: 1.06 },
      { end: '2024-12-31', epsDiluted: 1.07 },
      { end: '2025-12-31' },
    ];
    const data = kind === 'annual' ? history(rows) : history([], rows);
    const props = { history: data, view: buildView(data, kind) };
    expect(renderToStaticMarkup(createElement(StatementTable, props))).not.toContain('fin-eps-grade');

    data[kind].epsQuality = [
      null, { epsDiluted: 'A', epsBasic: 'B' }, { epsDiluted: 'Y' }, { epsDiluted: 'B' },
      { epsDiluted: 'C' }, { epsBasic: 'D', epsDiluted: 'A' }, { epsBasic: 'C' }, { epsDiluted: 'D' },
    ];
    const html = renderToStaticMarkup(createElement(StatementTable, props));
    const badge = '<span class="fin-eps-grade" title="低信心，不計入本益比河流與成長率">';
    expect(html.split('class="fin-eps-grade"')).toHaveLength(4);
    expect(html).toContain(`1.04${badge}B</span>`);
    expect(html).toContain(`1.05${badge}C</span>`);
    expect(html).toContain(`1.06${badge}D</span>`);
  });

  it('each cell carries its value and the year-over-year change under it; there is no per-row switch', () => {
    const data = history(
      [
        { end: '2021-12-31', revenue: 100, netIncome: 10 },
        { end: '2022-12-31', revenue: 120, netIncome: 12 },
      ],
      [],
    );
    const html = renderToStaticMarkup(createElement(StatementTable, { history: data, view: buildView(data, 'annual') }));
    expect(html).toContain('class="fin-cell-value"');
    expect(html).toContain('class="fin-cell-yoy up"');
    expect(html).toContain('+20.0%');
    expect(html).not.toContain('fin-row-toggle');
    expect(html).toContain('顯示年增率');
  });
});
