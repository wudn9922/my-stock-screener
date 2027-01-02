import { userStorage } from '../../auth/storage';
import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { ArrowLeftRight } from 'lucide-react';
import { actualFiscalEnd, type FinancialHistory } from '../../fundamentals/FinancialHistory';
import { CAPEX_YTD_DECLINED, type MetricResult } from '../../fundamentals/financialMetrics';
import { RESTATED_EPS_HELP, type EpsDisplayBasis } from '../../fundamentals/epsBasis';
import { STATEMENT_TABS, statementRows, type StatementId, type StatementRow } from '../../fundamentals/financialStatements';
import type { StatementGaps } from '../../report/statementGaps';
import { formatDateTime } from '../format';
import { FinancialNote } from './FinancialNote';
import {
  addedUpNote,
  changeCellText,
  digitsFor,
  displayValues,
  formatNumber,
  moneyScale,
  periodSourceText,
  q4DifferenceNote,
  quarterSumGaps,
  unitText,
  type FinancialsView,
} from './financialsView';

const YOY_KEY = 'atlas-financials-yoy-v1';
/** Remembered per viewer; the year-over-year line is on by default. */
const readShowYoy = (): boolean => {
  try {
    return userStorage.getItem(YOY_KEY) !== 'hidden';
  } catch {
    return true;
  }
};
const writeShowYoy = (show: boolean) => {
  try {
    userStorage.setItem(YOY_KEY, show ? 'shown' : 'hidden');
  } catch {
    /* Remembering the choice is only a convenience. */
  }
};

/**
 * Three statement tabs (損益表, 資產負債, 現金流), every period of the file, latest period on the left.
 * Each cell shows its value with the year-over-year change in small type underneath (the switch in the
 * card head hides the changes). Lines the source does not carry are labelled 「此資料源未提供」 instead of
 * being estimated.
 */
const adjustedTitle = (result: MetricResult): string | undefined =>
  result.basis === 'restated' || (result.comparable != null && result.comparable !== result.value) ? result.notes.join('；') : undefined;

/** Rows of the file itself: a figure calculated from them would only repeat the same reason. */
const EXPLAINED_ROWS = new Set(['revenue', 'netIncome', 'eps', 'totalAssets', 'equity', 'operatingCashFlow']);

/** The blanks of the table whose reason is known, rows with the same periods and reason together. */
function gapLines(gaps: StatementGaps | null | undefined, rows: readonly StatementRow[], view: FinancialsView): { what: string; why: string }[] {
  const quarterly = view.kind === 'quarterly';
  const ends = view.labels.map((label) => label.end);
  const name = (end: string) => view.labels.find((label) => label.end === end)!.long;
  const lines = (gaps?.holes(view.kind, ends) ?? []).map((hole) => ({ what: `${name(hole.from)} 到 ${name(hole.to)} 之間缺${quarterly ? '季報' : '年報'}`, why: hole.text }));
  if (quarterly && gaps?.frequency) return [{ what: '單季數字', why: gaps.frequency }, ...lines];
  const found = new Map<string, { labels: string[]; periods: string; why: string }>();
  for (const row of rows) {
    if (!EXPLAINED_ROWS.has(row.id) && row.id !== 'capex') continue;
    const periods = new Map<string, string[]>();
    row.results.forEach((result, index) => {
      if (result.value !== null) return;
      const why = result.reason === CAPEX_YTD_DECLINED
        ? CAPEX_YTD_DECLINED
        : gaps?.why(view.kind, result.reason, ends, index);
      if (why) periods.set(why, [...(periods.get(why) ?? []), view.labels[index]!.long]);
    });
    for (const [why, list] of periods) {
      const text = list.length > 3 ? `${list[0]} 到 ${list.at(-1)}，共 ${list.length} ${quarterly ? '季' : '年'}` : list.join('、');
      const entry = found.get(why + text) ?? { labels: [], periods: text, why };
      entry.labels.push(row.label);
      found.set(why + text, entry);
    }
  }
  return [...lines, ...[...found.values()].map(({ labels, periods, why }) => ({ what: `${labels.join('、')}（${periods}）`, why }))];
}

