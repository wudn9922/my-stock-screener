import { actualFiscalEnd, type FinancialHistory } from '../../fundamentals/FinancialHistory';
import { formatDateTime } from '../format';
import { addedUpNote, epsUnitText, periodSourceText, headlineQuarter, q4DifferenceCaption, type FinancialsView } from './financialsView';
import { FinancialNote } from './FinancialNote';
import type { StatementGaps } from '../../report/statementGaps';

/**
 * 「當季財報」: the most recent quarter with headline metrics, as one compact row of small cells (period in the head; EPS, revenue, gross
 * margin, net margin), each with its change against the same quarter a year earlier. Actual reported or derived
 * values only: no expectations or estimates, and a missing value stays a dash with its reason on hover.
 * `quarterly` is the quarterly view, whatever period type the rest of the page shows.
 */
export function QuarterStrip({ history, quarterly, gaps }: { history: FinancialHistory; quarterly: FinancialsView; gaps?: StatementGaps | null }) {
  const { latest, strip, bank, grossMarginUnavailable } = headlineQuarter(history, quarterly);
  const series = history.quarterly;
  const epsDisclosure = strip.index === null ? null : quarterly.metrics.eps.results[strip.index]?.epsDisclosure;
  const periodEnd = strip.index === null ? null : actualFiscalEnd(series, strip.index);
  const addedNote = strip.index === null ? null : addedUpNote(history, 'quarterly', strip.index);
  const differenceNote = strip.index === null ? null : q4DifferenceCaption(history, strip.index);
  const notApplicable = (cell: (typeof strip.cells)[number]) =>
    grossMarginUnavailable && cell.id === 'grossMargin' && cell.value === '—';
  const applicable = strip.cells.filter(cell => !notApplicable(cell));
  const missing = applicable.filter(cell => cell.value === '—');
  const reasons = gaps?.frequency ? [] : [...new Set(missing.flatMap((cell) => cell.why ?? []))];
  return (
    <section className="fin-quarter" aria-labelledby="fin-quarter-title">
      <div className="fin-quarter-head">
        <h2 id="fin-quarter-title">當季財報</h2>
        {strip.period && <span className="fin-quarter-period">{strip.period} · 變動較去年同季</span>}
      </div>
      {strip.index === null ? (
        <p className="fin-empty">{gaps?.frequency ? `${gaps.frequency}。` : history.quarterly.end.length ? '這檔股票沒有可用的季度主要數字。' : '這檔股票沒有季度財報。'}</p>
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
      {strip.index !== null && gaps?.frequency && <p className="fin-quarter-caption">{gaps.frequency}。</p>}
      {strip.index !== null && (missing.length > 0 || strip.index < quarterly.labels.length - 1 || applicable.length < strip.cells.length || addedNote || differenceNote) && (
        <p className="fin-quarter-caption">
          {strip.index !== latest.index && latest.index !== null
            ? `${latest.period} 僅有 EPS ${latest.cells[0]!.value}，改列最近完整季度 ${strip.period}；`
            : strip.index < quarterly.labels.length - 1 ? '最新期無主要欄位，顯示最近可用季度；' : ''}
          {missing.length > 0 && `本季缺 ${missing.length} 個欄位（${missing.map((cell) => cell.label).join('、')}）。`}
          {reasons.length > 0 && `${reasons.join('；')}。`}
          {applicable.length < strip.cells.length && (bank ? '金融業毛利率不適用。' : '毛利率不適用。')}
          {addedNote}
          {differenceNote}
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
