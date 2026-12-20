import { useEffect, useState } from 'react';
import { holdingsContextApi } from './contextApi';
import type { HoldingAccount } from './model';

/** Visible on the account page, not hidden behind the weekly review disclosure. */
export function HistoryCaptureSettings({context,scope,accounts,onChange,onSettings}: {
  context:string;scope:string|null;accounts:HoldingAccount[];
  onChange:(id:string,enabled:boolean)=>void; onSettings:(ids:string[])=>void
}) {
  const [tracking,setTracking]=useState<string[]|null>(null),[fetchError,setFetchError]=useState(false);
  const [saving,setSaving]=useState(false),[saveError,setSaveError]=useState(false),[retry,setRetry]=useState(0);
  const roster=accounts.map(a=>a.id).join(',');
  useEffect(()=>{
    let active=true;setFetchError(false);
    void holdingsContextApi<{tracking:string[];mexc:string[]}>(context,'holdings.historySettings',{accountId:scope})
      .then(s=>{
        if(!Array.isArray(s?.tracking)||!Array.isArray(s?.mexc)) throw new Error();
        if(active){setTracking(s.tracking);onSettings(s.mexc);}
      }).catch(()=>{if(active) setFetchError(true);});
    return ()=>{active=false;};
  },[context,scope,roster,retry,onSettings]);
  async function update(account:HoldingAccount,enabled:boolean) {
    if(!enabled && !confirm(`停止保存「${account.name}」並清除這個帳戶已保存的庫存歷史及成交前後股數？原對帳單成交不會刪除。`))return;
    setSaving(true);setSaveError(false);
    try {
      const s=await holdingsContextApi<{saved:boolean}>(context,'holdings.historyCapture',{accountId:account.id,enabled});
      if(s?.saved!==true)throw new Error();
      setTracking(prev=>enabled?[...new Set([...(prev??[]),account.id])]:(prev??[]).filter(id=>id!==account.id));
      onChange(account.id,enabled);
    } catch {setSaveError(true);} finally {setSaving(false);}
  }
  return <section aria-label="庫存歷史保存設定"><h3>庫存歷史保存設定</h3>
    <p>連結對帳單或 MEXC 後預設保存庫存。可隨時關閉；不會回推連結或開啟之前的庫存。</p>
    {fetchError ? <p role="alert">無法讀取庫存保存設定。<button type="button" onClick={()=>setRetry(n=>n+1)}>重試設定</button></p>
      : tracking===null?<p>讀取庫存設定中…</p>:accounts.filter(a=>!scope||scope===a.id).map(a=>{
        const active=tracking.includes(a.id);
        return <p key={a.id}>{a.name}：{active?'保存中':'尚未啟用'} <button type="button" className="ghost-button" disabled={saving}
          onClick={()=>void update(a,!active)}>{active?'停止並清除庫存歷史':'開始保存庫存歷史'} · {a.name}</button></p>;
      })}
    {saveError&&<p role="alert">未能確認變更，請重新載入後再試。</p>}
  </section>;
}
