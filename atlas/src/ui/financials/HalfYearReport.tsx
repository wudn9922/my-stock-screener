import { useMemo, useState } from 'react';
import type { FinancialHistory } from '../../fundamentals/FinancialHistory';
import type { HalfReport, HalfRow } from '../../fundamentals/halfYears';
import { STATEMENT_TABS, type StatementId } from '../../fundamentals/financialStatements';
import { formatDateTime } from '../format';
import { BarChart } from './BarChart';
import { FinancialNote } from './FinancialNote';
import { FoldCard } from './FoldCard';
import { changeCellText, digitsFor, displayValues, formatExact, formatNumber, formatValue, moneyScale, stripChangeText, unitText, yoyText } from './financialsView';

const EPS_NOTE = '每股數字是公司申報的原值（每股普通股），沒有換算成 ADR，不能直接和年度的每 ADR 金額或股價相比。';
const DERIVED_NOTE = '標「推算」的下半年數字＝公司申報的全年減上半年；兩者定義對不上的年份留白，每股盈餘不推算。';
const STRIP_ROWS = ['eps', 'revenue', 'operatingIncome', 'netIncome'] as const;
const CHARTS = [
  { title: '成長', rows: ['revenue', 'eps', 'netIncome'] },
  { title: '獲利能力', rows: ['operatingIncome', 'grossProfit', 'pretaxIncome'] },
  { title: '現金流', rows: ['operatingCashFlow', 'fcf', 'capex'] },
  { title: '財務體質', rows: ['equity', 'totalAssets', 'totalDebt', 'cash'] },
] as const;

const allRows = (report: HalfReport) => [...report.rows.income, ...report.rows.balance, ...report.rows.cashflow];
const rowUnit = (row: HalfRow, currency: string, scale = moneyScale(row.values)) =>
  `${unitText(row.unit, currency, scale)}${row.unit === 'eps' ? '／普通股' : ''}`;

/** 「最近半年報」 in place of 「當季財報」, for an issuer that reports twice a year. */
export function HalfYearStrip({ history, report }: { history: FinancialHistory; report: HalfReport }) {
  const period = report.periods[report.latest]!;
  const cells = STRIP_ROWS.flatMap((id) => allRows(report).filter((row) => row.id === id));
  const derived = cells.some((row) => row.derived[report.latest]);
  return (
    <section className="fin-quarter" aria-labelledby="fin-half-title">
      <div className="fin-quarter-head">
        <h2 id="fin-half-title">最近半年報</h2>
        <span className="fin-quarter-period">{period.long} · 變動較去年同期</span>
      </div>
      <ul className="fin-quarter-cells" style={{ gridTemplateColumns: `repeat(${cells.length}, minmax(0, 1fr))` }}>
        {cells.map((row) => {
          const value = row.values[report.latest]!, scale = moneyScale([value]), change = stripChangeText(row.changes[report.latest]!);
          const label = `${row.label.replace('稀釋 ', '')}${value === null ? '' : `·${rowUnit(row, history.currency, scale)}`}`;
          return (
            <li key={row.id} className="fin-quarter-cell">
              <span className="fin-quarter-label" title={label}>{label}</span>
              <b className={`fin-quarter-value${value === null ? ' null' : ''}`}>{formatValue(value, row.unit, scale)}</b>
              <span className={`fin-quarter-change ${change.tone}`}>{change.text}</span>
            </li>
          );
        })}
      </ul>
      <p className="fin-quarter-caption">這家公司每半年公布一次財報，沒有單季數字。{derived && '下半年金額為推算：全年減上半年。'}期末日 {formatDateTime(period.end, false)} · 資料來源：SEC</p>
    </section>
  );
}

