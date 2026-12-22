import { useEffect, useId, useRef, useState } from 'react';
import type { VolumeForecast } from '../market-data/VolumeEstimator';
import { specialDayLabel } from '../market-data/MarketSpecialDayCalendar';
import { formatDateTime, formatMarketVolumeDetail, formatPercent, marketVolumeUnit } from './format';
import './stockVolumeForecast.css';

type ForecastProps = { symbol: string; forecast: VolumeForecast | null };
const multiple = (v: number | null) => v !== null && Number.isFinite(v) ? `${v.toFixed(2)}×` : '—';
const percent = (fraction: number | null) => fraction !== null && Number.isFinite(fraction)
  ? `${(fraction * 100).toFixed(1)}%` : '—';
const sampleSize = (f: VolumeForecast) => f.rvol20SameTime !== null && f.validHistoryDays < 20
  ? `（有效 ${f.validHistoryDays} 日）` : '';
const shortDay = (iso: string) => iso.slice(5).replace('-', '/');
const lotNumber = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 3 });
function quantity(value: number | null, symbol: string, exact = false): string {
  if (value === null || !Number.isFinite(value)) return '—';
  const shares = Math.round(value);
  if (marketVolumeUnit(symbol) !== '張' || shares < 1000) return formatMarketVolumeDetail(shares, symbol);
  const lots = `${lotNumber.format(shares / 1000)} 張`;
  return exact ? `${lots}（${formatMarketVolumeDetail(shares, symbol)}）` : lots;
}
function headline(f: VolumeForecast, symbol: string) {
  if (f.status === 'special_day_skipped') return '特殊日略過估量';
  const ref = f.isRefDateRolledBack && f.refDate ? `較 ${shortDay(f.refDate)}` : '較昨';
  if (f.status === 'post_close') return f.vsRefChangePct !== null
    ? `收盤${ref} ${formatPercent(f.vsRefChangePct, 1)}` : `收盤量 ${quantity(f.currentCumVolume, symbol)}`;
  if ((f.status === 'ok' || f.status === 'early_noise') && f.vsRefChangePct !== null)
    return `估量${ref} ${formatPercent(f.vsRefChangePct, 1)}`;
  if (f.rvol20SameTime !== null) return `20日同期 ${multiple(f.rvol20SameTime)}${sampleSize(f)}`;
  return f.currentCumVolume !== null ? `累計 ${quantity(f.currentCumVolume, symbol)}` : '收盤量暫不估算';
}

function Facts({ symbol, forecast: f }: { symbol: string; forecast: VolumeForecast }) {
  const marketClock = marketVolumeUnit(symbol) === '張' ? '台北' : '紐約';
  const source = f.source === 'fugle-regular-lots' ? '富果 · 台股正式盤整股（不含零股）'
    : f.source === 'yahoo-us-rth' ? 'Yahoo · 美股正式盤（非回測 SIP 資料，涵蓋範圍未驗證）' : null;
  const skip = f.status === 'special_day_skipped';
  const settled = f.status === 'post_close';
  const predicting = f.status === 'ok' || f.status === 'early_noise';
  const change = (predicting || settled) && f.vsRefChangePct !== null ? formatPercent(f.vsRefChangePct, 1) : null;
  const row = (name: string, value: string, key?: string) => <div key={key ?? name}>
    <dt>{name}</dt><dd>{value}</dd>
  </div>;
  return <>
    <p className="forecast-stamp"><time dateTime={f.date}>{formatDateTime(f.date, false)}</time>
      {f.timeKey ? ` · 累計至 ${f.timeKey}（${marketClock}）` : `（${marketClock}交易日）`}
      {f.delayMinutes !== null && f.delayMinutes > 0 && ` · 截止時點落後 ${f.delayMinutes} 分鐘`}
    </p>
    {skip && <p className="forecast-note">特殊日略過估量：{specialDayLabel(f.statusReason)}</p>}
    {!skip && f.status !== 'ok' && f.status !== 'post_close' && (
      <p className="forecast-note">{f.status === 'early_noise' ? '早盤波動大，僅供參考。' : f.statusReason}</p>
    )}
    {settled && f.statusReason && <p className="forecast-note">{f.statusReason}</p>}
    <dl className="forecast-facts">
      {!skip && !settled && row('預估全日量', quantity(predicting ? f.estimatedFullDayVolume : null, symbol, true))}
      {row(settled ? '實際收盤量' : '今日實際累計量', quantity(f.currentCumVolume, symbol, true))}
      {!skip && <>
        {row('歷史累計進度 F(t)', percent(f.historicalProgressF))}
        {row('基準日', f.refDate ? formatDateTime(f.refDate, false) : '—')}
        {row('基準日正式盤總量', quantity(f.refFullDayVolume, symbol, true))}
        {row(settled ? '收盤較基準日' : '估量較基準日', change ? `${change}（${multiple(f.vsRefRatio)}）` : '—')}
        {row('20 日同期量比', multiple(f.rvol20SameTime) + sampleSize(f))}
        {row('基準日同期量比', multiple(f.vsRefSameTimeRatio))}
        {row('有效正常歷史', `${f.validHistoryDays} 日（最多 20 日）`)}
        {row('已驗證成交格密度', f.activeBarRatio !== null && f.densityHistoryDays
          ? `${percent(f.activeBarRatio)}（${f.densityHistoryDays} 日）` : percent(f.activeBarRatio))}
      </>}
    </dl>
    {!skip && f.isRefDateRolledBack && <p className="forecast-note">基準日已回溯{f.refRollbackReason ? `：${specialDayLabel(f.refRollbackReason)}` : ''}。</p>}
    {!skip && f.activeBarRatio !== null && <p className="forecast-note">成交格密度＝有成交的已驗證時段／應有時段；缺漏不補零。</p>}
    {f.lowDensityWarning && !skip && <p className="forecast-note">{settled ? '歷史成交時段較稀疏。' : '成交時段較稀疏，估量僅供參考。'}</p>}
    {f.infoBadge && <p className="forecast-note">{f.infoBadge}</p>}
    {source && <p className="forecast-source">{source}。僅加總已完成的正式盤 5 分 K，不混用日 K 成交量。</p>}
  </>;
}

