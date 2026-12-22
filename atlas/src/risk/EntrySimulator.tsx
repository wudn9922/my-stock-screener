import { Activity, useEffect, useLayoutEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { defaultMovingAverage } from '../app/defaultMovingAverage';
import { formatAmount } from '../holdings/model';
import { accessState } from '../auth/access';
import { getStorageContextKey } from '../auth/storage';
import { getMarketProfile, marketDateTime, sessionDate } from '../market-data/MarketProfile';
import { marketCalendar } from '../market-data/MarketCalendar';
import { closedMarketDates } from '../market-data/MarketClosures';
import { LIVE_INTERVAL_MS } from '../market-data/LiveQuotes';
import type { BarResult, MarketDataProvider, Quote } from '../market-data/MarketDataProvider';
import { fetchMaRecommendation, recommendedPeriods } from '../report/maRecommendation';
import type { Drawing } from '../drawing/DrawingModel';
import type { IndicatorInstance } from '../indicators/IndicatorRegistry';
import { autoStop, stopLevels, type AutoStop } from './autoStop';
import { EntryPlanCard, priceText } from './EntryPlanCard';
import { defaultPolicy, planEntry, positive, resolveEntryStop, strategyLabels, twoRPrice, type Strategy, type TickRule } from './entrySizing';
import { completedDailyBars, drawingLevels, entryMaChoices, entryQuoteState, entryReference, lastMovingAverage, nearestLevelBelow, observedStopTouch, type CompletedEntrySession } from './entrySources';
import { MANUAL_CAPITAL, pickCapital, usable } from './riskCapital';
import { saveCapitalSource, saveManualCapital, savePolicy, savedCapitalSource, savedManualCapital, savedPolicy, type RiskPolicy } from './riskPreferences';
import { useRiskCapital } from './useRiskCapital';
import './entrySimulator.css';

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
  // A quote can arrive between clock ticks; without this it would look like a future print.
  useLayoutEffect(() => setNowMs(Date.now()), [quote]);

  // Inputs. null / 'auto' / '' = the automatic value, so a quote tick never overwrites an edit.
  const context = getStorageContextKey();
  const [policy, setPolicy] = useState(() => savedPolicy(market.market));
  const [source, setSource] = useState(() => savedCapitalSource(market.market));
  const [manualCapital, setManualCapital] = useState(() => savedManualCapital(market.market));
  const [entryDraft, setEntryDraft] = useState<string | null>(null);
  const [strategy, setStrategy] = useState<Strategy | 'auto'>('auto'), [manualStop, setManualStop] = useState('');
  const [manualMA, setManualMA] = useState(''), [manualLevel, setManualLevel] = useState('');
  const [maChoice, setMaChoice] = useState(''), [drawingId, setDrawingId] = useState('');
  const [riskMode, setRiskMode] = useState<'percent' | 'amount'>('percent'), [amount, setAmount] = useState('');
  const [preferLots, setPreferLots] = useState(true);
  const [storageWarning, setStorageWarning] = useState(false);
  const remember = (saved: boolean) => { if (!saved) setStorageWarning(true); };
  const changePolicy = (field: keyof RiskPolicy, value: string) => {
    const next = { ...policy, [field]: value };
    setPolicy(next); remember(savePolicy(context, market.market, next));
  };
  const changeSource = (key: string | null) => { setSource(key); remember(saveCapitalSource(context, market.market, key)); };
  const changeManualCapital = (value: string) => { setManualCapital(value); remember(saveManualCapital(context, market.market, value)); };
  const changeStrategy = (next: Strategy | 'auto') => { setStrategy(next); setDrawingId(''); setManualLevel(''); };
  const defaults = defaultPolicy(market.market);
  const edited = entryDraft !== null || strategy !== 'auto' || !!manualMA || !!maChoice || riskMode !== 'percent' || !preferLots || source !== null
    || (Object.keys(defaults) as (keyof RiskPolicy)[]).some(k => policy[k] !== defaults[k]);
  const reset = () => {
    setEntryDraft(null); changeStrategy('auto'); setManualStop(''); setManualMA(''); setMaChoice(''); setRiskMode('percent'); setAmount(''); setPreferLots(true);
    setPolicy(defaults); remember(savePolicy(context, market.market, null)); changeSource(null);
  };

  // Daily bars: the open daily chart when there is one, otherwise loaded here.
  const [loaded, setLoaded] = useState<BarResult | 'failed' | null>(null);
  const completedDay = completed?.day;
  useEffect(() => {
    if (daily) return;
    const abort = new AbortController();
    provider.getBars(symbol, '1D', undefined, abort.signal)
      .then(result => { if (!abort.signal.aborted) setLoaded(result); })
      .catch(() => { if (!abort.signal.aborted) setLoaded(previous => previous ?? 'failed'); });
    return () => abort.abort();
  }, [provider, symbol, daily, completedDay]);
  const barResult = daily ?? (loaded === 'failed' ? null : loaded);
  const available = useMemo(() => completedDailyBars(symbol, barResult, completed, nowMs), [symbol, barResult, completed, nowMs]);
  const history = available?.tooOld ? null : available;
  const shortDay = (value: string) => value.slice(5).replace('-', '/');
  const barsLoading = !barResult && loaded !== 'failed';

  const noBars = available ? `日 K 只到 ${available.day.replaceAll('-', '/')}，資料太舊` : '沒有可用的日 K';

  const reference = entryReference(symbol, quote, nowMs, completed, barResult, history);
  const entry = entryDraft ?? reference?.price ?? '';
  const entryPrice = positive(entry)?.toNumber() ?? 0;
  const entryNote = entryDraft !== null ? '自己輸入' : !reference ? '' : reference.day ? `${shortDay(reference.day)} ${reference.label}`
    : `${reference.label}（${new Intl.DateTimeFormat('zh-TW', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'Asia/Taipei' }).format(reference.asOf! * 1000)} 台北）`;

  const [periods, setPeriods] = useState<number[]>([]);
  useEffect(() => {
    const abort = new AbortController();
    void fetchMaRecommendation(symbol, undefined, undefined, abort.signal).then(response => {
      if (!abort.signal.aborted && response.status === 'ok') setPeriods(recommendedPeriods(response.data));
    });
    return () => abort.abort();
  }, [symbol]);
  const maChoices = useMemo(() => entryMaChoices(symbol, indicators, defaultDailyMA, periods), [symbol, indicators, defaultDailyMA, periods]);
  const selectedMA = (maChoices.find(({ indicator }) => indicator.id === maChoice) ?? maChoices[0])?.indicator ?? defaultMovingAverage(symbol, '1D');
  const maValue = positive(manualMA)?.toNumber() ?? (history && lastMovingAverage(history.bars, selectedMA));
  const maLabel = manualMA ? '自訂均線' : `${selectedMA.type} ${selectedMA.period}`;

  // Stop: the automatic rule, or the one the user picked.
  const drawnFor = (rule: Strategy) => nearestLevelBelow(drawingLevels(drawings, symbol, rule), entryPrice);
  const automatic: AutoStop = history ? autoStop(history.bars, {
    entry, tickRule, distancePct: policy.distancePct, ma: maValue ? { value: maValue, label: maLabel } : null,
    drawn: { breakout: drawnFor('boxBreak'), swingLow: drawnFor('priorLow'), boxBottom: drawnFor('boxBottom') },
  }) : { ok: false, reason: barsLoading ? '讀取日 K 中…' : `${noBars}，請自己輸入停損價。` };
  const levels = strategy === 'auto' ? [] : drawingLevels(drawings, symbol, strategy);
  const computed = history && stopLevels(history.bars, entryPrice);
  const computedLevel = !computed ? null : strategy === 'boxBottom' ? computed.boxBottom : strategy === 'priorLow' ? computed.swingLow
    : strategy === 'boxBreak' || strategy === 'highBreak' ? computed.breakout : null;
  const level = levels.find(l => l.id === (drawingId || (levels.length === 1 ? levels[0]!.id : undefined)))?.price ?? computedLevel;
  const picked = strategy === 'auto' ? null
    : resolveEntryStop({ strategy, entry, ma: maValue, key: manualLevel || level, manual: manualStop, distancePct: policy.distancePct, tickRule });
  const stopPrice = picked ? picked.ok ? picked.price : null : automatic.ok ? automatic.price : null;
  const stopNote = picked?.ok ? picked.source === 'manual' ? '自己輸入' : picked.source === 'ma' ? `${maLabel} 下方 1.5%` : strategyLabels[strategy as Strategy]
    : automatic.ok ? automatic.reason : '';
  const stop = stopPrice === null ? null : { price: stopPrice, note: stopNote, distancePct: positive(entry)!.minus(stopPrice).div(entry).times(100).toString() };
  const stopProblem = picked ? picked.ok ? '' : picked.reason : automatic.ok ? '' : automatic.reason;
  const touch = observedStopTouch(entryQuoteState(symbol, quote, nowMs, completed, barResult), quote, stopPrice);

  // Capital.
  const accounts = useRiskCapital(market.market, true);
  const pick = accounts.loading && source !== MANUAL_CAPITAL ? { kind: 'loading' as const } : pickCapital(accounts.options, source);
  const account = pick.kind === 'account' ? pick.option : null;
  const capital = account ? { amount: account.amount!, note: `${account.name} · ${account.status === 'verified' ? '已核對' : '估算'}（${account.note}）` }
    : pick.kind === 'manual' && positive(manualCapital) ? { amount: manualCapital.trim(), note: '自己輸入' } : null;
  const plan = capital && stop ? planEntry({
    capital: capital.amount, cash: account?.cash ?? null, entry, stop: stop.price, preferLots: market.market === 'TW' && preferLots,
    risk: { kind: riskMode, value: riskMode === 'percent' ? policy.riskPct : amount }, buyPct: policy.buyPct, sellPct: policy.sellPct, shockPct: policy.shockPct,
  }) : null;

  const field = (label: string, value: string, onChange: (v: string) => void, placeholder?: string) =>
    <label>{label}<input inputMode="decimal" autoComplete="off" value={value} placeholder={placeholder} onChange={e => onChange(e.target.value)} /></label>;
  const usesMA = strategy === 'auto' || strategy === 'ma' || strategy === 'boxBreak' || strategy === 'highBreak';
  return <div className="risk-entry-body">
    {accounts.error && <p>{accounts.error}</p>}
    {pick.kind !== 'loading' && pick.skipped.map(o => <p key={o.key}>{o.name}：{o.note}</p>)}
    {pick.kind === 'manual' && <div className="risk-entry-fields">{field(`總資金（${currency}）`, manualCapital, changeManualCapital, '輸入一次，下次會記住')}</div>}
    <EntryPlanCard currency={currency} capital={capital} capitalLoading={pick.kind === 'loading'} entry={positive(entry) ? { price: entry.trim(), note: entryNote } : null}
      entryProblem={entryDraft !== null ? '請輸入有效的進場價。' : barsLoading ? '讀取報價中…' : `沒有可用的報價，${noBars}，請自己輸入。`}
      stop={stop} stopProblem={positive(entry) ? stopProblem : ''} plan={plan} cash={account?.cash ?? null} target={stop && twoRPrice(entry, stop.price, tickRule)} />
    {capital && stop && !plan && <p>無法試算，請檢查風險與成本設定。</p>}
    {touch && <p>{touch}</p>}
    {edited && <button type="button" className="ghost-button" onClick={reset}>全部回到自動值</button>}
    <details><summary>調整條件</summary><div className="risk-entry-fields">
      {accounts.options.length > 0 && <label>總資金來源<select value={account?.key ?? MANUAL_CAPITAL} onChange={e => changeSource(e.target.value)}>
        {accounts.options.map(o => <option key={o.key} value={o.key} disabled={!usable(o)}>{o.name}{usable(o) ? '' : o.status === 'loading' ? '（讀取中）' : '（無法使用）'}</option>)}
        <option value={MANUAL_CAPITAL}>自己輸入</option></select></label>}
      {field('進場價', entry, setEntryDraft)}
      {field('停損價', strategy === 'manual' ? manualStop : stop ? priceText(stop.price).replaceAll(',', '') : '', v => { setStrategy('manual'); setManualStop(v); })}
      <label>停損方式<select value={strategy} onChange={e => {
        const next = e.target.value as Strategy | 'auto';
        if (next === 'manual' && stop) setManualStop(stop.price);
        changeStrategy(next);
      }}>
        <option value="auto">自動選擇</option>{Object.entries(strategyLabels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
      {usesMA && <>
        {maChoices.length > 0 && <label>日均線<select value={selectedMA.id} onChange={e => setMaChoice(e.target.value)}>
          {maChoices.map(({ indicator: i, source: from }) => <option key={i.id} value={i.id}>{i.type} {i.period}（{from}）</option>)}</select></label>}
        {field('均線價位', manualMA, setManualMA, maValue && !manualMA ? `自動：${priceText(maValue)}` : '')}</>}
      {strategy !== 'auto' && strategy !== 'ma' && strategy !== 'manual' && <>
        {levels.length > 1 && <label>圖上價位<select value={drawingId} onChange={e => setDrawingId(e.target.value)}>
          <option value="">自動計算</option>{levels.map(l => <option key={l.id} value={l.id}>{l.label} · {priceText(l.price)}</option>)}</select></label>}
        {field({ boxBottom: '箱底價位', priorLow: '前低價位', boxBreak: '箱頂價位', highBreak: '前高價位' }[strategy], manualLevel, setManualLevel, level ? `自動：${priceText(level)}` : '')}</>}
      <label>風險算法<select value={riskMode} onChange={e => setRiskMode(e.target.value as typeof riskMode)}>
        <option value="percent">總資金比例</option><option value="amount">固定金額</option></select></label>
      {riskMode === 'percent' ? field('單筆風險（%）', policy.riskPct, v => changePolicy('riskPct', v)) : field(`單筆最多虧（${currency}）`, amount, setAmount)}
      {market.market === 'TW' && <label>交易單位<select value={preferLots ? 'lot' : 'share'} onChange={e => setPreferLots(e.target.value === 'lot')}>
        <option value="lot">整張優先，不足改零股</option><option value="share">以股計算</option></select></label>}
      {field('買入成本（%）', policy.buyPct, v => changePolicy('buyPct', v))}
      {field('賣出成本（%）', policy.sellPct, v => changePolicy('sellPct', v))}
      {field('均線停損最遠（%）', policy.distancePct, v => changePolicy('distancePct', v))}
      {field('壓力測試跌幅（%）', policy.shockPct, v => changePolicy('shockPct', v))}
    </div>
    {plan && plan.shares !== '0' && <p>若從進場價跌 {policy.shockPct}%，約虧 {formatAmount(plan.stressLoss, currency === 'TWD' ? 0 : 2)} {currency}（{formatAmount(plan.stressPct)}%）。</p>}
    </details>
    {storageWarning && <p>設定暫時無法儲存，這次試算仍可使用。</p>}
    <small>{history && `日 K 到 ${shortDay(history.day)}。`}只做試算，不會下單；實際成交價可能不同。</small>
  </div>;
}