function HalfChart({ history, report, title, ids, defaultOpen }: { history: FinancialHistory; report: HalfReport; title: string; ids: readonly string[]; defaultOpen: boolean }) {
  const rows = useMemo(() => ids.flatMap((id) => allRows(report).filter((row) => row.id === id)), [report, ids]);
  const [chosen, setChosen] = useState<string | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const row = rows.find((item) => item.id === chosen) ?? rows[0];
  // A half without this line (EPS is not printed for most second halves) leaves no empty slot in the chart.
  const shownAt = useMemo(() => (row ? row.values.flatMap((value, index) => (value === null ? [] : [index])) : []), [row]);
  if (!row) return null;
  const values = shownAt.map((index) => row.values[index]!);
  const scale = moneyScale(values), shown = displayValues(values, row.unit, scale) as number[], digits = digitsFor(shown, row.unit);
  const unit = rowUnit(row, history.currency, scale);
  const growth = shownAt.map((index) => row.changes[index]!.value);
  const at = picked !== null && shownAt.includes(picked) ? picked : shownAt.at(-1)!;
  const period = report.periods[at]!, value = row.values[at]!, change = yoyText(row.changes[at]!, row.unit);
  const summary = `${row.label} ${formatNumber(shown.at(-1)!, digits)}${unit}（${report.periods[shownAt.at(-1)!]!.long}）`;
  return (
    <FoldCard className="fin-card" title={title} summary={summary} defaultOpen={defaultOpen} dataAttributes={{ 'data-half-group': title }}>
      <div className="fin-tabs" role="group" aria-label={`${title}指標`}>
        {rows.map((item) => (
          <button key={item.id} type="button" className={item === row ? 'active' : ''} aria-pressed={item === row} onClick={() => { setChosen(item.id); setPicked(null); }}>
            {item.label}
          </button>
        ))}
      </div>
      <div className="fin-metric">
        <div className="fin-headline">
          <b className="fin-big">{formatValue(value, row.unit, scale)}</b>
          <span className="fin-big-unit">{unit}</span>
          <span className="fin-period">{period.long}</span>
        </div>
        <div className="fin-chips">
          <span className={`fin-chip ${change.tone}`}>{change.text}</span>
          {row.derived[at] && <span className="fin-chip basis">推算</span>}
        </div>
        <p className="fin-chart-title">半年{row.label}（{unit}）</p>
        <BarChart
          key={row.id}
          values={shown}
          texts={shown.map((item) => formatNumber(item, digits))}
          axis={shownAt.map((index) => ({ main: report.periods[index]!.half === 1 ? '上半' : '下半', sub: `FY${String(report.periods[index]!.fy).slice(2)}` }))}
          ariaLabels={shownAt.map((index, i) => `${report.periods[index]!.long} ${row.label} ${formatNumber(shown[i]!, digits)} ${unit}${row.derived[index] ? '（推算）' : ''}，${yoyText(row.changes[index]!, row.unit).text}`)}
          labelMode="extremes"
          selected={shownAt.indexOf(at)}
          onSelect={(index) => setPicked(shownAt[index]!)}
          title={`半年${row.label}直條圖`}
          overlay={growth.some((item) => item !== null) ? { values: growth, label: `${row.label}年增率`, cap: 300 } : undefined}
          initialVisibleCount={10}
          periodLabels={shownAt.map((index) => report.periods[index]!.long)}
          periodUnit="期"
        />
        <div className="fin-detail" aria-live="polite">
          <div className="fin-detail-head"><b>{period.long}</b><span>期末 {formatDateTime(period.end, false)}</span><span className="fin-source sec">{row.derived[at] ? 'SEC 全年減上半年' : 'SEC'}</span></div>
          {row.unit === 'money' && <div className="fin-detail-value"><small>= {formatExact(value, row.unit)} {history.currency}</small></div>}
        </div>
      </div>
      {row.unit === 'eps' && <FinancialNote className="fin-card-note" label="財報口徑說明"><p>{EPS_NOTE}</p></FinancialNote>}
    </FoldCard>
  );
}

function HalfTable({ history, report, statement, onStatement }: { history: FinancialHistory; report: HalfReport; statement: StatementId; onStatement: (next: StatementId) => void }) {
  const rows = report.rows[statement], title = STATEMENT_TABS.find((tab) => tab.id === statement)!.label;
  const order = report.periods.flatMap((_, index) => (rows.some((row) => row.values[index] !== null) ? [index] : [])).reverse();
  return (
    <div className="card fin-table-card">
      <div className="fin-statement-bar">
        <div className="fin-tabs fin-statement-tabs" role="group" aria-label="報表">
          {STATEMENT_TABS.map((tab) => (
            <button key={tab.id} type="button" className={tab.id === statement ? 'active' : ''} aria-pressed={tab.id === statement} onClick={() => onStatement(tab.id)}>{tab.label}</button>
          ))}
        </div>
      </div>
      {rows.length === 0 ? <p className="fin-empty">半年報沒有收錄這張報表。</p> : (
        <div className="table-scroll fin-table-scroll" role="region" tabIndex={0} aria-label={`半年${title}數字表，可左右捲動`}>
          <table className="fin-table">
            <thead><tr>
              <th scope="col" className="fin-sticky">{title}</th>
              {order.map((index) => <th key={report.periods[index]!.end} scope="col"><b>{report.periods[index]!.long}</b><small>{formatDateTime(report.periods[index]!.end, false)}{rows.some((row) => row.derived[index]) && ' · 推算'}</small></th>)}
            </tr></thead>
            <tbody>{rows.map((row) => {
              const scale = moneyScale(row.values), shown = displayValues(row.values, row.unit, scale), digits = digitsFor(shown, row.unit);
              return (
                <tr key={row.id}>
                  <th scope="row" className="fin-sticky"><span className="fin-row-name">{row.label}</span><small>{rowUnit(row, history.currency, scale)}</small></th>
                  {order.map((index) => {
                    const value = shown[index]!, change = changeCellText(row.changes[index]!);
                    return (
                      <td key={report.periods[index]!.end} className={[value !== null && value < 0 ? 'negative' : '', row.derived[index] ? 'derived' : ''].filter(Boolean).join(' ') || undefined} title={value === null ? '這一期的申報沒有單獨列出' : row.derived[index] ? '推算：全年減上半年' : undefined}>
                        <span className="fin-cell-value">{value === null ? '—' : formatNumber(value, digits)}</span>
                        <span className={`fin-cell-yoy ${change.tone}`}>{change.text}</span>
                      </td>
                    );
                  })}
                </tr>
              );
            })}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** The statements of an issuer that reports twice a year: same cards and table as the quarters, never mixed with them. */
export function HalfYearReport({ history, report, mode, statement, onStatement }: { history: FinancialHistory; report: HalfReport; mode: string; statement?: StatementId; onStatement?: (next: StatementId) => void }) {
  const [local, setLocal] = useState<StatementId>('income');
  const derived = allRows(report).some((row) => row.derived.includes(true));
  return (
    <section aria-label="半年報" data-testid="fin-half-year">
      {mode === 'table'
        ? <HalfTable history={history} report={report} statement={statement ?? local} onStatement={onStatement ?? setLocal} />
        : CHARTS.map(({ title, rows }, index) => <HalfChart key={title} history={history} report={report} title={title} ids={rows} defaultOpen={index < 2} />)}
      <p className="source-note">
        年增率和去年同一個半年相比。{derived && DERIVED_NOTE}{report.rows.income.some((row) => row.unit === 'eps') && EPS_NOTE}
      </p>
    </section>
  );
}
