import { useRef, useState } from 'react';
import { toneClass } from '../ui/format';
import { formatAmount, holdingDecimal, validateCashAdjustmentInput, type CashAdjustment, type HoldingAccount } from './model';
import type { PrincipalMetrics } from './principal';

function percent(value: string | null) {
  return value === null ? '—' : formatAmount(value) + '%';
}

export function PrincipalSummary({ account, metrics }: { account: HoldingAccount; metrics: PrincipalMetrics }) {
  const money = (value: string | null) => value === null ? '—' : formatAmount(value) + ' ' + account.currency;
  return (
    <section className="holdings-principal-summary" aria-label="帳戶本金摘要">
      <dl className="portfolio-total-values">
        <div><dt>本金</dt><dd>{money(metrics.principal)}</dd></div>
        <div><dt>現金</dt><dd>{money(metrics.cash)}</dd></div>
        <div><dt>帳戶總值</dt><dd>{money(metrics.total)}</dd></div>
        {metrics.ledgerStatus !== 'unlinked' && <div><dt>已實現損益</dt><dd>{money(metrics.realized)}</dd></div>}
        <div><dt>本金報酬率</dt><dd className={toneClass(metrics.percent === null ? null : Number(metrics.percent))}>{percent(metrics.percent)}</dd></div>
        <div><dt>持股比重</dt><dd>{percent(metrics.weight)}</dd></div>
      </dl>
      {metrics.belowCost && <p role="note" className="holdings-error">本金小於持股成本</p>}
      {metrics.incomplete && <p className="holdings-muted">持股估值尚未完整，暫不計算本金報酬率。</p>}
      {metrics.ledgerStatus==='unlinked' ? <p className="holdings-muted">未連結對帳單，賣出獲利不會計入，可用調整現金補上。本金報酬率只含未實現盈虧；依可見現貨持股計算，不含合約權益。</p> : <>
        {metrics.ledgerSince && <p className="holdings-muted">現金帳起算：<time dateTime={metrics.ledgerSince}>{
          new Date(metrics.ledgerSince).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',hour12:false})
        }</time> 台北{!account.principalSetAt ? '（舊帳戶採固定起算點）' : ''}。只計入起算後已套用的交易；起算當日無法分辨先後的成交不納入。</p>}
        {metrics.ledgerStatus==='verified' ? <p className="holdings-muted">本金報酬率含已實現與未實現盈虧；現金更正不當作獲利。尚無可核對的股利入帳，不含合約權益。</p>
          : <p className="holdings-muted">{metrics.ledgerStatus==='loading' ? '正在核對對帳單現金帳…'
            : metrics.ledgerStatus==='basis' ? '未取得可核對的期初成本，暫不提供現金帳總值。'
            : metrics.ledgerStatus==='waiting-trades' ? '還沒有可核對的起算後成交，暫不提供已實現盈虧或帳戶資金來源。'
            : metrics.ledgerStatus==='unreconciled' ? '庫存成本、交易順序或起算日待核對，不把手動持股修正視為買賣。'
            : '無法確認對帳單現金帳，暫不提供帳戶總值。'}</p>}
      </>}
    </section>
  );
}

export function PrincipalGroupSummary({ currency, metrics }: { currency: string; metrics: PrincipalMetrics }) {
  return (
    <div className="holdings-principal-group" aria-label={currency + ' 本金小計'}>
      {metrics.missingPrincipal ? (
        <p className="holdings-muted">{currency} 成本報酬率 {percent(metrics.costPercent)}；部分帳戶未填本金，無法計算本金合計及本金報酬率。</p>
      ) : (
        <>
          <p>{currency} 本金合計 {formatAmount(metrics.principal)} · 本金報酬率 <span className={toneClass(metrics.percent === null ? null : Number(metrics.percent))}>{percent(metrics.percent)}</span></p>
          {metrics.incomplete && <p className="holdings-muted">持股估值尚未完整，暫不計算本金報酬率。</p>}
          <p className="holdings-muted">{metrics.ledgerStatus === 'unlinked' ? '本金報酬率只含未實現盈虧；僅同幣別現貨。'
            : '含可核對的已實現與未實現盈虧；沒有足夠資料時不顯示合計報酬率。僅同幣別現貨。'}</p>
        </>
      )}
    </div>
  );
}

export function PrincipalSettings({ account, disabled, onSave, onAdjust }: {
  account: HoldingAccount;
  disabled: boolean;
  onSave: (value: string | null) => Promise<void>;
  onAdjust: (value: Omit<CashAdjustment,'at'>) => Promise<void>;
}) {
  const [value, setValue] = useState(account.principal ?? '');
  const [error, setError] = useState('');
  const [amount,setAmount] = useState('');
  const [note,setNote] = useState('');
  const [adjustError,setAdjustError] = useState('');
  const adjusting = useRef(false);
  const retry = useRef<Omit<CashAdjustment,'at'> | null>(null);
  const adjust = async () => {
    if (adjusting.current) return;
    adjusting.current=true;
    setAdjustError('');
    try {
      const value = validateCashAdjustmentInput({ id: retry.current?.id ?? crypto.randomUUID(), amount:amount.trim(), note });
      retry.current=value;
      try {
        await onAdjust(value);
        setAmount(''); setNote(''); retry.current=null;
      } catch { setAdjustError('無法確認現金調整。請重新載入核對後重試。'); }
    } catch { setAdjustError('請填寫非零的正負金額及備註。備註最多 80 字。'); }
    finally { adjusting.current=false; }
  };
  const save = async (clear = false) => {
    setError('');
    const candidate = clear ? '' : value.trim();
    let principal: string | null = null;
    if (candidate) {
      try { principal = holdingDecimal(candidate); }
      catch { setError('本金須為大於 0 的十進位金額，最多 15 位整數及 18 位小數。'); return; }
    }
    try { await onSave(principal); if (clear) setValue(''); }
    catch { setError('本金儲存未完成，請重新載入後重試。'); }
  };
  return (
    <>
    <form className="holdings-principal-settings" aria-label="本金設定" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <label>
        本金（{account.currency}，選填）
        <input aria-label={'本金（' + account.currency + '）'} inputMode="decimal" value={value} disabled={disabled}
          onChange={(event) => { setValue(event.target.value); setError(''); }} />
      </label>
      <div className="holdings-toolbar">
        <button type="submit" className="primary-button" disabled={disabled || value.trim() === (account.principal ?? '')}>儲存本金</button>
        <button type="button" className="ghost-button" disabled={disabled || account.principal === undefined} onClick={() => void save(true)}>清除本金</button>
      </div>
      {error && <p role="alert" className="holdings-error">{error}</p>}
    </form>
    {account.principal && <form className="holdings-principal-settings" aria-label="調整現金"
      onSubmit={event=>{event.preventDefault();void adjust();}}>
      <label>現金調整（{account.currency}）
        <input inputMode="decimal" value={amount} disabled={disabled} placeholder="例如 −500 或 500"
          onChange={event=>{setAmount(event.target.value);retry.current=null;setAdjustError('');}} />
      </label>
      <label>現金調整備註
        <input value={note} maxLength={80} disabled={disabled}
          onChange={event=>{setNote(event.target.value);retry.current=null;setAdjustError('');}} />
      </label>
      <div className="holdings-toolbar">
        <button type="submit" className="ghost-button" disabled={disabled || !amount.trim() || !note.trim()}>調整現金</button>
      </div>
      {adjustError && <p role="alert" className="holdings-error">{adjustError}</p>}
    </form>}
    </>
  );
}
