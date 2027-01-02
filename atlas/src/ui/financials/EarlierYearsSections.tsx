import { useMemo, useState } from 'react';
import type { EarlierYears, FinancialHistory } from '../../fundamentals/FinancialHistory';
import { METRIC_GROUPS, type MetricId } from '../../fundamentals/financialMetrics';
import type { StatementId } from '../../fundamentals/financialStatements';
import { buildView } from './financialsView';
import { MetricCard } from './MetricCard';
import { StatementTable } from './StatementTable';

const STANDARD_TEXT = { ifrs: '國際會計準則（IFRS）', 'us-gaap': '美國會計準則（US GAAP）' } as const;

function currencyText(code: string): string {
  const name = new Intl.DisplayNames('zh-TW', { type: 'currency', fallback: 'none' }).of(code);
  return name ? `${name}（${code}）` : code;
}

/** 「2014 年（含）以前是美國會計準則（US GAAP），不能和之後的年度直接比較。」 */
export function earlierNote({ changed, standard, history }: EarlierYears, year: number): string {
  const filedIn = history.translatedFrom ?? history.currency;
  const what = [
    changed.includes('standard') && `是${STANDARD_TEXT[standard]}`,
    changed.includes('currency') && `以${currencyText(filedIn)}申報`,
  ].filter(Boolean).join('，並');
  const money = changed.includes('currency') ? (history.translatedFrom ? '；金額已換算成美元' : '；金額照原幣顯示，沒有換算') : '';
  return `${year} 年（含）以前${what}，不能和之後的年度直接比較${money}。`;
}

interface SectionProps {
  mode: string;
  statement?: StatementId;
  onStatement?: (next: StatementId) => void;
}

const GROUP = METRIC_GROUPS[0]!;

function Section({ years, mode, statement, onStatement }: SectionProps & { years: EarlierYears }) {
  const view = useMemo(() => buildView(years.history, 'annual', 'all'), [years]);
  const [metric, setMetric] = useState<MetricId>(() => GROUP.metrics.find((id) => view.metrics[id].latestIndex !== null) ?? GROUP.metrics[0]!);
  const first = view.labels[0]!.fy, last = view.labels.at(-1)!.fy;
  const title = `較早年度 ${first === last ? last : `${first}–${last}`}`;
  return (
    <section className="fin-earlier" aria-label={title} data-testid="fin-earlier">
      <h2>{title}</h2>
      <p className="source-note">{earlierNote(years, last)}</p>
      {mode === 'table' ? (
        <StatementTable history={years.history} view={view} statement={statement} onStatement={onStatement} />
      ) : (
        <MetricCard group={GROUP} history={years.history} view={view} metric={metric} onMetric={setMetric} defaultOpen />
      )}
    </section>
  );
}

/**
 * The years of a foreign issuer before it changed its accounting standard or currency. Each block has its own table and
 * chart, so its growth compares only years of the same kind and no bar stands next to one of another currency.
 */
export function EarlierYearsSections({ history, ...rest }: SectionProps & { history: FinancialHistory }) {
  return history.earlier?.map((years) => <Section key={`${history.symbol}-${years.history.annual.end[0]}`} years={years} {...rest} />) ?? null;
}
