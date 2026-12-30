import { useRef, useState } from 'react';
import { toneClass } from '../ui/format';
import { decimalText, formatAmount, holdingDecimal, brokerOpeningCash, validateCashAdjustmentInput, type CashAdjustment, type HoldingAccount } from './model';
import { INCOME_NOTE, sharesCapital, type PrincipalMetrics } from './principal';

const capitalName = (currency: string) => sharesCapital(currency) ? '台股總資金' : '本金';
const returnName = (currency: string) => sharesCapital(currency) ? '總資金報酬率' : '本金報酬率';

function percent(value: string | null) {
  return value === null ? '—' : formatAmount(value) + '%';
}

function OpeningCash({currency,disabled,initialize}: {
  currency:string; disabled:boolean; initialize:(cash:string,id:string)=>Promise<void>
}) {
  const [cash,setCash]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const pending=useRef(false),receipt=useRef<string | null>(null);
  return <form className="holdings-principal-settings" aria-label="券商現金起點" onSubmit={async event=>{
    event.preventDefault();
    if (pending.current) return;
    setError('');
    let amount: string;
    try {amount=brokerOpeningCash(cash.trim());} catch {setError('請輸入券商顯示的現金餘額，可填零或負數。');return;}
    pending.current=true;setBusy(true);receipt.current??=crypto.randomUUID();
    try {await initialize(amount,receipt.current);}
    catch {setError('未能確認設定，請重新載入帳戶後核對。');}
    finally {pending.current=false;setBusy(false);}
  }}>
    <label>輸入券商目前的現金餘額（{currency}，不含持股）<input inputMode="decimal" value={cash} disabled={disabled || busy}
      onChange={event=>{setCash(event.target.value);receipt.current=null;setError('');}} /></label>
    <p className="holdings-muted">只填還沒買股票的錢，持股成本會自動加進{capitalName(currency)}。有還沒交割的成交時，請先扣掉買進、加上賣出的金額。如果手上的數字是現金加持股的總資金，請改填在帳戶設定的「{capitalName(currency)}」。</p>
    <button className="primary-button" disabled={disabled || busy || !cash.trim()}>設定現金起點</button>
    {error && <p role="alert">{error}</p>}
  </form>;
}
/** The confirmed broker cash the current start was taken from, if any. */
const startedFromCash = (account: HoldingAccount) => account.cashAdjustments?.find(item => item.opening && item.at === account.principalSetAt);

