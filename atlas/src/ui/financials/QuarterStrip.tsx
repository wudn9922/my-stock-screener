import type { FinancialHistory } from '../../fundamentals/FinancialHistory';
import { formatDateTime } from '../format';
import { epsUnitText, periodSourceText, quarterStrip, type FinancialsView } from './financialsView';
import { FinancialNote } from './FinancialNote';

/**
 * 「當季財報」: the most recent quarter with headline metrics, as one compact row of small cells (period in the head; EPS, revenue, gross
 * margin, net margin), each with its change against the same quarter a year earlier. Actual reported or derived
 * values only: no expectations or estimates, and a missing value stays a dash with its reason on hover.
 * `quarterly` is the quarterly view, whatever period type the rest of the page shows.
 */
export function QuarterStrip({ history, quarterly }: { history: FinancialHistory; quarterly: FinancialsView }) {
  const strip = quarterStrip(quarterly, history.currency);
  const series = history.quarterly;
  const epsDisclosure = strip.index === null ? null : quarterly.metrics.eps.results[strip.index]?.epsDisclosure;
  const periodEnd = strip.index === null ? null
    : (series.src[strip.index] === 'sec' && series.secEnd?.[strip.index]) || series.end[strip.index];
  const bank = history.quality.issues.includes('financial-sector-format');
  // A missing field in one quarter is not structural. Still count a usable margin
  // when it was derived from revenue and cost of revenue rather than a gross-profit row.
  const noGrossProfit = history.quarterly.values.grossProfit.every(value => value === null);
  const grossMarginUnavailable = quarterly.metrics.grossMargin.latestIndex === null && (bank || noGrossProfit);
  const notApplicable = (cell: (typeof strip.cells)[number]) =>
    grossMarginUnavailable && cell.id === 'grossMargin' && cell.value === '—';
  const applicable = strip.cells.filter(cell => !notApplicable(cell));
  const missing = applicable.filter(cell => cell.value === '—');
  return (
    <section className="fin-quarter" aria-labelledby="fin-quarter-title">
      <div className="fin-quarter-head">
        <h2 id="fin-quarter-title">當季財報</h2>
        {strip.period && <span className="fin-quarter-period">{strip.period}</span>}
      </div>
      {strip.index === null ? (
        <p className="fin-empty">{history.quarterly.end.length ? '這檔股票沒有可用的季度主要數字。' : '這檔股票沒有季度財報。'}</p>
      ) : (
        <ul className="fin-quarter-cells">
          {strip.cells.map((cell) => {
            const missing = cell.value === '—';
            const unit = cell.id === 'eps' && !missing && strip.index !== null ? epsUnitText(history, 'quarterly', strip.index) : cell.unit;
            const label = unit && unit !== '%' ? `${cell.label}·${unit}` : cell.label;
            return (
              <li key={cell.id} className="fin-quarter-cell" title={notApplicable(cell) ? '毛利率不適用' : cell.reason ?? undefined}>
                <span className="fin-quarter-label" title={label}>{label}</span>
                <b className={`fin-quarter-value${missing ? ' null' : ''}`}>
                  {cell.value}
                  {!missing && cell.unit === '%' && <small>%</small>}
                </b>
                <span className={`fin-quarter-change ${cell.change.tone}`}>{cell.change.text}</span>
              </li>
            );
          })}
        </ul>
      )}
      {strip.index !== null && (
        <p className="fin-quarter-caption">
          {strip.index < quarterly.labels.length - 1 ? '最新期無主要欄位，顯示最近可用季度；' : ''}
          本季主要欄位可用 {applicable.length - missing.length}/{applicable.length}
          {missing.length > 0 && `；目前缺：${missing.map((cell) => cell.label).join('、')}`}
          {applicable.length < strip.cells.length && (bank ? '；金融業毛利率不適用' : '；毛利率不適用')}
        </p>
      )}
      {strip.index !== null && (
        <FinancialNote className="fin-quarter-caption" label="當季資料來源"><p>
          期末日 {formatDateTime(periodEnd, false)} · 資料來源：{periodSourceText(series, strip.index)}
          {epsDisclosure && (
            <>（稀釋 EPS：{epsDisclosure.source}{epsDisclosure.end
              && `，公告期末 ${formatDateTime(epsDisclosure.end, false)}`}）</>
          )}
        </p></FinancialNote>
      )}
    </section>
  );
}