/** Shared, expanded research view; it does not subscribe to a second feed. */
export function StockVolumeForecastPanel({ symbol, forecast }: ForecastProps) {
  return <section className="same-time-volume stock-volume-panel" aria-label="盤中收盤成交量">
    <h3>盤中收盤成交量</h3>
    {forecast ? <><p className="forecast-summary">{headline(forecast, symbol)}</p>
      <Facts symbol={symbol} forecast={forecast} /></>
      : <p role="status">等待可驗證的正式盤 5 分 K…</p>}
  </section>;
}

export function StockVolumeForecastChip({ symbol, forecast: f }: ForecastProps) {
  const [mode, setMode] = useState<'closed' | 'peek' | 'pinned'>('closed');
  const host = useRef<HTMLDivElement>(null);
  const id = useId();
  const open = mode !== 'closed';
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (e.target instanceof Node && !host.current?.contains(e.target)) setMode('closed');
    };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setMode('closed'); };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', key);
    return () => { document.removeEventListener('pointerdown', outside, true); document.removeEventListener('keydown', key); };
  }, [open]);
  if (!f) return null;
  const early = f.status === 'early_noise';
  return <div ref={host} className="stock-volume-shell" data-latest-volume-comparison
    onPointerEnter={e => { if (e.pointerType === 'mouse') setMode(m => m === 'closed' ? 'peek' : m); }}
    onPointerLeave={e => { if (e.pointerType === 'mouse') setMode(m => m === 'peek' ? 'closed' : m); }}
    onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setMode('closed'); }}>
    <button type="button" className={'volume-readout-chip stock-volume-chip' + (early ? ' early' : '')}
      data-testid="stock-volume-forecast" data-status={f.status} aria-expanded={open} aria-controls={open ? id : undefined}
      aria-describedby={open ? id : undefined}
      onFocus={e => { if (e.currentTarget.matches(':focus-visible')) setMode(m => m === 'closed' ? 'peek' : m); }}
      onClick={() => setMode(m => m === 'pinned' ? 'closed' : 'pinned')}>
      <span className="stock-volume-chip-label">
        <span className="stock-volume-chip-copy">
          {headline(f, symbol)}{early && <> <small>{f.timeKey && f.timeKey >= (marketVolumeUnit(symbol) === '張' ? '09:15' : '09:45') ? '量能進度偏低' : '早盤 15 分波動大'}</small></>}
          {f.timeKey && f.delayMinutes !== null && f.delayMinutes >= 5 && f.status !== 'special_day_skipped' &&
            <> <small>至 {f.timeKey} {marketVolumeUnit(symbol) === '張' ? '台北' : 'ET'}</small></>}
        </span>
        <span aria-hidden="true">ⓘ</span>
      </span>
    </button>
    {open && <div className="stock-volume-tip" role="tooltip" id={id}><Facts symbol={symbol} forecast={f} /></div>}
  </div>;
}