/** The amount typed as cash was really the whole Taiwan fund: restart from it, so cash is what the holdings leave. */
function CashWasTotal({ amount, disabled, onConfirm }: { amount: string; disabled: boolean; onConfirm: (total: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState(false);
  return <div className="holdings-toolbar">
    <p className="holdings-muted">你填的現金是 {formatAmount(amount)}，持股成本是另外加上去的。如果這個數字已經包含持股，按一下就會改正，現金會變成總資金減去持股成本。</p>
    <button type="button" className="primary-button" disabled={disabled || busy} onClick={async () => {
      setBusy(true); setError(false);
      try { await onConfirm(amount); } catch { setError(true); } finally { setBusy(false); }
    }}>{formatAmount(amount)} 已包含持股，改成台股總資金</button>
    {error && <p role="alert" className="holdings-error">未能確認修改，請重新載入頁面後核對。</p>}
  </div>;
}

export function PrincipalSummary({ account, metrics, initialize, confirmBoundary, setTotal, disabled=false }: { account: HoldingAccount; metrics: PrincipalMetrics;
  setTotal?:(total:string)=>Promise<void>;
  confirmBoundary?:(tradeId:string,since:string,included:boolean)=>Promise<void>; initialize?:(cash:string,id:string)=>Promise<void>; disabled?:boolean }) {
  const [confirming,setConfirming]=useState(false),[confirmError,setConfirmError]=useState(false);
  const name = capitalName(account.currency), rate = returnName(account.currency);
  const typedCash = sharesCapital(account.currency) ? startedFromCash(account)?.openingCash : undefined;
  const money = (value: string | null) => value === null ? '—' : formatAmount(value) + ' ' + account.currency;
  return (
    <section className="holdings-principal-summary" aria-label="帳戶本金摘要">
      <dl className="portfolio-total-values">
        <div><dt>{rate}</dt><dd className={toneClass(metrics.percent === null ? null : Number(metrics.percent))}>{percent(metrics.percent)}</dd></div>
        <div><dt>帳戶總值</dt><dd>{money(metrics.total)}</dd></div>
        <div><dt>{name}</dt><dd>{money(metrics.principal)}</dd></div>
        <div><dt>現金</dt><dd>{money(metrics.cash)}</dd></div>
        { (metrics.ledgerStatus !== 'unlinked' || metrics.realized !== null) && <div><dt>已實現損益{metrics.ledgerStatus==='unlinked' ? '（手動記錄）' : ''}</dt><dd>{metrics.ledgerStatus==='unlinked' && metrics.realized!==null && Number(metrics.realized)>0 ? '+' : ''}{money(metrics.realized)}</dd></div>}
        <div><dt>持股比重</dt><dd>{percent(metrics.weight)}</dd></div>
      </dl>
      {setTotal && typedCash && Number(typedCash) > 0 && <CashWasTotal amount={typedCash} disabled={disabled} onConfirm={setTotal} />}
      {metrics.belowCost && <p role="note" className="holdings-error">{metrics.ledgerStatus==='unlinked'?`${name}小於持股成本`:'券商現金餘額為負，帳戶總值已反映此金額。'}</p>}
      {metrics.incomplete && <p className="holdings-muted">持股估值尚未完整，暫不計算{rate}。</p>}
      {metrics.sharing > 0 && <p className="holdings-muted">已包含共用這筆資金的其他 {metrics.sharing} 個台股帳戶；那些帳戶的賣出獲利不會自動計入，可在這個帳戶用調整現金補上。</p>}
      {metrics.ledgerStatus==='unlinked' ? <p className="holdings-muted">未連結對帳單；只有確認賣價並完成匯入的賣出損益會自動計入。{rate}依帳戶總值與{name}計算，未連結帳戶依可見現貨估值。</p> : <>
        {metrics.ledgerSince && <p className="holdings-muted">現金帳起算：<time dateTime={metrics.ledgerSince}>{
          new Date(metrics.ledgerSince).toLocaleString('zh-TW',{timeZone:'Asia/Taipei',hour12:false})
        }</time> 台北。{name}＝起算時的現金＋持股成本；之後調整現金時選「存入或提出」會同步增減{name}，選「股息、利息或費用」則算進報酬。只計入起算後已套用的交易；起算當日若只有交易日期，可在下方核對是否已含在起始餘額。</p>}
        {metrics.ledgerStatus==='verified' ? <p className="holdings-muted">{rate}＝（帳戶總值－{name}）÷ {name}。</p>
          : <p className="holdings-muted">{metrics.ledgerStatus==='loading' ? '正在核對對帳單現金帳…'
            : metrics.ledgerStatus==='basis' ? '還沒有券商現金餘額作為起點，因此現金與帳戶總值顯示「—」。' + (metrics.sharing > 0 ? `請在帳戶設定重新儲存一次${name}。` : '輸入一次即可開始記帳。')
            : metrics.ledgerStatus==='waiting-trades' ? '起算後尚無已套用的成交。'
            : metrics.ledgerStatus==='unreconciled' ? '庫存成本、交易順序或起算日待核對，不把手動持股修正視為買賣。'
            : '無法確認對帳單現金帳，暫不提供帳戶總值。'}</p>}
      </>}
      {metrics.pendingOpening?.length && metrics.ledgerSince && confirmBoundary ? <section aria-label="核對起算日成交">
        <h4>核對起算日成交</h4><p>券商沒有提供成交時間。請對照輸入的起始現金，逐筆選擇是否已反映；已包含的金額不重複入帳。</p>
        {metrics.pendingOpening.map(t=><div key={t.id}>{t.tradeDate} · {t.symbol} · {t.side==='buy'?'買入':'賣出'} {t.quantity} · {formatAmount(t.amount)} {t.currency}
          {[true,false].map(included=><button key={String(included)} type="button" className="ghost-button" disabled={disabled||confirming} onClick={async()=>{
            setConfirming(true);setConfirmError(false);
            try {await confirmBoundary(t.id,metrics.ledgerSince!,included);} catch {setConfirmError(true);} finally {setConfirming(false);}
          }}>{included?'已含在起始現金':'尚未計入起始現金'}</button>)}</div>)}
        {confirmError&&<p role="alert">未能確認，請重新載入後核對。</p>}</section>:null}
      {/* Broker cash leaves out what the sharing accounts hold, so shared capital only starts from the total. */}
      {metrics.ledgerStatus==='basis' && !metrics.sharing && initialize && <OpeningCash currency={account.currency} disabled={disabled} initialize={initialize} />}
    </section>
  );
}

export function PrincipalGroupSummary({ currency, metrics }: { currency: string; metrics: PrincipalMetrics }) {
  return (
    <div className="holdings-principal-group" aria-label={currency + ' 本金小計'}>
      {metrics.missingPrincipal ? (
        <p className="holdings-muted">{currency} 成本報酬率 {percent(metrics.costPercent)}；{sharesCapital(currency) ? '還沒填台股總資金，無法計算報酬率。' : '部分帳戶未填本金，無法計算本金合計及本金報酬率。'}</p>
      ) : (
        <>
          <p>{sharesCapital(currency) ? capitalName(currency) : currency + ' 本金合計'} {formatAmount(metrics.principal)} · {returnName(currency)} <span className={toneClass(metrics.percent === null ? null : Number(metrics.percent))}>{percent(metrics.percent)}</span></p>
          {metrics.realized !== null && metrics.ledgerStatus === 'unlinked' && <p>已實現損益（手動記錄） {formatAmount(metrics.realized)} {currency}</p>}
          {metrics.incomplete && <p className="holdings-muted">持股估值尚未完整，暫不計算{returnName(currency)}。</p>}
          <p className="holdings-muted">{metrics.ledgerStatus === 'unlinked' ? `按同幣別帳戶總值與${capitalName(currency)}計算。`
            : '含可核對的已實現與未實現盈虧；沒有足夠資料時不顯示合計報酬率。僅同幣別現貨。'}</p>
        </>
      )}
    </div>
  );
}

export function PrincipalSettings({ account, sharedFrom, alsoSet, linked, exchange, disabled, onSave, onAdjust }: {
  account: HoldingAccount;
  /** Another account already holds the amount this one draws on. */
  sharedFrom?: string;
  /** More than one Taiwan account holds an amount; they are added together. */
  alsoSet?: boolean;
  /** This account keeps a cash ledger, so an adjustment is either capital or part of the return. */
  linked: boolean;
  /** The exchange reports the value itself, so an adjustment only moves the principal. */
  exchange?: boolean;
  disabled: boolean;
  onSave: (value: string | null) => Promise<void>;
  onAdjust: (value: Omit<CashAdjustment,'at'>) => Promise<void>;
}) {
  const name = capitalName(account.currency), short = sharesCapital(account.currency) ? '總資金' : '本金';
  const saved = account.principal === undefined ? '' : decimalText(account.principal);
  const [value, setValue] = useState(saved);
  const [error, setError] = useState('');
  const [amount,setAmount] = useState('');
  const [note,setNote] = useState('');
  const [income,setIncome] = useState(false);
  const [adjustError,setAdjustError] = useState('');
  const adjusting = useRef(false);
  const retry = useRef<Omit<CashAdjustment,'at'> | null>(null);
  const adjust = async () => {
    if (adjusting.current) return;
    adjusting.current=true;
    setAdjustError('');
    try {
      const value = validateCashAdjustmentInput({ id: retry.current?.id ?? crypto.randomUUID(), amount:amount.trim(),
        note: note.trim() && linked && income ? INCOME_NOTE + note.trim() : note });
      retry.current=value;
      try {
        await onAdjust(value);
        setAmount(''); setNote(''); retry.current=null;
      } catch { setAdjustError('無法確認現金調整。請重新載入核對後重試。'); }
    } catch { setAdjustError('請填寫非零的正負金額及備註。備註最多 77 字。'); }
    finally { adjusting.current=false; }
  };
  const save = async (clear = false) => {
    setError('');
    const candidate = clear ? '' : value.trim();
    let principal: string | null = null;
    if (candidate) {
      try { principal = holdingDecimal(candidate); }
      catch { setError(name + '須為大於 0 的十進位金額，最多 15 位整數及 18 位小數。'); return; }
    }
    try { await onSave(principal); if (clear) setValue(''); }
    catch { setError(name + '儲存未完成，請重新載入後重試。'); }
  };
  if (sharedFrom) return <p className="holdings-muted">台股總資金由所有台股帳戶共用，已填在「{sharedFrom}」，這裡不用再填。</p>;
  return (
    <>
    <form className="holdings-principal-settings" aria-label="本金設定" onSubmit={(event) => { event.preventDefault(); void save(); }}>
      <label>
        {name}（{account.currency}，選填）：現金加持股成本，不含目前賺賠{sharesCapital(account.currency) && '；所有台股帳戶共用，填一次就好'}
        <input aria-label={name + '（' + account.currency + '）'} inputMode="decimal" value={value} disabled={disabled}
          onChange={(event) => { setValue(event.target.value); setError(''); }} />
      </label>
      <div className="holdings-toolbar">
        <button type="submit" className="primary-button" disabled={disabled || (value.trim() === saved && !(linked && account.principal && (!account.principalOpening || startedFromCash(account))))}>儲存{short}</button>
        <button type="button" className="ghost-button" disabled={disabled || account.principal === undefined} onClick={() => void save(true)}>清除{short}</button>
      </div>
      {startedFromCash(account) && <p className="holdings-muted">
        已填券商現金，目前以「起算時的現金＋持股成本」作為{name}。在這裡改存新的{name}會重新起算，現金改為{name}減去持股成本。</p>}
      {alsoSet && <p role="note" className="holdings-error">其他台股帳戶也填了總資金，目前會相加。要共用同一筆，請只留一個帳戶，其他的按「清除總資金」。</p>}
      {error && <p role="alert" className="holdings-error">{error}</p>}
    </form>
    {account.principal && <form className="holdings-principal-settings" aria-label="調整現金"
      onSubmit={event=>{event.preventDefault();void adjust();}}>
      <label>現金調整（{account.currency}）
        <input inputMode="decimal" value={amount} disabled={disabled} placeholder="例如 −500 或 500"
          onChange={event=>{setAmount(event.target.value);retry.current=null;setAdjustError('');}} />
      </label>
      {linked && <label>這筆錢是
        <select value={income ? 'income' : 'capital'} disabled={disabled} onChange={event=>{setIncome(event.target.value==='income');retry.current=null;setAdjustError('');}}>
          <option value="capital">存入或提出</option>
          <option value="income">股息、利息或費用</option>
        </select>
      </label>}
      {exchange && <p className="holdings-muted">存入填正數、提出填負數，會加進本金一起算報酬率。手續費和資金費已反映在帳戶總值，不用填。</p>}
      <label>現金調整備註
        <input value={note} maxLength={80 - INCOME_NOTE.length} disabled={disabled}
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
