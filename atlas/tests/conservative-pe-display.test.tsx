import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { ConservativePeCard } from '../src/ui/financials/ConservativePeCard';
import us from './fixtures/financials/us-full.json';

it('renders compact forecast values using the true fiscal quarter, not the calendar quarter', () => {
  const fiscalYears = Array.from({ length: 10 }, (_, index) => 2016 + index);
  const annualEps = [5.1, 5.2, 5.3, 5.4, 5.3, 5.35, 5.4, 5.45, 5.5, 5.55];
  const quarterlyEnds = ['2023-12-31', '2024-03-31', '2024-06-30', '2024-09-30', '2024-12-31', '2025-03-31', '2025-06-30'];
  const history = parseFinancials({
    ...us, fyEndMonth: 9, quality: { ...us.quality, issues: [] },
    annual: {
      end: fiscalYears.map(year => `${year}-09-30`), fy: fiscalYears, fq: fiscalYears.map(() => null),
      src: fiscalYears.map(() => 'sec'), values: { epsDiluted: annualEps },
    },
    quarterly: {
      end: quarterlyEnds, fy: [2024, 2024, 2024, 2024, 2025, 2025, 2025], fq: [1, 2, 3, 4, 1, 2, 3],
      src: quarterlyEnds.map(() => 'sec'), values: { epsDiluted: [10, 10, 10, 20.1234, 11, 12, 13] },
    },
  });
  if (history.status !== 'ok') throw new Error(history.message);
  const display = renderToStaticMarkup(<ConservativePeCard history={history.data} />);
  expect(display).toContain('成長比例 88.9%，平均 EPS 5.35');
  expect(display).toContain('g1 / g2 / g3：10.0% / 20.0% / 30.0%');
  expect(display).toContain('速度 10.0 個百分點；加速度 0.0 個百分點；下一期年增率 40.0%');
  expect(display).toContain('預估基期 EPS 20.12（2024 年第 4 季，去年同季，2024/09/30）；預估下一期 EPS 28.17；本益比分母 EPS 64.17');
  expect(display).toContain('2024/09/30：20.12');
  expect(display).toContain('2025 年度，最近年度，2025/09/30');
});
