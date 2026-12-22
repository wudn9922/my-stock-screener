import { useCallback, useEffect, useRef, useState } from 'react';
import { userStorage } from '../auth/storage';
import { holdingsContextApi } from './contextApi';
import { formatAmount, Money, type HoldingAccount } from './model';

import { closedAccounts, ClosedHistory, MexcClosedWeek, type MexcLatestWeek } from './ClosedHistory';
import { HistoryCaptureSettings } from './HistoryCaptureSettings';
import { TradeReview } from './TradeReview';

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
  const [mutation,setMutation]=useState<{id:string;enabled:boolean;seq:number}>({id:'',enabled:true,seq:0});
  const fallbackAllowed=useRef(true);
  const [brokerOnlyFallback,setBrokerOnlyFallback]=useState(false);
  const currentScope=useRef(scope);
  useEffect(()=>{if(currentScope.current!==scope){currentScope.current=scope;fallbackAllowed.current=true;setSelectedDay(taipeiDay(new Date()));setDraft(null);setBrokerOnlyFallback(false);}},[scope]);
  const autoMove=useCallback((day:string,brokerOnly:boolean)=>{
    if (!fallbackAllowed.current) return;
    fallbackAllowed.current=false;
    if (/^\d{4}-\d\d-\d\d$/.test(day) && day<taipeiDay(new Date())) {
      setSelectedDay(day);setBrokerOnlyFallback(brokerOnly);
    }
  },[]);
  function moveWeek(delta: number) {
    fallbackAllowed.current=false;
    setDraft(null);setBrokerOnlyFallback(false);
    setSelectedDay(day => shift(day, delta));
  }
  const [includeOpen, setIncludeOpen] = useState(() => {
    try { return userStorage.getItem('history:include-open') !== 'off'; } catch { return true; }
  });
  return <section className="holdings-card" aria-label="私人持倉回顧">
    {cloud && <HistoryCaptureSettings key={JSON.stringify([context,scope])} context={context} scope={scope} accounts={accounts}
      onChange={(id,enabled)=>setMutation(m=>({id,enabled,seq:m.seq+1}))}/>}
    <details onToggle={e=>{if(e.target!==e.currentTarget)return;const shown=e.currentTarget.open;setExpanded(shown);
      if(shown){fallbackAllowed.current=true;setSelectedDay(taipeiDay(new Date()));setDraft(null);setBrokerOnlyFallback(false);}
    }}>
    <summary>持倉歷史與每週回顧</summary>
    {!cloud ? <p>此預覽使用私人雲端持股帳本；僅裝置模式不會上傳庫存，也不會留存雲端歷史。</p> : expanded && <>
      <p>週一至週日；成交採券商交易日，庫存變更採台北時間。已平倉的成交逐筆列出，沒有證據的庫存變動不當成交易。</p>
      <div className="holdings-toolbar">
        <button type="button" className="ghost-button" onClick={() => moveWeek(-7)}>上一週</button>
        <strong>{week} ～ {shift(week, 6)}</strong>
        <button type="button" className="ghost-button" disabled={week >= holdingWeek()} onClick={() => moveWeek(7)}>下一週</button>
        <label>查看日期<input type="date" max={latest} value={draft ?? selectedDay} onChange={e => {
          fallbackAllowed.current=false;setBrokerOnlyFallback(false);const day = e.currentTarget.value;
          setDraft(day);
          if (/^\d{4}-\d\d-\d\d$/.test(day) && day <= latest) setSelectedDay(day);
        }} onBlur={() => setDraft(null)} /></label>
      </div>
      {brokerOnlyFallback&&<p role="note">MEXC 合約紀錄暫時無法核對，先顯示有券商紀錄的最近一週。</p>}
      <label><input type="checkbox" checked={includeOpen} onChange={e => {
        setIncludeOpen(e.target.checked);
        try { userStorage.setItem('history:include-open', e.target.checked ? 'on' : 'off'); } catch { /* Optional display preference. */ }
      }} />納入仍持有部位的評論</label>
      <ClosedHistory context={context} scope={scope} accounts={accounts}/>
      <TradeReview key={JSON.stringify(['review',context,scope])} context={context} accounts={closedAccounts(scope,accounts)}/>
      <WeekEntries key={JSON.stringify([context, scope, week])} context={context} scope={scope} week={week} accounts={accounts} includeOpen={includeOpen} mutation={mutation} autoMove={autoMove}/>
      <p className="holdings-muted">成交依私人對帳單，庫存只記錄你開啟保存後的帳戶變更；首次庫存不是買進日。未回補早期庫存，合約平倉另依 MEXC 紀錄列示。不設定自動清除期限；刪除持股帳戶會一併移除其庫存歷史。此回顧不發通知；只有按下「AI 檢討」才會送出匿名統計給 AI。</p>
    </>}
  </details></section>;
}
function WeekEntries({ context, scope, week, accounts, includeOpen, mutation,autoMove }: {
  mutation:{id:string;enabled:boolean;seq:number}; autoMove:(day:string,brokerOnly:boolean)=>void;
  context: string; scope: string | null; week: string; accounts: HoldingAccount[]; includeOpen: boolean;
}) {
  const [cursor, setCursor] = useState<string | null>(null), [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState<Page>({ rows: [], next: null, tracking: [] });
  const [brokerRecent,setBrokerRecent]=useState<string|null|undefined>(undefined);
  const [mexcRead,setMexcRead]=useState<{key:string;result:MexcLatestWeek}>();
  // Disconnection removes credentials, not that owner's stored exchange closures.
  // These reads are database-only and never start an exchange sync.
  const mexcIds=accounts.filter(a=>a.kind==='crypto-exchange' && a.broker==='mexc' && (!scope||scope===a.id)).map(a=>a.id);
  const mexcKey=mexcIds.join(',');
  const mexcRecent=mexcRead?.key===mexcKey ? mexcRead.result : undefined;
  const reportMexc=useCallback((result:MexcLatestWeek)=>setMexcRead({key:mexcKey,result}),[mexcKey]);
  const waitMexc=mexcIds.length>0 && mexcRecent===undefined;
  useEffect(()=>{
    if(waitMexc || brokerRecent===undefined || week!==holdingWeek())return;
    const candidate=[brokerRecent,mexcRecent?.kind==='available'?mexcRecent.day:null].filter((d):d is string=>!!d).sort().at(-1);
    if(candidate && monday(candidate)<week) autoMove(candidate,mexcRecent?.kind==='unavailable');
  },[brokerRecent,mexcRecent,waitMexc,week,autoMove]);
  const cleared=useRef(mutation.seq);
  useEffect(()=>{
    if(cleared.current===mutation.seq)return;
    cleared.current=mutation.seq;
    if(!mutation.enabled) setPage(prior=>({...prior,next:null,
      rows:prior.rows.filter(r=>r.accountId!==mutation.id||r.kind==='trade').map(r=>
        r.accountId===mutation.id&&r.side==='sell'&&r.outcome!=='skipped'?{...r,outcome:'unknown'}:r)}));
    setCursor(null);setAttempt(n=>n+1);
  },[mutation]);
  const [busy, setBusy] = useState(true), [error, setError] = useState(false);
  useEffect(() => {
    let current = true;
    setBusy(true); setError(false);
    void holdingsContextApi<Page>(context, 'holdings.historyWeek', { accountId: scope, week, after: cursor })
      .then(result => {
        if (!Array.isArray(result.rows) || !Array.isArray(result.tracking)) throw new Error();
        if (current) setPage(prior => ({ rows: [...new Map([...(cursor ? prior.rows : []), ...result.rows].map(row => [row.key, row])).values()], next: result.next, tracking: result.tracking }));
        if (current && week===holdingWeek() && !cursor && !result.next && !result.rows.some(r=>r.kind!=='open' || monday(r.day)===week)) {
          void holdingsContextApi<{day:string|null}>(context,'holdings.historyLatest',{accountId:scope})
            .then(recent=>{if(current)setBrokerRecent(recent.day);})
            .catch(()=>{/* Only the suggested week is unavailable. The selected week remains accessible. */});
        }
      }).catch(() => { if (current) setError(true); }).finally(() => { if (current) setBusy(false); });
    return () => { current = false; };
  }, [context, scope, week, cursor, attempt,autoMove]);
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
  return <div>
    {busy && <p role="status">正在讀取私人持倉紀錄…</p>}
    {error && <p role="alert">無法載入本週回顧。<button type="button" className="ghost-button" onClick={() => setAttempt(n => n+1)}>重試讀取回顧</button></p>}
    {mexcIds.length>0&&<MexcClosedWeek key={JSON.stringify([context,scope,week,mexcIds])} context={context} week={week} accounts={mexcIds} onLatest={reportMexc}/>}
    {(page.rows.length > 0 || (!busy && !error)) && <>
      <h3>本週已平倉{page.next ? '（尚有紀錄待載入）' : ''} · {closed.length} 筆</h3>
      {closed.length > 0 && <p>已核對 {new Set(closed.map(r => [r.accountId, r.symbol].join(':'))).size} 個帳戶／標的組合的平倉，賣出淨收{[...cash].map(([ccy, sum]) => ` ${formatAmount(sum.toFixed())} ${ccy}`).join('、')}。不同幣別不相加；本金也在淨收中。</p>}
      {closed.length ? lines(closed) : <p>已讀取的成交沒有可確認的平倉紀錄。</p>}
      {includeOpen && <><h3>截至該週仍持有 · {open.length} 筆</h3>{open.length ? lines(open) : <p>已讀取的資料沒有可確認的持倉。</p>}</>}
      <details><summary>其他成交（含待核對） · {other.length} 筆</summary>{lines(other)}</details>
      <details><summary>庫存變更 · {changes.length} 筆</summary>{lines(changes)}</details>
    </>}
    {page.next && !error && !busy && <button type="button" className="ghost-button" onClick={() => setCursor(page.next)}>載入本週更多紀錄</button>}
  </div>;
}
