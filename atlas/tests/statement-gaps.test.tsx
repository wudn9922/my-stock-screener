import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { readFileSync } from 'node:fs';
import { statementRows } from '../src/fundamentals/financialStatements';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { parseStatementGaps, statementGapsFor } from '../src/report/statementGaps';
import { buildView, explainView, keyMetricsSummary, keySummary, quarterStrip } from '../src/ui/financials/financialsView';
import { QuarterStrip } from '../src/ui/financials/QuarterStrip';
import { StatementTable } from '../src/ui/financials/StatementTable';

type Raw = { quarterly: { end: string[]; values: Record<string, (number | null)[]> } };
const history = (change: (raw: Raw) => void = () => undefined) => {
  const raw = JSON.parse(readFileSync(new URL('./fixtures/financials/us-full.json', import.meta.url), 'utf8')) as Raw;
  change(raw);
  const parsed = parseFinancials(raw);
  if (!('data' in parsed)) throw new Error('fixture');
  return parsed.data;
};
const blank = (...cells: [field: string, back: number][]) => history(({ quarterly }) => {
  for (const [field, back] of cells) quarterly.values[field]![quarterly.end.length - back] = null;
});
const ends = history().quarterly.end;
const last = ends.at(-1)!;
const file = (entry: object) => parseStatementGaps({
  version: 1, asOf: '2026-12-22', companies: { AAPL: entry },
  texts: { none: '那一期的報表沒有列這個數字', wait: '等 SEC 更新', half: 'SEC 只有這家公司的半年報數字，沒有單季' },
});
const gapsOf = (entry: object) => statementGapsFor(file(entry), 'AAPL');
const text = (html: string) => html.replace(/<[^>]+>/g, '');

