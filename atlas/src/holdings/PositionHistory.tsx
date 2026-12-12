import { useEffect, useState } from 'react';
import { userStorage } from '../auth/storage';
import { holdingsContextApi } from './contextApi';
import { formatAmount, Money, type HoldingAccount } from './model';

interface Row {
  key: string; kind: 'trade' | 'observation' | 'open'; accountId: string; day: string; at?: string; symbol: string;
  currency: string; quantity: string; averageCost?: string | null; amount?: string; baseline?: boolean;
  side?: 'buy' | 'sell'; outcome?: 'closed' | 'closed-inventory' | 'partial' | 'skipped' | 'buy' | 'unknown';
}
interface Page { rows: Row[]; next: string | null; tracking: string[] }
const shift = (day: string, delta: number) => new Date(Date.parse(day) + delta * 86400000).toISOString().slice(0, 10);
const taipeiDay = (now: Date) => now.toLocaleDateString('sv-SE', { timeZone: 'Asia/Taipei' });
const monday = (day: string) => shift(day, -(new Date(day).getUTCDay() + 6) % 7);
export function holdingWeek(now = new Date()) {
  return monday(taipeiDay(now));
}
const quantity = (n: string) => new Money(n).toFixed();
function historyLine(row: Row) {
  const q = quantity(row.quantity);
  if (row.kind === 'open') return `最近觀察 ${q} 單位，${row.averageCost && new Money(row.averageCost).gt(0) ? `平均成本 ${quantity(row.averageCost)} ${row.currency}` : '成本待核對'}。`;
  if (row.kind === 'observation') return q === '0' ? '庫存不再列有此部位；單憑庫存變動不能判定是賣出。'
    : `${row.baseline ? '首次記錄庫存' : '庫存更新為'} ${q} 單位，${row.averageCost && new Money(row.averageCost).gt(0) ? `平均成本 ${quantity(row.averageCost)} ${row.currency}` : '成本待核對'}。`;
  const cash = row.amount == null ? '' : `，${row.side === 'sell' ? '淨收' : '含費支出'} ${formatAmount(row.amount)} ${row.currency}`;
  const trade = `${row.side === 'sell' ? '賣出' : '買入'} ${q} 單位${cash}。`;
  switch (row.outcome) {
    case 'closed': return `這筆成交後帳上部位歸零。${trade}淨收不是整段持倉的獲利。`;
    case 'closed-inventory': return `連續兩天的券商庫存與當日唯一賣出相符，收盤已無此部位。${trade}淨收不是整段持倉的獲利。`;
    case 'partial': return `部分減碼，成交後仍有庫存。${trade}`;
    case 'skipped': return `${trade}這筆對帳單未套用，不判定平倉。`;
    case 'buy': return trade;
    default: return `${trade}缺少可核對的庫存或成交順序，不判定平倉。`;
  }
}