export function StatementTable({ history, filed = history, view, gaps, epsBasis = 'restated', statement: controlledStatement, onStatement }: { history: FinancialHistory; /** The statement in its own currency, when `history` is translated: only filed amounts add up. */ filed?: FinancialHistory; view: FinancialsView; gaps?: StatementGaps | null; epsBasis?: EpsDisplayBasis; statement?: StatementId; onStatement?: (statement: StatementId) => void }) {
  const [localStatement, setLocalStatement] = useState<StatementId>('income');
  const statement = controlledStatement ?? localStatement;
  const [showYoy, setShowYoy] = useState<boolean>(readShowYoy);
  const [hasOverflow, setHasOverflow] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const tableRef = useRef<HTMLTableElement>(null);
  const scrollHintId = useId();
  useEffect(() => {
    const scroller = scrollRef.current;
    const table = tableRef.current;
    if (!scroller || !table) return;
    const measure = () => setHasOverflow(scroller.clientWidth > 0 && scroller.scrollWidth > scroller.clientWidth + 1);
    const observer = new ResizeObserver(measure);
    observer.observe(scroller);
    observer.observe(table);
    measure();
    return () => observer.disconnect();
  }, []);
  const onShowYoy = (next: boolean) => {
    setShowYoy(next);
    writeShowYoy(next);
  };
  const series = history[view.kind];
  const order = series.end.map((_, index) => index).reverse();
  const quarterly = view.kind === 'quarterly';
  const rows = useMemo(() => statementRows(history, view.kind, statement, epsBasis), [history, view.kind, statement, epsBasis]);
  const sumGaps = useMemo(() => quarterSumGaps(filed), [filed]);
  const blanks = useMemo(() => gapLines(gaps, rows, view), [gaps, rows, view]);
  const title = STATEMENT_TABS.find((tab) => tab.id === statement)!.label;
  const periodTitle = (index: number) => (quarterly ? view.labels[index]!.long.replace('FY20', 'FY') : view.labels[index]!.long);

  return (
    <div className="card fin-table-card">
      <div className="fin-statement-bar">
        <div className="fin-tabs fin-statement-tabs" role="group" aria-label="報表">
          {STATEMENT_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              className={tab.id === statement ? 'active' : ''}
              aria-pressed={tab.id === statement}
              onClick={() => {
                if (onStatement) onStatement(tab.id);
                else setLocalStatement(tab.id);
              }}
            >
              {tab.label}
            </button>
          ))}
        </div>
        <button type="button" className="fin-yoy-switch" aria-pressed={showYoy} onClick={() => onShowYoy(!showYoy)}>
          顯示年增率
        </button>
      </div>
      {hasOverflow && <p id={scrollHintId} className="fin-table-scroll-hint">
        <ArrowLeftRight size={16} aria-hidden="true" />
        左右滑動查看其他{quarterly ? '季度' : '年度'}
      </p>}
      <div ref={scrollRef} className="table-scroll fin-table-scroll" role="region" tabIndex={0} aria-label={`${title}數字表，可左右捲動`} aria-describedby={hasOverflow ? scrollHintId : undefined}>
        <table ref={tableRef} className="fin-table">
          <thead>
            <tr>
              <th scope="col" className="fin-sticky">
                {title}
              </th>
              {order.map((index) => (
                <th key={series.end[index]} scope="col">
                  <b>{periodTitle(index)}</b>
                  <small title={actualFiscalEnd(series, index) !== series.end[index] ? 'SEC 申報的實際期末日' : undefined}>
                    {formatDateTime(actualFiscalEnd(series, index), false)}
                  </small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const scale = moneyScale(row.values);
              const shown = displayValues(row.values, row.unit, scale);
              const digits = digitsFor(shown, row.unit);
              return (
                <tr key={row.id} className={row.absent ? 'fin-absent-row' : undefined}>
                  <th scope="row" className="fin-sticky">
                    <span className="fin-row-name" title={row.label.startsWith('還原') || row.label === '公告 EPS' ? RESTATED_EPS_HELP : undefined}>{row.label}</span>
                    <small>
                      {unitText(row.unit, history.currency, scale)}
                      {row.derived ? ' · 部分推算' : ''}
                    </small>
                    {row.note && <FinancialNote className="fin-row-note" label="欄位說明"><p>{row.note}</p></FinancialNote>}
                  </th>
                  {order.map((index) => {
                    const result = row.results[index]!;
                    const value = shown[index] ?? null;
                    const epsField = series.values.epsDiluted[index] != null ? 'epsDiluted' : 'epsBasic';
                    const grade = row.unit === 'eps' && value !== null ? series.epsQuality?.[index]?.[epsField] : undefined;
                    const derived = result.basis === 'derived' && value !== null;
                    const classes = [value !== null && value < 0 ? 'negative' : '', derived ? 'derived' : ''].filter(Boolean).join(' ');
                    const change = changeCellText(row.changes[index] ?? null);
                    return (
                      <td
                        key={series.end[index]}
                        className={classes || undefined}
                        title={value === null ? (gaps?.why(view.kind, result.reason, series.end, index) ?? result.reason) : derived ? `推算：${result.formula}${result.doubtful ? `。${result.notes.join('；')}` : ''}` : adjustedTitle(result)}
                      >
                        <span className="fin-cell-value">
                          {value === null ? '—' : formatNumber(value, digits)}
                          {(grade === 'B' || grade === 'C' || grade === 'D') && (
                            <span className="fin-eps-grade" title="低信心，不計入本益比河流與成長率">{grade}</span>
                          )}
                        </span>
                        {result.doubtful && value !== null && <span className="fin-eps-doubt">可能不準</span>}
                        {showYoy && (
                          <span className={`fin-cell-yoy ${change.tone}`} title={row.changes[index]?.reason ?? undefined}>
                            {change.text}
                          </span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
            <tr className="fin-source-row">
              <th scope="row" className="fin-sticky">
                來源
              </th>
              {order.map((index) => (
                <td key={series.end[index]} className={series.src[index]}>
                  {periodSourceText(series, index)}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
      {blanks.length > 0 && (
        <FinancialNote className="source-note fin-table-note fin-gap-note" label={`為什麼有空白（${blanks.length} 項）`}>
          {blanks.map(({ what, why }) => <p key={what + why}>{what}：{why}。</p>)}
        </FinancialNote>
      )}
      {sumGaps.length > 0 && (
        <FinancialNote className="source-note fin-table-note" label={`四季加總和全年不同（${sumGaps.length} 年）`}>
          <p>全年採公司最新申報的數字。常見原因是公司後來重編、出售事業或改變列法，當年各季卻沒有重新公布；不代表少了一季。{history.translatedFrom && `金額為原幣（${history.translatedFrom}）。`}</p>
          {sumGaps.map(({ year, text }) => <p key={year}>{year}：{text}。</p>)}
        </FinancialNote>
      )}
      <FinancialNote className="source-note fin-table-note" label="數字表說明"><p>
        數字表顯示所有已取得期別。最新期在最左側，向右捲動看較早期別。資本支出、股利、庫藏股以正數表示流出。「—」為無資料或不適用，滑鼠移上或長按可看原因。每格下方的小字為年增率（同期比較：季度對去年同季；年度對前一年），可用右上角「顯示年增率」關閉。{addedUpNote(history, view.kind)}{q4DifferenceNote(history, view.kind)}
      </p></FinancialNote>
    </div>
  );
}
