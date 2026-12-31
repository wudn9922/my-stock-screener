import { useState } from 'react';
import { defaultMovingAverage } from '../app/defaultMovingAverage';
import { getStorageContextKey } from '../auth/storage';
import type { Drawing } from '../drawing/DrawingModel';
import { Money, decimalText, formatAmount } from '../holdings/model';
import type { Bar } from '../market-data/MarketDataProvider';
import { autoStop, stopLevels, type AutoStop } from './autoStop';
import { EntryPlanCard, coinPriceText, coinQuantityText, priceText, type EntryUnit } from './EntryPlanCard';
import { addToPosition, coinStep, defaultPolicy, planEntry, positive, resolveEntryStop, shortStrategyLabels, stopBeyondLiquidation, strategyLabels, twoRPrice,
  type HeldPosition, type Side, type Strategy, type TickRule } from './entrySizing';
import { drawingLevels, lastMovingAverage, nearestLevelBelow, type entryMaChoices } from './entrySources';
import { MANUAL_CAPITAL, pickCapital, usable, type RiskMarket } from './riskCapital';
import { saveCapitalSource, saveManualCapital, savePolicy, savedCapitalSource, savedManualCapital, savedPolicy, type RiskPolicy } from './riskPreferences';
import { shortDay } from './stockEntry';
import { useRiskCapital } from './useRiskCapital';
import './entrySimulator.css';

/** Everything that differs between a stock and a MEXC pair. The form below never asks where a price came from. */
export interface EntrySource {
  symbol: string; market: RiskMarket; currency: 'TWD' | 'USD' | 'USDT'; tickRule: TickRule;
  unit: { kind: 'stock' } | { kind: 'coin'; coin: string } | { kind: 'contract'; coin: string; contractSize: string | null; leverage: string; isolated: boolean };
  reference: { price: string; note: string } | null;
  /** Finished daily bars only, oldest first, with the date of the last one. */
  history: { bars: Bar[]; day: string } | null;
  barsLoading: boolean; noBars: string;
  maChoices: ReturnType<typeof entryMaChoices>; drawings: readonly Drawing[];
  touched: (stop: string | null, side: Side) => string | null;
}
const levelLabels = { long: { boxBottom: '箱底價位', priorLow: '前低價位', boxBreak: '箱頂價位', highBreak: '前高價位' },
  short: { boxBottom: '箱頂價位', priorLow: '前高價位', boxBreak: '箱底價位', highBreak: '前低價位' } };