export function PositionHistory({ context, scope, accounts, cloud }: {
  context: string; scope: string | null; accounts: HoldingAccount[]; cloud: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const [selectedDay, setSelectedDay] = useState(() => taipeiDay(new Date()));
  const [draft, setDraft] = useState<string | null>(null);
  const week = monday(selectedDay), latest = shift(holdingWeek(), 6);
  function moveWeek(delta: number) {
    setDraft(null);
    setSelectedDay(day => shift(day, delta));
  }
  const [includeOpen, setIncludeOpen] = useState(() => {
    try { return userStorage.getItem('history:include-open') !== 'off'; } catch { return true; }
  });
  return <details className="holdings-card" onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>持倉歷史與每週回顧</summary>
    {!cloud ? <p>此預覽使用私人雲端持股帳本；僅裝置模式不會上傳庫存，也不會留存雲端歷史。</p> : expanded && <>
      <p>週一至週日；成交採券商交易日，庫存變更採台北時間。已平倉的成交逐筆列出，沒有證據的庫存變動不當成交易。</p>
      <div className="holdings-toolbar">
        <button type="button" className="ghost-button" onClick={() => moveWeek(-7)}>上一週</button>
        <strong>{week} ～ {shift(week, 6)}</strong>
        <button type="button" className="ghost-button" disabled={week >= holdingWeek()} onClick={() => moveWeek(7)}>下一週</button>
        <label>查看日期<input type="date" max={latest} value={draft ?? selectedDay} onChange={e => {
          const day = e.currentTarget.value;
          setDraft(day);
          if (/^\d{4}-\d\d-\d\d$/.test(day) && day <= latest) setSelectedDay(day);
        }} onBlur={() => setDraft(null)} /></label>
      </div>
      <label><input type="checkbox" checked={includeOpen} onChange={e => {
        setIncludeOpen(e.target.checked);
        try { userStorage.setItem('history:include-open', e.target.checked ? 'on' : 'off'); } catch { /* Optional display preference. */ }
      }} />納入仍持有部位的評論</label>
      <WeekEntries key={JSON.stringify([context, scope, week])} context={context} scope={scope} week={week} accounts={accounts} includeOpen={includeOpen} />
      <p className="holdings-muted">成交依私人對帳單，庫存只記錄你開啟保存後的帳戶變更；首次庫存不是買進日。未回補早期庫存，未涵蓋合約部位。不設定自動清除期限；刪除持股帳戶會一併移除其庫存歷史。此回顧不傳送個資給 AI，也不發通知。</p>
    </>}
  </details>;
}
function WeekEntries({ context, scope, week, accounts, includeOpen }: {
  context: string; scope: string | null; week: string; accounts: HoldingAccount[]; includeOpen: boolean;
}) {
  const [cursor, setCursor] = useState<string | null>(null), [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState<Page>({ rows: [], next: null, tracking: [] });
  const [saving, setSaving] = useState(false), [saveError, setSaveError] = useState(false);
  const [busy, setBusy] = useState(true), [error, setError] = useState(false);
  useEffect(() => {
    let current = true;
    setBusy(true); setError(false);
    void holdingsContextApi<Page>(context, 'holdings.historyWeek', { accountId: scope, week, after: cursor })
      .then(result => {
        if (!Array.isArray(result.rows) || !Array.isArray(result.tracking)) throw new Error();
        if (current) setPage(prior => ({ rows: [...new Map([...(cursor ? prior.rows : []), ...result.rows].map(row => [row.key, row])).values()], next: result.next, tracking: result.tracking }));
      }).catch(() => { if (current) setError(true); }).finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [context, scope, week, cursor, attempt]);
  const setCapture = async (account: HoldingAccount, enabled: boolean) => {
    if (!enabled && !confirm(`停止保存「${account.name}」並清除這個帳戶已保存的庫存歷史及成交前後股數？原對帳單成交不會刪除。`)) return;
    setSaving(true); setSaveError(false);
    try {
      const result = await holdingsContextApi<{ saved: boolean }>(context, 'holdings.historyCapture', {accountId:account.id,enabled});
      if (result?.saved !== true) throw new Error();
      // Do not wait for a second request to hide deleted observations. Statement
      // trades remain, but a sale may no longer have evidence of its outcome.
      if (!enabled) setPage(prior => ({
        tracking: prior.tracking.filter(id => id !== account.id),
        next: null,
        rows: prior.rows.filter(row => row.accountId !== account.id || row.kind === 'trade')
          .map(row => row.accountId === account.id && row.side === 'sell' && row.outcome !== 'skipped'
            ? { ...row, outcome: 'unknown' as const } : row),
      }));
      setCursor(null); setAttempt(n => n+1);
    } catch { setSaveError(true); }
    finally { setSaving(false); }
  };
  const isClosed = (r: Row) => r.kind === 'trade' && (r.outcome === 'closed' || r.outcome === 'closed-inventory');
  const closed = page.rows.filter(isClosed);
  const open = page.rows.filter(r => r.kind === 'open');
  const other = page.rows.filter(r => r.kind === 'trade' && !isClosed(r));
  const changes = page.rows.filter(r => r.kind === 'observation');
  const cash = new Map<string, InstanceType<typeof Money>>();
  for (const row of closed) if (row.amount != null) {
    cash.set(row.currency, (cash.get(row.currency) ?? new Money(0)).plus(row.amount));
  }
  const tradeCounts = new Map<string, number>();
  for (const r of page.rows) if (r.kind === 'trade' && ['closed','closed-inventory','partial','buy'].includes(r.outcome ?? '')) {
    const key = JSON.stringify([r.accountId, r.symbol, r.side]);
    tradeCounts.set(key, (tradeCounts.get(key) ?? 0) + 1);
  }
  const fills = (r: Row, side: string) => tradeCounts.get(JSON.stringify([r.accountId, r.symbol, side])) ?? 0;
  const lines = (rows: Row[]) => <ul>{rows.map(row => <li key={row.key}>
    <strong>{row.symbol}</strong> · {accounts.find(a => a.id === row.accountId)?.name} · {row.day}{row.at &&
      <time dateTime={row.at}> {new Date(row.at).toLocaleTimeString('zh-TW', {hour12:false,timeZone:'Asia/Taipei'})} 台北</time>}<br />{historyLine(row)}
    {row.kind === 'open' && !page.next && <span>本週可核對的成交：買進 {fills(row, 'buy')} 筆、賣出 {fills(row, 'sell')} 筆。</span>}
  </li>)}</ul>;
  return <div aria-label="私人持倉回顧" role="region">
    {!busy && !error && <details><summary>庫存歷史保存設定</summary>
      <p>預設不保存。啟用時只為你選定的帳戶建立今天的庫存起點，再保存之後的變動；原有對帳單不受影響。</p>
      {accounts.filter(a => !scope || a.id===scope).map(a => {
        const active=page.tracking.includes(a.id);
        return <p key={a.id}>{a.name}：{active ? '保存中' : '尚未啟用'} <button type="button" className="ghost-button" disabled={saving}
          onClick={() => void setCapture(a,!active)}>{active ? '停止並清除庫存歷史' : '開始保存庫存歷史'} · {a.name}</button></p>;
      })}
      {saveError && <p role="alert">未能確認變更，請重新載入後再試。</p>}
    </details>}
    {busy && <p role="status">正在讀取私人持倉紀錄…</p>}
    {error && <p role="alert">無法載入本週回顧。<button type="button" className="ghost-button" onClick={() => setAttempt(n => n+1)}>重試讀取回顧</button></p>}
    {(page.rows.length > 0 || (!busy && !error)) && <>
      <h3>本週已平倉{page.next ? '（尚有紀錄待載入）' : ''} · {closed.length} 筆</h3>
      {closed.length > 0 && <p>已核對 {new Set(closed.map(r => [r.accountId, r.symbol].join(':'))).size} 個帳戶／標的組合的平倉，賣出淨收{[...cash].map(([ccy, sum]) => ` ${formatAmount(sum.toFixed())} ${ccy}`).join('、')}。不同幣別不相加；本金也在淨收中。</p>}
      {closed.length ? lines(closed) : <p>已讀取的成交沒有可確認的平倉紀錄。</p>}
      {includeOpen && <><h3>截至該週仍持有 · {open.length} 筆</h3>{open.length ? lines(open) : <p>已讀取的資料沒有可確認的持倉。</p>}</>}
      <details><summary>其他成交（含待核對） · {other.length} 筆</summary>{lines(other)}</details>
      <details><summary>庫存變更 · {changes.length} 筆</summary>{lines(changes)}</details>
    </>}
    {page.next && !error && !busy && <button type="button" className="ghost-button" disabled={saving} onClick={() => setCursor(page.next)}>載入本週更多紀錄</button>}
  </div>;
}