describe('statement gaps', () => {
  it('shows investment company amounts as distinct lines, not industrial sales or earnings', () => {
    const raw = { version: 1, symbol: 'FUND', market: 'US', currency: 'USD', statementBasis: 'bdc-investment-operations',
      quarterly: { end: ['2026-06-30', '2026-03-31'], values: { bdcInvestmentIncome: [20, 10], bdcNetAssetsFromOperations: [-3, 4] } } };
    const result = parseFinancials(raw);
    if (result.status !== 'ok') throw Error('missing financials');
    expect(result.data.quarterly.values.revenue).toEqual([null, null]);
    expect(result.data.quarterly.values.netIncome).toEqual([null, null]);
    const rows = statementRows(result.data, 'quarterly', 'income');
    expect(rows.find((r) => r.label === '投資總收入')?.values).toEqual([10, 20]);
    expect(rows.find((r) => r.label === '營運淨資產增減')?.values).toEqual([4, -3]);
    expect(rows.some((r) => r.id === 'revenue' || r.id === 'netIncome')).toBe(false);
    // The cards show those two lines and nothing that an investment company does not file.
    const view = buildView(result.data, 'quarterly');
    expect(view.metrics.revenue).toMatchObject({ label: '投資總收入', values: [10, 20] });
    expect(quarterStrip(view, 'USD').cells.map((cell) => cell.label)).toEqual(['投資總收入', '營運淨資產增減']);
    expect(keySummary(view).tiles.map((tile) => tile.value)).toEqual([20, -3]);
    expect(keyMetricsSummary(view, 'USD')).toContain('投資總收入');
  });
  it('distinguishes a missing company file from a missing standing quarter', () => {
    expect(gapsOf({ missingFile: 'wait' })?.missingFile).toBe('等 SEC 更新');
    expect(gapsOf({ missingFile: 'unrecognized' })?.missingFile).toBeNull();
    expect(gapsOf({ freq: 'half' })?.missingFile).toBeNull();
  });
  it('knows a reason only for the listed cells, and a whole-column one only in the recent window', () => {
    const gaps = gapsOf({ gaps: { none: ['q:*:equity', `q:${ends.at(-2)},${last}:eps,revenue`], unknown: [`q:${last}:netIncome`] } })!;
    const at = ends.length - 1;
    expect(gaps.why('quarterly', '缺 EPS', ends, at - 1)).toBe('那一期的報表沒有列這個數字');
    expect(gaps.why('quarterly', '缺營收', ends, at - 2)).toBeNull();
    expect(gaps.why('annual', '缺營收', ends, at)).toBeNull();
    expect(gaps.why('quarterly', '缺淨利', ends, at)).toBeNull();
    expect(gaps.why('quarterly', '缺股東權益', ends, ends.length - 12)).not.toBeNull();
    expect(gaps.why('quarterly', '缺股東權益', ends, ends.length - 13)).toBeNull();
    expect(gaps.why('quarterly', undefined, ends, at)).toBeNull();
    expect(statementGapsFor(file({}), 'constructor')).toBeNull();
    expect(statementGapsFor(null, 'AAPL')).toBeNull();
  });

  it('reads a run of periods as every period from one to the other', () => {
    const gaps = gapsOf({ gaps: { none: [`q:${ends.at(-8)}~${ends.at(-4)},${last}:revenue,eps`] } })!;
    for (const [back, known] of [[9, false], [8, true], [6, true], [4, true], [3, false], [1, true]] as const)
      expect(gaps.why('quarterly', '缺營收', ends, ends.length - back) !== null).toBe(known);
    expect(gaps.why('quarterly', '缺 EPS', ends, ends.length - 6)).toBe('那一期的報表沒有列這個數字');
    expect(gaps.why('annual', '缺營收', ends, ends.length - 6)).toBeNull();
  });

  it('joins neighbouring holes with one reason and ignores those since filled', () => {
    const gaps = gapsOf({ gaps: { none: ['q:2024-03-31/2024-09-30', 'q:2024-09-30/2025-03-31', 'q:2020-03-31/2020-09-30'] } })!;
    expect(gaps.holes('quarterly', ['2020-03-31', '2020-06-30', '2020-09-30', '2024-03-31', '2024-09-30', '2025-03-31']))
      .toEqual([{ from: '2024-03-31', to: '2025-03-31', text: '那一期的報表沒有列這個數字' }]);
  });

  it('writes the reason under the table and on the cell', () => {
    const data = blank(['revenue', 1], ['revenue', 2], ['netIncome', 1]);
    const gaps = gapsOf({ gaps: { none: [`q:${last}:revenue`], wait: [`q:${last}:netIncome`] } });
    const view = explainView(buildView(data, 'quarterly'), gaps);
    const table = renderToStaticMarkup(<StatementTable history={data} view={view} gaps={gaps} />);
    expect(text(table)).toContain('為什麼有空白（2 項）');
    expect(text(table)).toContain(`營收（${view.labels.at(-1)!.long}）：那一期的報表沒有列這個數字。`);
    expect(text(table)).toContain(`淨利（${view.labels.at(-1)!.long}）：等 SEC 更新。`);
    expect(table).toContain('title="那一期的報表沒有列這個數字"');
    expect(table).toContain('title="缺營收"');      // the other quarter: no known reason
    expect(view.metrics.revenue.results.at(-1)!.reason).toBe('缺營收：那一期的報表沒有列這個數字');
  });

  it('explains the headline quarter of a company that never files the figure', () => {
    const data = history(({ quarterly }) => { quarterly.values.revenue = quarterly.end.map(() => null); });
    const gaps = gapsOf({ gaps: { none: ['q:*:revenue'] } });
    const view = explainView(buildView(data, 'quarterly'), gaps);
    expect(text(renderToStaticMarkup(<QuarterStrip history={data} quarterly={view} gaps={gaps} />))).toMatch(/本季缺 .*營收.*。那一期的報表沒有列這個數字。/);
  });

  it('says once that a half-yearly reporter has no quarters', () => {
    const data = history(({ quarterly }) => {
      for (const name of ['revenue', 'netIncome', 'epsBasic', 'epsDiluted', 'grossProfit', 'costOfRevenue']) quarterly.values[name] = quarterly.end.map(() => null);
    });
    const gaps = gapsOf({ freq: 'half' });
    const view = explainView(buildView(data, 'quarterly'), gaps);
    const strip = text(renderToStaticMarkup(<QuarterStrip history={data} quarterly={view} gaps={gaps} />));
    expect(strip.split('SEC 只有這家公司的半年報數字，沒有單季。')).toHaveLength(2);
    expect(text(renderToStaticMarkup(<StatementTable history={data} view={view} gaps={gaps} />))).toContain('為什麼有空白（1 項）單季數字：SEC 只有這家公司的半年報數字，沒有單季。');
  });

  it('changes nothing without the file', () => {
    const data = blank(['revenue', 1]);
    const view = buildView(data, 'quarterly');
    expect(explainView(view, null)).toBe(view);
    expect(renderToStaticMarkup(<StatementTable history={data} view={view} gaps={null} />)).not.toContain('為什麼有空白');
    expect(parseStatementGaps({ version: 2 })).toBeNull();
  });
});

describe('loading', () => {
  afterEach(() => { vi.unstubAllGlobals(); vi.resetModules(); });
  it.each([
    ['404', () => new Response('', { status: 404 }), 1],
    ['503', () => new Response('', { status: 503 }), 2],
    ['HTML', () => new Response('<!doctype html>'), 2],
    ['offline', () => { throw new TypeError('offline'); }, 2],
    ['a valid file', () => Response.json({ version: 1, texts: {}, companies: {} }), 1],
  ])('%s never throws and is asked again only when that can help', async (name, answer, requests) => {
    const fetcher = vi.fn(async () => answer());
    vi.stubGlobal('fetch', fetcher);
    const { loadStatementGaps } = await import('../src/report/statementGaps');
    const results = [await loadStatementGaps(), await loadStatementGaps()];
    expect(results[0] === null).toBe(name !== 'a valid file');
    expect(fetcher).toHaveBeenCalledTimes(requests);
  });
});
