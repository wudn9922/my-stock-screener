import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { accessState } from '../../auth/access';
import type { FinancialHistory } from '../../fundamentals/FinancialHistory';
import { contextOf, eps } from '../../fundamentals/financialMetrics';
import { analystEpsNext, analystEpsRows, loadAnalystEps, type AnalystEps } from '../../report/analystEps';
import { FinancialNote } from './FinancialNote';
import '../chips.css';

const money = (value: number | null) => (value === null ? '—' : value.toFixed(2).replace('-', '−'));
const month = (end: string) => end.slice(0, 7).replace('-', '/');
const percent = (value: number) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(Math.abs(value) < 100 ? 1 : 0)}%`;

/** US only, and only for the owner of the site: the EPS analysts follow, next to their estimate and the filed EPS. */
export function AnalystEpsCard({ history }: { history: FinancialHistory }) {
  const { epoch } = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  if (history.market !== 'US' || history.currency !== 'USD') return null;
  return <OwnerCard key={`${epoch}:${history.symbol}`} history={history} epoch={epoch} />;
}

function OwnerCard({ history, epoch }: { history: FinancialHistory; epoch: number }) {
  const [data, setData] = useState<AnalystEps | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void loadAnalystEps(history.symbol, epoch, controller.signal).then((next) => { if (!controller.signal.aborted) setData(next); });
    return () => controller.abort();
  }, [history.symbol, epoch]);
  const rows = useMemo(() => {
    if (!data) return [];
    const context = contextOf(history, 'quarterly');
    return analystEpsRows(data, history.quarterly.end.map((end, index) => ({ end, eps: eps(context, index).value })));
  }, [data, history]);
  const next = data ? analystEpsNext(data) : [];
  if (!rows.length && !next.length) return null;
  return <article className="card chip-card analyst-eps" aria-label="調整後 EPS 與法人預估">
    <header className="chip-head">
      <h3>調整後 EPS 與法人預估</h3>
      <span className="chip-source">Yahoo · 美元 · 只有你看得到</span>
    </header>
    {rows.length > 0 && <table>
      <thead><tr><th scope="col">季度</th><th scope="col">調整後</th><th scope="col">預估</th><th scope="col">差距</th><th scope="col">GAAP</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.end}>
        <th scope="row">{month(row.end)}</th>
        <td className="analyst-eps-actual">{money(row.actual)}</td>
        <td>{money(row.estimate)}</td>
        <td>{row.surprise === null ? '—' : <span className={`fin-chip ${row.surprise > 0 ? 'up' : row.surprise < 0 ? 'down' : ''}`}>{percent(row.surprise)}</span>}</td>
        <td className="analyst-eps-filed">{money(row.filed)}</td>
      </tr>)}</tbody>
    </table>}
    {next.length > 0 && <dl aria-label="法人預估">{next.map((item) => <div key={item.label}>
      <dt>{item.label}<small>{month(item.end)}</small></dt>
      <dd>{money(item.estimate)}{item.analysts !== null && <small>{item.analysts} 位分析師</small>}</dd>
    </div>)}</dl>}
    <FinancialNote className="chip-def" label="調整後 EPS 是什麼">
      <p>調整後 EPS 排除一次性項目，許多公司也排除員工股票薪酬，沒有統一定義，不同公司不能直接比較。「GAAP」欄是依會計準則申報的財報 EPS；本站的本益比與選股都用它。</p>
    </FinancialNote>
  </article>;
}
