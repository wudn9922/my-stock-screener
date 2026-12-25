import { useEffect, useState } from 'react';
import { z } from 'zod';
import { reportUrl } from '../../report/loadReport';

const period = z.string().regex(/^201[12]Q[1-4]$/);
const amount = z.number().finite().nullable();
const numbers = z.object({ revenue: amount, netIncome: amount, epsBasic: amount });
const filed = numbers.extend({
  scope: z.enum(['individual', 'consolidated-parent']),
  revenueLabel: z.string().nullable(), incomeLabel: z.string().nullable(),
});
const archive = z.object({
  version: z.literal(1), symbol: z.string(), basis: z.literal('ROC_GAAP'), currency: z.literal('TWD'),
  filedYtd: z.record(period, filed), providerQuarter: z.record(period, numbers),
});
type Archive = z.infer<typeof archive>;
export function eligibleLegacySymbol(symbol: string, name: string | null): boolean {
  return /^[1-9]\d{3}\.TW(?:O)?$/.test(symbol) && !/(?:^F[-－]|KY|[-－]DR|存託憑證)/i.test(name ?? '');
}
export function parseLegacyIncome(data: unknown, symbol: string): Archive | null {
  const a = archive.safeParse(data);
  return a.success && a.data.symbol === symbol && Object.keys(a.data.filedYtd).length > 0
    && Object.keys(a.data.providerQuarter).every(k => k in a.data.filedYtd) ? a.data : null;
}

const locale = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 2 });
const value = (n: number | null, divisor = 1) => n === null ? '—' : locale.format(n / divisor);
const scope = (x: z.infer<typeof filed>) => x.scope === 'consolidated-parent' ? '合併／歸屬母公司' : '個別／本期損益';

export function TwLegacyIncomeTable({ data }: { data: Archive }) {
  const keys = Object.keys(data.filedYtd).sort().reverse();
  const code = data.symbol.split('.')[0]!;
  const fm = new URL('https://api.finmindtrade.com/api/v4/data');
  fm.search = new URLSearchParams({dataset: 'TaiwanStockFinancialStatements', data_id: code,
    start_date: '2011-01-01', end_date: '2012-12-31'}).toString();
  return <>
    <p className="source-note">舊制 ROC GAAP，單獨展示；不與 IFRS 混算成長率、平均或本益比。金額為新台幣百萬元，基本 EPS 為元。金控的「營收」欄是淨收益。</p>
    <div className="table-scroll fin-table-scroll" role="region" aria-label="舊制財報數字表，可左右捲動" tabIndex={0}><table className="fin-table">
      <thead><tr><th>期間／來源</th><th>報表範圍</th><th>營收／淨收益</th><th>淨利</th><th>基本 EPS</th></tr></thead>
      <tbody>{keys.flatMap(k => {
        const m = data.filedYtd[k]!, s = data.providerQuarter[k];
        const quarter = k.slice(-1), y = k.slice(0, 4);
        const row = (title: string, n: z.infer<typeof numbers>, key: string) =>
          <tr key={key}><th scope="row">{title}</th><td>{scope(m)}</td><td>{value(n.revenue, 1e6)}</td>
            <td>{value(n.netIncome, 1e6)}</td><td>{value(n.epsBasic)}</td></tr>;
        return [row(quarter === '4' ? y + ' 全年・MOPS' : k + ' 年初累計・MOPS', m, k),
          ...(s ? [row(k + ' 單季・FinMind', s, k + '-q')] : [])];
      })}</tbody>
    </table></div>
    <p className="source-note">
      <a href="https://mopsov.twse.com.tw/mops/web/t51sb08" target="_blank" rel="noreferrer">觀測站原表</a>（民國 100、101 年）
      {' · '}<a href={fm.href} target="_blank" rel="noreferrer">FinMind 單季資料</a>。單季與年度分開列；未核實的單季不顯示，沒有用淨利與股數推算 EPS。
    </p>
  </>;
}

/** Read-only and only fetched when opened; never passed to FinancialHistory or any derived metric. */
export function TwLegacyIncome({ symbol }: { symbol: string }) {
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<Archive | 'absent' | 'error' | null>(null);
  useEffect(() => {
    if (!open || state !== null) return;
    const abort = new AbortController();
    const url = new URL('tw-legacy-income/' + encodeURIComponent(symbol) + '.json', reportUrl());
    void fetch(url, { signal: abort.signal }).then(async response => {
      if (response.status === 404) return 'absent' as const;
      if (!response.ok) throw Error('archive');
      return parseLegacyIncome(await response.json(), symbol) ?? 'error' as const;
    }).then(v => { if (!abort.signal.aborted) setState(v); },
      () => { if (!abort.signal.aborted) setState('error'); });
    return () => abort.abort();
  }, [symbol, open, state]);
  return <details className="fin-earlier" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>較早財報：2011–2012（ROC GAAP）</summary>
    {open && (state === 'absent' ? <p>尚無可核實的舊制財報。</p> : state === 'error' ? <p>目前無法讀取舊制財報。<button type="button" className="ghost-button" onClick={() => setState(null)}>重新載入</button></p>
      : state ? <TwLegacyIncomeTable data={state} /> : <p role="status">載入舊制財報中…</p>)}
  </details>;
}
