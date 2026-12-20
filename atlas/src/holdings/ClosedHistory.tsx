import { useEffect, useState } from 'react';
import { holdingsContextApi } from './contextApi';
import { formatAmount, type HoldingAccount } from './model';

interface BrokerRow { key:string; symbol:string; currency:string; opened:string|null; closed:string; quantity:string;
  buyAvg:string|null; sellAvg:string; profit:string|null; days:number|null; reliable:boolean }
interface ContractRow { id:string; symbol:string; side:'long'|'short'; leverage:string; quantity:string;
  entryPrice:string; exitPrice:string; realized:string; fees:string|null; funding:string|null;
  openedAt:string; closedAt:string|null; updatedAt:string }
const marketDay=(iso:string) => new Date(iso).toLocaleDateString('sv-SE',{timeZone:'Asia/Taipei'});

export function ClosedHistory({context,scope,accounts}:{
  context:string;scope:string|null;accounts:HoldingAccount[]
}) {
  const eligible=accounts.filter(a=>(!scope||scope===a.id) && (a.kind!=='crypto-exchange'||a.broker==='mexc'));
  const [preferred,setPreferred]=useState('');
  const account=eligible.find(a=>a.id===preferred) ?? eligible[0];
  return <section aria-label="已平倉紀錄"><h3>已平倉紀錄（不限本週）</h3>
    {!account ? <p>此帳戶沒有可查詢的券商成交或 MEXC 合約紀錄。</p> : <>
      {eligible.length>1 && <label>平倉紀錄帳戶<select value={account.id} onChange={e=>setPreferred(e.target.value)}>
        {eligible.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>}
      <ClosedPage key={context+account.id} context={context} account={account}/>
    </>}
  </section>;
}
function ClosedPage({context,account}:{context:string;account:HoldingAccount}) {
  const [cursors,setCursors]=useState<(string|null)[]>([null]),[page,setPage]=useState(0),[retry,setRetry]=useState(0);
  const [result,setResult]=useState<{page:number; broker:BrokerRow[]; contracts:ContractRow[]; next:string|null}|null>(null);
  const [failure,setFailure]=useState(false);
  const after=cursors[page]??null;
  useEffect(()=>{
    let active=true; setResult(null);setFailure(false);
    const fetchPage=async()=>{
      if(account.kind==='crypto-exchange') {
        const data=await holdingsContextApi<{rows:ContractRow[];more:boolean}>(context,'holdings.mexc.closed',{accountId:account.id,page});
        if (!Array.isArray(data?.rows)) throw new Error();
        if(active) setResult({page,broker:[],contracts:data.rows,next:data.more?String(page+1):null});
      } else {
        const data=await holdingsContextApi<{rows:BrokerRow[];next:string|null}>(context,'holdings.historyClosed',{accountId:account.id,after});
        if(!Array.isArray(data?.rows)) throw new Error();
        if(active) setResult({page,broker:data.rows,contracts:[],next:data.next});
      }
    };
    void fetchPage().catch(()=>{if(active)setFailure(true);});
    return ()=>{active=false;};
  },[context,account.id,account.kind,page,after,retry]);
  return <div>
    {failure ? <p role="alert">無法取得平倉紀錄。<button type="button" onClick={()=>setRetry(n=>n+1)}>重試平倉紀錄</button></p>
      : result?.page!==page ? <p role="status">讀取平倉紀錄中…</p> : <>
        {!result.broker.length&&!result.contracts.length && <p>尚無已配對或待核對的平倉成交。</p>}
        <ul>{result.broker.map(r=><li key={r.key}><strong>{r.symbol}</strong> · {r.closed} · {r.quantity} 股
          <br/>{r.buyAvg===null?'買進成本未知':`買進均價 ${formatAmount(r.buyAvg,4)}`} · 賣出均價 {formatAmount(r.sellAvg,4)}
          <br/>損益 {r.profit===null?'待核對':formatAmount(r.profit)+' '+r.currency} · {r.days===null?'持有期間未知':`持有 ${r.days} 天（${r.opened} 起）`}
          {!r.reliable && ' · 庫存變動未能完全核對'}</li>)}
          {result.contracts.map(r=><li key={r.id}><strong>{r.symbol}</strong> · {r.closedAt ? '平倉 '+marketDay(r.closedAt) : '交易所更新 '+marketDay(r.updatedAt)+'（平倉時間待確認）'}
            <br/>{r.side==='long'?'多':'空'} · {r.leverage}× · {r.quantity} 張合約 · 開倉均價 {r.entryPrice} · 平倉均價 {r.exitPrice}
            <br/>已實現 {r.realized} USDT · 手續費 {r.fees??'待核對'} · 資金費 {r.funding??'待核對'} · 開倉 {marketDay(r.openedAt)}</li>)}</ul>
        {(page>0 || result.next!==null) && <div className="holdings-toolbar">
          <button type="button" disabled={page===0} onClick={()=>setPage(n=>n-1)}>上一頁平倉紀錄</button>
          <span>第 {page+1} 頁</span>
          <button type="button" disabled={result.next===null} onClick={()=>{
            setCursors(v=>[...v.slice(0,page+1),result.next]);setPage(n=>n+1);
          }}>下一頁平倉紀錄</button></div>}
      </>}
  </div>;
}

interface WeekContracts {rows:ContractRow[];more:boolean;latestClosedDay:string|null}
export type MexcLatestWeek = {kind:'available';day:string|null}|{kind:'unavailable'};
export function MexcClosedWeek({context,week,accounts,onLatest}:{
  context:string;week:string;accounts:string[];onLatest:(result:MexcLatestWeek)=>void
}) {
  const key=accounts.join(',');
  const [retry,setRetry]=useState(0),[error,setError]=useState(false);
  const [data,setData]=useState<Record<string,{rows:ContractRow[];page:number;more:boolean}>|null>(null);
  const [loading,setLoading]=useState('');
  const request=(accountId:string,page:number)=>holdingsContextApi<WeekContracts>(
    context,'holdings.mexc.closed',{accountId,week,page}
  );
  useEffect(()=>{
    let active=true;setError(false);setData(null);
    void Promise.all(key.split(',').filter(Boolean).map(async id=>{
      const result=await holdingsContextApi<WeekContracts>(context,'holdings.mexc.closed',{accountId:id,week,page:0});
      if(!Array.isArray(result?.rows) || !('latestClosedDay' in result)) throw new Error();
      return [id,result] as const;
    })).then(list=>{
      if(!active) return;
      setData(Object.fromEntries(list.map(([id,r])=>[id,{rows:r.rows,page:0,more:r.more}])));
      const latest=list.map(([,r])=>r.latestClosedDay).filter((d):d is string=>!!d).sort().at(-1);
      onLatest({kind:'available',day:latest??null});
    }).catch(()=>{
      if(!active)return;
      setError(true);
      onLatest({kind:'unavailable'});
    });
    return ()=>{active=false;};
  },[context,key,week,retry,onLatest]);
  if (!key) return null;
  const rows=Object.entries(data??{}).flatMap(([id,v])=>v.rows.map(r=>({id,r})))
    .sort((a,b)=>(b.r.closedAt??'').localeCompare(a.r.closedAt??''));
  return <section aria-label="本週合約平倉"><h3>本週 MEXC 合約平倉</h3>
    {error && <p role="alert">未能讀取本週合約。<button type="button" onClick={()=>setRetry(n=>n+1)}>重試合約回顧</button></p>}
    {data ? <>{rows.length ? <ul>{rows.map(({id,r})=><li key={id+':'+r.id}>{r.symbol} · {r.closedAt&&marketDay(r.closedAt)} · 已實現 {r.realized} USDT</li>)}</ul>
      : <p>本週沒有可核對平倉日期的合約。</p>}
      {Object.entries(data).filter(([,v])=>v.more).map(([id,v])=><button type="button" key={id} disabled={!!loading}
        onClick={()=>{setLoading(id);void request(id,v.page+1).then(r=>{
          if(!Array.isArray(r?.rows)) throw new Error();
          setData(p=>p&&({...p,[id]:{rows:[...v.rows,...r.rows],more:r.more,page:v.page+1}}));
        }).catch(()=>setError(true)).finally(()=>setLoading(''));}}>更多本週合約</button>)}</>:!error&&<p>讀取合約紀錄中…</p>}
  </section>;
}
