import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { KeyMetrics } from '../src/ui/financials/KeyMetrics';
import { SummaryChips } from '../src/ui/financials/SummaryChips';
import { buildView, overviewPeriod } from '../src/ui/financials/financialsView';

it('shows sourced annual key metrics, margin and supported annual ROIC when no quarterly statements exist', () => {
  const raw = JSON.parse(readFileSync(resolve(import.meta.dirname, 'fixtures/financials/us-full.json'), 'utf8'));
  raw.foreignReporter = true;
  raw.quarterly = { end: [], values: {} };
  const loaded = parseFinancials(raw);
  if (loaded.status !== 'ok') throw Error('fixture');
  const history = loaded.data;
  const annual = buildView(history, 'annual');
  const current = overviewPeriod(history, buildView(history, 'quarterly'), annual);
  const keys = renderToStaticMarkup(<KeyMetrics history={history} view={current} />);
  const chips = renderToStaticMarkup(<SummaryChips history={history} annual={annual} current={current} />);
  expect(keys).not.toContain('這檔股票沒有可用的期別');
  expect(keys).toContain('年度</small>');
  expect(chips).toContain('FY2024 年度');
  expect(chips).toContain('46.2%');
  expect(chips).toMatch(/平均 ROIC [\d.,-]+%/);
  expect(chips).toContain('10 年中 10 年可計算');
});