/** `held`: the position this calculator was opened from. `onHoldingsPage`: account totals are already on screen, so reuse them. */
export function EntryForm({ source: data, held, defaultSide = 'long', onHoldingsPage = false }: { source: EntrySource; held?: HeldPosition; defaultSide?: Side; onHoldingsPage?: boolean }) {
  const { symbol, market, currency, tickRule, history, barsLoading, noBars, reference, maChoices, drawings, unit } = data;
  const contract = unit.kind === 'contract' ? unit : null;

  // Inputs. null / 'auto' / '' = the automatic value, so a quote tick never overwrites an edit.
  const context = getStorageContextKey();
  const [policy, setPolicy] = useState(() => savedPolicy(market));
  const [source, setSource] = useState(() => savedCapitalSource(market));
  const [manualCapital, setManualCapital] = useState(() => savedManualCapital(market));
  const [sideDraft, setSideDraft] = useState<Side | null>(null), [leverageDraft, setLeverageDraft] = useState<string | null>(null);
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
    setPolicy(next); remember(savePolicy(context, market, next));
  };
  const changeSource = (key: string | null) => { setSource(key); remember(saveCapitalSource(context, market, key)); };
  const changeManualCapital = (value: string) => { setManualCapital(value); remember(saveManualCapital(context, market, value)); };
  const changeStrategy = (next: Strategy | 'auto') => { setStrategy(next); setDrawingId(''); setManualLevel(''); };
  const defaults = defaultPolicy(market);
  const edited = entryDraft !== null || strategy !== 'auto' || !!manualMA || !!maChoice || riskMode !== 'percent' || !preferLots || source !== null
    || sideDraft !== null || leverageDraft !== null || (Object.keys(defaults) as (keyof RiskPolicy)[]).some(k => policy[k] !== defaults[k]);
  const reset = () => {
    setEntryDraft(null); changeStrategy('auto'); setManualStop(''); setManualMA(''); setMaChoice(''); setRiskMode('percent'); setAmount(''); setPreferLots(true);
    setSideDraft(null); setLeverageDraft(null); setPolicy(defaults); remember(savePolicy(context, market, null)); changeSource(null);
  };

  const side: Side = contract ? sideDraft ?? defaultSide : 'long', short = side === 'short';
  const leverage = contract ? leverageDraft ?? contract.leverage : '1';
  const labels = short ? shortStrategyLabels : strategyLabels;
  const price = unit.kind === 'stock' ? priceText : coinPriceText;

  const entry = entryDraft ?? reference?.price ?? '';
  const entryPrice = positive(entry)?.toNumber() ?? 0;
  const entryNote = entryDraft !== null ? '自己輸入' : reference?.note ?? '';
  const selectedMA = (maChoices.find(({ indicator }) => indicator.id === maChoice) ?? maChoices[0])?.indicator ?? defaultMovingAverage(symbol, '1D');
  const maValue = positive(manualMA)?.toNumber() ?? (history && lastMovingAverage(history.bars, selectedMA));
  const maLabel = manualMA ? '自訂均線' : `${selectedMA.type} ${selectedMA.period}`;

  // Stop: the automatic rule, or the one the user picked.
  const drawnFor = (rule: Strategy) => nearestLevelBelow(drawingLevels(drawings, symbol, rule), entryPrice);
  const automatic: AutoStop = history ? autoStop(history.bars, {
    entry, tickRule, side, distancePct: policy.distancePct, ma: maValue ? { value: maValue, label: maLabel } : null,
    drawn: { breakout: drawnFor('boxBreak'), swingLow: drawnFor('priorLow'), boxBottom: drawnFor('boxBottom') },
  }) : { ok: false, reason: barsLoading ? '讀取日 K 中…' : `${noBars}，請自己輸入停損價。` };
  const levels = strategy === 'auto' ? [] : drawingLevels(drawings, symbol, strategy);
  const computed = history && stopLevels(history.bars, entryPrice, side);
  const computedLevel = !computed ? null : strategy === 'boxBottom' ? computed.boxBottom : strategy === 'priorLow' ? computed.swingLow
    : strategy === 'boxBreak' || strategy === 'highBreak' ? computed.breakout : null;
  const level = levels.find(l => l.id === (drawingId || (levels.length === 1 ? levels[0]!.id : undefined)))?.price ?? computedLevel;
  const picked = strategy === 'auto' ? null
    : resolveEntryStop({ strategy, entry, ma: maValue, key: manualLevel || level, manual: manualStop, distancePct: policy.distancePct, tickRule, side });
  const stopPrice = picked ? picked.ok ? picked.price : null : automatic.ok ? automatic.price : null;
  const stopNote = picked?.ok ? picked.source === 'manual' ? '自己輸入' : picked.source === 'ma' ? `${maLabel} ${short ? '上' : '下'}方 1.5%` : labels[strategy as Strategy]
    : automatic.ok ? automatic.reason : '';
  const stop = stopPrice === null ? null : { price: stopPrice, note: stopNote, distancePct: positive(entry)!.minus(stopPrice).abs().div(entry).times(100).toString() };
  const stopProblem = picked ? picked.ok ? '' : picked.reason : automatic.ok ? '' : automatic.reason;
  const touch = data.touched(stopPrice, side);

  // Capital.
  const accounts = useRiskCapital(market, { venue: contract ? 'futures' : 'spot', reuse: onHoldingsPage });
  const pick = accounts.loading && source !== MANUAL_CAPITAL ? { kind: 'loading' as const } : pickCapital(accounts.options, source);
  const account = pick.kind === 'account' ? pick.option : null;
  const capital = account ? { amount: account.amount!, note: `${account.name} · ${account.status === 'verified' ? '已核對' : '估算'}（${account.note}）` }
    : pick.kind === 'manual' && positive(manualCapital) ? { amount: manualCapital.trim(), note: '自己輸入' } : null;
  const step = unit.kind === 'stock' ? '1' : contract ? contract.contractSize : coinStep(entry);
  const plan = capital && stop && step ? planEntry({
    capital: capital.amount, cash: account?.cash ?? null, entry, stop: stop.price, preferLots: market === 'TW' && preferLots, step, side, leverage,
    risk: { kind: riskMode, value: riskMode === 'percent' ? policy.riskPct : amount }, buyPct: policy.buyPct, sellPct: policy.sellPct, shockPct: policy.shockPct,
  }) : null;
  const adding = held && held.side === side && stop ? addToPosition(held, plan, entry, stop.price, policy.sellPct) : null;

  const cardUnit: EntryUnit = unit.kind === 'stock'
    ? { quantity: value => formatAmount(value, 0) + ' 股', smallest: '買 1 股', cash: '帳戶現金', verb: held ? '可再買' : '可買' }
    : { quantity: value => coinQuantityText(value) + ' ' + unit.coin,
      ...(contract ? { smallest: '開 1 張', cash: '合約帳戶可用', verb: (held?.side === side ? '可再' : '可') + (short ? '開空' : '開多'),
        contracts: value => coinQuantityText(decimalText(new Money(value).div(contract.contractSize!))) + ' 張' }
        : { smallest: '買最小單位', cash: '現貨可用 USDT', verb: held ? '可再買' : '可買' }) };
  const field = (label: string, value: string, onChange: (v: string) => void, placeholder?: string) =>
    <label>{label}<input inputMode="decimal" autoComplete="off" value={value} placeholder={placeholder} onChange={e => onChange(e.target.value)} /></label>;
  const usesMA = strategy === 'auto' || strategy === 'ma' || strategy === 'boxBreak' || strategy === 'highBreak';
  return <div className="risk-entry-body">
    {accounts.error && <p>{accounts.error}</p>}
    {pick.kind !== 'loading' && pick.skipped.map(o => <p key={o.key}>{o.name}：{o.note}</p>)}
    {pick.kind === 'manual' && <div className="risk-entry-fields">{field(`總資金（${currency}）`, manualCapital, changeManualCapital, '輸入一次，下次會記住')}</div>}
    <EntryPlanCard currency={currency} capital={capital} capitalLoading={pick.kind === 'loading'} entry={positive(entry) ? { price: entry.trim(), note: entryNote } : null}
      entryProblem={entryDraft !== null ? '請輸入有效的進場價。' : barsLoading ? '讀取報價中…' : `沒有可用的報價，${noBars}，請自己輸入。`}
      stop={stop} stopProblem={positive(entry) ? stopProblem : ''} plan={plan} cash={account?.cash ?? null} target={stop && twoRPrice(entry, stop.price, tickRule, side)}
      unit={cardUnit} price={price} side={side} leverage={contract ? leverage : null} adding={adding} />
    {capital && stop && !plan && <p>{contract && !contract.contractSize ? '讀不到這個合約一張是多少幣，暫時算不出張數。' : '無法試算，請檢查風險與成本設定。'}</p>}
    {contract?.isolated && stop && stopBeyondLiquidation(stop.distancePct, leverage) && <p role="note" className="risk-entry-warning">{leverage}× 槓桿大約{short ? '漲' : '跌'} {formatAmount(new Money(100).div(leverage).toString(), 1)}% 就會被強平，會比停損先發生。請降低槓桿，或把停損拉近。</p>}
    {touch && <p>{touch}</p>}
    {edited && <button type="button" className="ghost-button" onClick={reset}>全部回到自動值</button>}
    <details className="risk-entry-adjust"><summary>調整條件</summary><div className="risk-entry-fields">
      {accounts.options.length > 0 && <label>總資金來源<select value={account?.key ?? MANUAL_CAPITAL} onChange={e => changeSource(e.target.value)}>
        {accounts.options.map(o => <option key={o.key} value={o.key} disabled={!usable(o)}>{o.name}{usable(o) ? '' : o.status === 'loading' ? '（讀取中）' : '（無法使用）'}</option>)}
        <option value={MANUAL_CAPITAL}>自己輸入</option></select></label>}
      {contract && <>
        <label>方向<select value={side} onChange={e => { setSideDraft(e.target.value as Side); changeStrategy('auto'); setManualStop(''); }}>
          <option value="long">做多</option><option value="short">做空</option></select></label>
        {field('槓桿（倍）', leverage, setLeverageDraft)}</>}
      {field('進場價', entry, setEntryDraft)}
      {field('停損價', strategy === 'manual' ? manualStop : stop ? price(stop.price).replaceAll(',', '') : '', v => { setStrategy('manual'); setManualStop(v); })}
      <label>停損方式<select value={strategy} onChange={e => {
        const next = e.target.value as Strategy | 'auto';
        if (next === 'manual' && stop) setManualStop(stop.price);
        changeStrategy(next);
      }}>
        <option value="auto">自動選擇</option>{Object.entries(labels).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
      {usesMA && <>
        {maChoices.length > 0 && <label>日均線<select value={selectedMA.id} onChange={e => setMaChoice(e.target.value)}>
          {maChoices.map(({ indicator: i, source: from }) => <option key={i.id} value={i.id}>{i.type} {i.period}（{from}）</option>)}</select></label>}
        {field('均線價位', manualMA, setManualMA, maValue && !manualMA ? `自動：${price(maValue)}` : '')}</>}
      {strategy !== 'auto' && strategy !== 'ma' && strategy !== 'manual' && <>
        {levels.length > 1 && <label>圖上價位<select value={drawingId} onChange={e => setDrawingId(e.target.value)}>
          <option value="">自動計算</option>{levels.map(l => <option key={l.id} value={l.id}>{l.label} · {price(l.price)}</option>)}</select></label>}
        {field(levelLabels[side][strategy], manualLevel, setManualLevel, level ? `自動：${price(level)}` : '')}</>}
      <label>風險算法<select value={riskMode} onChange={e => setRiskMode(e.target.value as typeof riskMode)}>
        <option value="percent">總資金比例</option><option value="amount">固定金額</option></select></label>
      {riskMode === 'percent' ? field('單筆風險（%）', policy.riskPct, v => changePolicy('riskPct', v)) : field(`單筆最多虧（${currency}）`, amount, setAmount)}
      {market === 'TW' && <label>交易單位<select value={preferLots ? 'lot' : 'share'} onChange={e => setPreferLots(e.target.value === 'lot')}>
        <option value="lot">整張優先，不足改零股</option><option value="share">以股計算</option></select></label>}
      {field(contract ? '開倉成本（%）' : '買入成本（%）', policy.buyPct, v => changePolicy('buyPct', v))}
      {field(contract ? '平倉成本（%）' : '賣出成本（%）', policy.sellPct, v => changePolicy('sellPct', v))}
      {field('均線停損最遠（%）', policy.distancePct, v => changePolicy('distancePct', v))}
      {field(short ? '壓力測試漲幅（%）' : '壓力測試跌幅（%）', policy.shockPct, v => changePolicy('shockPct', v))}
    </div>
    {plan && plan.shares !== '0' && <p>若從進場價{short ? '漲' : '跌'} {policy.shockPct}%，約虧 {formatAmount(plan.stressLoss, currency === 'TWD' ? 0 : 2)} {currency}（{formatAmount(plan.stressPct)}%）。</p>}
    </details>
    {storageWarning && <p>設定暫時無法儲存，這次試算仍可使用。</p>}
    <small>{history && `日 K 到 ${shortDay(history.day)}。`}只做試算，不會下單；實際成交價可能不同。</small>
  </div>;
}
