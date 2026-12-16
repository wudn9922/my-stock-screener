import { Activity, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { formatAmount } from '../holdings/model';
import { accessState } from '../auth/access';
import { getStorageContextKey, userStorage } from '../auth/storage';
import { getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { marketCalendar } from '../market-data/MarketCalendar';
import { closedMarketDates } from '../market-data/MarketClosures';
import { LIVE_INTERVAL_MS } from '../market-data/LiveQuotes';
import type { BarResult, MarketDataProvider, Quote } from '../market-data/MarketDataProvider';
import { fetchMaRecommendation, recommendedPeriods } from '../report/maRecommendation';
import type { Drawing } from '../drawing/DrawingModel';
import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { boardLotShortfall, defaultPolicy, resolveEntryStop, sizeEntry, strategyLabels, type SizingInput, type Strategy, type TickRule } from './entrySizing';
import { drawingLevels, previousMA, entryCloseReference, entryMaChoices, entryQuoteState, observedStopTouch, type CompletedEntrySession } from './entrySources';
import { useRiskCapital } from './useRiskCapital';
import './entrySimulator.css';

type Inputs = ReturnType<typeof defaultPolicy>;
function saved(market: 'TW' | 'US'): Inputs {
  const defaults = defaultPolicy(market);
  try {
    const data: unknown = JSON.parse(userStorage.getItem('risk-entry-policy:' + market) ?? '{}');
    if (typeof data === 'object' && data) for (const k of Object.keys(defaults) as (keyof Inputs)[]) {
      const value: unknown = (data as Partial<Inputs>)[k];
      if (typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value) && Number(value) <= 100) defaults[k] = value;
    }
  } catch { /* storage not available: retain local defaults */ }
  return defaults;
}

interface Props { symbol: string; provider: MarketDataProvider; daily: BarResult | null; indicators: IndicatorInstance[]; defaultDailyMA: boolean; drawings: Drawing[]; quote: Quote | null; tickRule: TickRule }
export function EntrySimulator(props: Props) {
  // Mount only on first use, then suspend effects while folded without losing the draft.
  const [open, setOpen] = useState<boolean | null>(null);
  const context = useSyncExternalStore(accessState.subscribe, getStorageContextKey);
  return <details className="risk-entry" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>進場模擬計算器</summary>
    {open !== null && <Activity mode={open ? 'visible' : 'hidden'}>
      <EntryForm key={props.symbol + ':' + context} {...props} />
    </Activity>}
  </details>;
}
function EntryForm({ symbol, provider, daily, indicators, defaultDailyMA, drawings, quote, tickRule }: Props) {
  const market = getMarketProfile(symbol), currency = market.currency;
  const [nowMs, setNowMs] = useState(Date.now);
  useEffect(() => {
    const tick = () => setNowMs(Date.now());
    tick();
    const id = window.setInterval(tick, LIVE_INTERVAL_MS);
    document.addEventListener('visibilitychange', tick);
    return () => { window.clearInterval(id); document.removeEventListener('visibilitychange', tick); };
  }, []);
  const [completed, setCompleted] = useState<CompletedEntrySession | null>(null);
  useEffect(() => {
    let active = true;
    void marketCalendar.ensure(nowMs).then(() => {
      if (!active) return;
      const dates = marketCalendar.recentSessions(market.market, sessionDate(nowMs / 1000, market), 4, closedMarketDates(symbol));
      const latest = dates.flatMap(day => {
        const session = marketCalendar.session(market, marketDateTime(day, 720, market) * 1000);
        return session && session.close <= nowMs / 1000 ? [{ day, closesAt: session.close }] : [];
      }).at(-1);
      setCompleted(previous => previous?.day === latest?.day && previous?.closesAt === latest?.closesAt ? previous : latest ?? null);
    });
    return () => { active = false; };
  }, [nowMs, market, symbol]);
  const day = completed?.day ?? null;
  const state = entryQuoteState(symbol, quote, nowMs, completed, daily);
  const closeQuote = state === 'closed' ? entryCloseReference(symbol, quote, nowMs, completed, daily) : null;
  const money = (value: string) => formatAmount(value, currency === 'TWD' ? 0 : 2);
  const quoteLabel = { live: '盤中即時報價', delayed: '延遲報價', stale: '報價過期', closed: '已收盤', unknown: '報價或交易狀態無法確認' }[state];
  const [policy, setPolicy] = useState(() => saved(market.market));
  const [storageWarning, setStorageWarning] = useState(false);
  const context = getStorageContextKey();
  function changePolicy(field: keyof Inputs, value: string) {
    const next = { ...policy, [field]: value }; setPolicy(next);
    if (context !== getStorageContextKey()) return;
    try { userStorage.setItem('risk-entry-policy:' + market.market, JSON.stringify(next)); } catch { setStorageWarning(true); }
  }
  const [strategy, setStrategy] = useState<Strategy>('ma'), [entry, setEntry] = useState(''), [manualStop, setManualStop] = useState('');
  const [capitalKey, setCapitalKey] = useState('manual'), [manualCapital, setManualCapital] = useState('');
  const [riskMode, setRiskMode] = useState<'percent' | 'amount'>('percent'), [amount, setAmount] = useState('');
  const [lot, setLot] = useState<1 | 1000>(market.market === 'TW' ? 1000 : 1);
  const [manualMA, setManualMA] = useState(''), [manualLevel, setManualLevel] = useState('');
  const [maChoice, setMaChoice] = useState(''), [drawingId, setDrawingId] = useState('');
  const [periods, setPeriods] = useState<number[]>([]);
  useEffect(() => {
    const abort = new AbortController();
    void fetchMaRecommendation(symbol, undefined, undefined, abort.signal).then(response => {
      if (!abort.signal.aborted && response.status === 'ok') setPeriods(recommendedPeriods(response.data));
    });
    return () => abort.abort();
  }, [symbol]);
  const maChoices = useMemo(() => entryMaChoices(symbol, indicators, defaultDailyMA, periods), [symbol, indicators, defaultDailyMA, periods]);
  const selected = (maChoices.find(({ indicator }) => indicator.id === maChoice) ?? maChoices[0])?.indicator;
  const levels = drawingLevels(drawings, symbol, strategy);
  const level = levels.find(l => l.id === (drawingId || (levels.length === 1 ? levels[0]?.id : undefined)));
  const needsMa = strategy === 'ma' || strategy === 'boxBreak' || strategy === 'highBreak';
  const [loaded, setLoaded] = useState<BarResult | null>(null);
  useEffect(() => {
    if (daily || !needsMa || !selected || manualMA) return;
    const abort = new AbortController();
    const chart = provider.getBars(symbol, '1D', undefined, abort.signal);
    void chart.then(result => { if (!abort.signal.aborted) setLoaded(result); })
      .catch(() => { if (!abort.signal.aborted) setLoaded(null); });
    return () => abort.abort();
  }, [provider, symbol, daily, market, needsMa, selected, manualMA]);
  const ma = previousMA(symbol, daily ?? loaded, completed, selected, nowMs);
  const stop = resolveEntryStop({ strategy, entry, ma: manualMA || ma, key: manualLevel || level?.price || null, manual: manualStop, distancePct: policy.distancePct, tickRule });
  const touch = observedStopTouch(state, quote, stop.ok ? stop.price : null);
  const { options } = useRiskCapital(currency, true);
  const account = options.find(o => o.key === capitalKey && o.amount !== null);
  const capital = account?.amount ?? manualCapital;
  const sizing: SizingInput | null = stop.ok ? { capital, entry, stop: stop.price, risk: { kind: riskMode, value: riskMode === 'percent' ? policy.riskPct : amount },
    lot, buyPct: policy.buyPct, sellPct: policy.sellPct, shockPct: policy.shockPct } : null;
  const result = sizing && sizeEntry(sizing);
  const shortfall = sizing && result && boardLotShortfall(sizing, result, account ? account.cash : undefined);
  const textInput = (label: string, value: string, onChange: (v: string) => void) =>
    <label>{label}<input inputMode="decimal" autoComplete="off" value={value} onChange={e => onChange(e.target.value)} /></label>;
  return <div className="risk-entry-body">
    <p>{symbol} · {currency}。只做模擬，不會下單或變更持股。</p>
    <div className="risk-entry-fields">
    {options.some(o => o.amount !== null) && <label>總資金來源<select value={account?.key ?? 'manual'} onChange={e => setCapitalKey(e.target.value)}>
      <option value="manual">手動輸入</option>{options.map(o => <option key={o.key} value={o.key} disabled={o.amount === null}>{o.label}</option>)}
    </select></label>}
    {account?.amount != null ? <p>{money(account.amount)} {currency}（已核對現金＋持股按收盤價估值）</p>
      : textInput('總資金（' + currency + '）', manualCapital, setManualCapital)}
    {textInput('預計進場價', entry, setEntry)}
    {closeQuote && day ? <p>已收盤，參考價為 {day.slice(5).replace('-', '/')} 收盤價（{closeQuote.price}）。</p> :
      <p>{quoteLabel}{quote?.symbol === symbol && quote.price > 0 && Number.isFinite(quote.asOf) && quote.asOf > 0 &&
        <> · 參考價 {quote.price}（{new Intl.DateTimeFormat('zh-TW', {dateStyle:'short', timeStyle:'short', hourCycle:'h23', timeZone:'Asia/Taipei'}).format(quote.asOf * 1000)} 台北）</>}。
        {(state === 'stale' || state === 'unknown') && '目前是否可交易或停牌無法確認。'}</p>}
    <label>進場策略<select value={strategy} onChange={e => { setStrategy(e.target.value as Strategy); setDrawingId(''); setManualLevel(''); }}>
      {Object.entries(strategyLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
    {needsMa && <>
      {maChoices.length > 0 && <label>指定日均線<select value={selected?.id ?? ''} onChange={e => setMaChoice(e.target.value)}>
        {maChoices.map(({ indicator: i, source }) => <option key={i.id} value={i.id}>{i.type} {i.period}（{source} · {i.source}）</option>)}</select></label>}
      <p>{ma != null ? day + ' 日 K 已收盤均線：' + ma.toFixed(4) : '無可驗證的前一交易日均線，可手動指定。'}</p>
      {textInput('手動指定前一交易日均線', manualMA, setManualMA)}</>}
    {strategy !== 'ma' && strategy !== 'manual' && <>
      {levels.length > 0 && <label>圖上策略價位<select value={level?.id ?? ''} onChange={e => setDrawingId(e.target.value)}>
        {levels.length > 1 && <option value="">請選擇這次進場的價位</option>}{levels.map(l => <option key={l.id} value={l.id}>{l.label} · {l.price}</option>)}</select></label>}
      {textInput(({boxBottom:'箱型最低價',priorLow:'前低最低價',boxBreak:'箱型上緣',highBreak:'前高價'})[strategy] + '（手動）', manualLevel, setManualLevel)}</>}
    {strategy === 'manual' && textInput('手動停損價', manualStop, setManualStop)}
    <label>風險預算方式<select value={riskMode} onChange={e => setRiskMode(e.target.value as typeof riskMode)}>
      <option value="percent">總資金比例</option><option value="amount">固定金額</option></select></label>
    {riskMode === 'percent' ? textInput('單筆風險（%）', policy.riskPct, v => changePolicy('riskPct', v)) : textInput('固定風險金額', amount, setAmount)}
    {market.market === 'TW' && <label>交易單位<select value={lot} onChange={e => setLot(e.target.value === '1' ? 1 : 1000)}><option value={1000}>整張（1,000 股）</option><option value={1}>以股計，含零股</option></select></label>}
    </div><details><summary>成本與情境設定</summary><div className="risk-entry-fields">
    {textInput('買入成本（%）', policy.buyPct, v => changePolicy('buyPct', v))}
    {textInput('賣出成本（%）', policy.sellPct, v => changePolicy('sellPct', v))}
    {textInput('突破優先用均線的距離（%）', policy.distancePct, v => changePolicy('distancePct', v))}
    {textInput('壓力測試跌幅（%）', policy.shockPct, v => changePolicy('shockPct', v))}
    </div><small>買賣費率為各方整體成本估計，不再另外扣稅。</small></details>
    {storageWarning && <p>偏好暫時無法儲存，此次試算仍可使用。</p>}
    {!stop.ok ? <p>{stop.reason}</p> : <><p>有效停損 {stop.price}（{stop.source === 'ma' ? '均線下方 1.5%' : stop.source === 'manual' ? '手動' : '策略關鍵價'}） · {tickRule === 'tw-stock' ? '依股價級距向下取整' : '未驗證價格級距'}</p>
      {touch && <p>{touch}</p>}</>}
    {result ? <section aria-label="初次進場試算結果" aria-live="polite">
      {shortfall ? <>
        <strong>風險預算不足以買一張</strong>
        <p>一張（1,000 股）最低停損損失 {money(shortfall.minimumLoss)} {currency}（含買賣成本，佔總資金 {formatAmount(shortfall.minimumPct)}%）。</p>
        {shortfall.shares !== '0' ? <p>以風險預算及{account ? '帳戶現金' : '總資金'}估算，改用零股最多可買 {formatAmount(shortfall.shares, 0)} 股。 {!account && <button type="button" onClick={() => setLot(1)}>改用零股</button>}</p>
          : <p>目前風險預算或可用資金不足以買一股。</p>}
      </> : <>
      <strong>可買 {formatAmount(result.shares, 0)} 股</strong>
      <p>停損損失占總資金 {formatAmount(result.stopPct)}% <small>（{money(result.stopLoss)} {currency}）</small></p>
      <p>投入資金 {money(result.invested)} {currency} · 風險預算 {money(result.riskBudget)} {currency}</p>
      {result.exceedsCapital && <p>投入金額超過總資金，實際購買力可能不足；未縮減股數。</p>}
      <small>壓力測試：從進場價下跌 {policy.shockPct}% 可能損失總資金 {formatAmount(result.stressPct)}%（{money(result.stressLoss)} {currency}）。非最大損失保證，不限制股數。</small></>}
    </section> : stop.ok && <p>無法試算：請確認總資金、風險預算及成本設定。</p>}
    <small>參考價不保證可在該價成交。手動價格須與進場價採相同除權息／拆股基準。</small>
  </div>;
}
