import { Fragment, useId, useRef, useState } from 'react';
import type { DailyClosingVolume } from '../market-data/stockClosingQuote';
import type { VolumeForecast } from '../market-data/VolumeEstimator';
import { specialDayLabel } from '../market-data/MarketSpecialDayCalendar';
import { multiple, sampleSize, volumeComparison, volumeNotes } from '../../../supabase/functions/_shared/volumeForecastText';
import { compactShareCount, formatDateTime, formatMarketVolumeDetail, formatPercent, marketVolumeUnit } from './format';
import { ResearchNote } from './research/Common';
import { useDismissOutside } from './dismissOutside';
import './stockVolumeForecast.css';

type ForecastProps = { symbol: string; forecast: VolumeForecast | null };
const percent = (fraction: number | null) => fraction !== null && Number.isFinite(fraction)
  ? `${(fraction * 100).toFixed(1)}%` : '—';
const lotNumber = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 3 });
function quantity(value: number | null, symbol: string, exact = false): string {
  if (value === null || !Number.isFinite(value)) return '—';
  const shares = Math.round(value);
  if (marketVolumeUnit(symbol) !== '張' || shares < 1000) return formatMarketVolumeDetail(shares, symbol);
  const lots = `${lotNumber.format(shares / 1000)} 張`;
  return exact ? `${lots}（${formatMarketVolumeDetail(shares, symbol)}）` : lots;
}
function headline(f: VolumeForecast, symbol: string) {
  return volumeComparison(f) ?? (f.status === 'post_close' ? `收盤量 ${quantity(f.currentCumVolume, symbol)}`
    : f.currentCumVolume !== null ? `累計 ${quantity(f.currentCumVolume, symbol)}` : '收盤量暫不估算');
}

/** The phone header has room for one small line; the notes stay complete in the tooltip and in alerts. */
function chipNotes(f: VolumeForecast, symbol: string): string[] {
  const notes = volumeNotes(f, symbol);
  return notes.length > 1 && f.status === 'ok' ? [`量少，至 ${f.timeKey}`] : notes;
}

/** Rows the 價量 page keeps in view; the others wait behind 「更多數字」. The headline already gives the change. */
const LEAD_ROWS = /^(預估全日量|實際收盤量|今日實際累計量|20 日同期量比)$/;

/** `page`: the 價量 page drops rows without a value; the chart's tooltip keeps them as 「—」. */
function Facts({ symbol, forecast: f, page = false }: { symbol: string; forecast: VolumeForecast; page?: boolean }) {
  const marketClock = marketVolumeUnit(symbol) === '張' ? '台北' : '紐約';
  const source = f.source === 'fugle-regular-lots' ? '富果 · 台股正式盤整股（不含零股）'
    : f.source === 'yahoo-us-rth' ? 'Yahoo · 美股正式盤（非回測 SIP 資料，涵蓋範圍未驗證）' : null;
  const skip = f.status === 'special_day_skipped';
  const settled = f.status === 'post_close';
  const predicting = f.status === 'ok' || f.status === 'early_noise';
  const change = (predicting || settled) && f.vsRefChangePct !== null ? formatPercent(f.vsRefChangePct, 1) : null;
  const rows: [string, string][] = [
    ...(!skip && !settled ? [['預估全日量', quantity(predicting ? f.estimatedFullDayVolume : null, symbol, true)] as [string, string]] : []),
    [settled ? '實際收盤量' : '今日實際累計量', quantity(f.currentCumVolume, symbol, true)],
    ...(skip ? [] : [
      ['歷史累計進度 F(t)', percent(f.historicalProgressF)],
      ['基準日', f.refDate ? formatDateTime(f.refDate, false) : '—'],
      ['基準日正式盤總量', quantity(f.refFullDayVolume, symbol, true)],
      [settled ? '收盤量較基準日' : '估量較基準日', change ? `${change}（${multiple(f.vsRefRatio)}）` : '—'],
      ['20 日同期量比', multiple(f.rvol20SameTime) + sampleSize(f)],
      ['基準日同期量比', multiple(f.vsRefSameTimeRatio)],
      ['有效正常歷史', `${f.validHistoryDays} 日（最多 20 日）`],
      ['已驗證成交格密度', f.activeBarRatio !== null && f.densityHistoryDays
        ? `${percent(f.activeBarRatio)}（${f.densityHistoryDays} 日）` : percent(f.activeBarRatio)],
    ] as [string, string][]),
  ];
  const facts = (shown: typeof rows) => shown.length > 0 && <dl className="forecast-facts">
    {shown.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
  </dl>;
  const known = rows.filter(([, value]) => !value.startsWith('—'));
  const notes = <>
    {!skip && f.isRefDateRolledBack && <p className="forecast-note">基準日已回溯{f.refRollbackReason ? `：${specialDayLabel(f.refRollbackReason)}` : ''}。</p>}
    {!skip && f.activeBarRatio !== null && <p className="forecast-note">成交格密度＝有成交的已驗證時段／應有時段；沒有成交的時段以 0 計，無法確認的不計。</p>}
  </>;
  const caution = <>
    {f.lowDensityWarning && !skip && <p className="forecast-note">{settled || f.status !== 'ok' && f.status !== 'early_noise' ? '平日成交量少或時段稀疏。' : '平日成交量少或時段稀疏，估量僅供參考。'}</p>}
    {f.infoBadge && <p className="forecast-note">{f.infoBadge}</p>}
  </>;
  const origin = source && <p className="forecast-source">{source}。僅加總已完成的正式盤 5 分 K，不混用日 K 成交量。</p>;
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
    {page ? <>
      {facts(known.filter(([name]) => LEAD_ROWS.test(name)))}
      {caution}
      {!skip && <ResearchNote title="更多數字">{facts(known.filter(([name]) => !LEAD_ROWS.test(name)))}{notes}{origin}</ResearchNote>}
      {skip && origin}
    </> : <>{facts(rows)}{notes}{caution}{origin}</>}
  </>;
}

/** Shared, expanded research view; it does not subscribe to a second feed. */
export function StockVolumeForecastPanel({ symbol, forecast }: ForecastProps) {
  if (forecast?.metric === 'turnover') return null;
  return <section className="same-time-volume stock-volume-panel" aria-label="盤中收盤成交量">
    <h3>盤中收盤成交量</h3>
    {forecast ? <><p className="forecast-summary">{headline(forecast, symbol)}</p>
      <Facts symbol={symbol} forecast={forecast} page /></>
      : <p role="status">等待可驗證的正式盤 5 分 K…</p>}
  </section>;
}

export function StockVolumeForecastChip({ symbol, forecast: f, dailyClose }: ForecastProps & { dailyClose?: DailyClosingVolume }) {
  const [mode, setMode] = useState<'closed' | 'peek' | 'pinned'>('closed');
  const host = useRef<HTMLDivElement>(null);
  const id = useId();
  const open = mode !== 'closed';
  useDismissOutside(open, () => [host.current], () => setMode('closed'));
  if (f?.metric === 'turnover') return null;
  // Only replace an empty readout; verified RTH estimates, special sessions, ratios and actuals keep their own scope.
  const fallback = dailyClose && (!f || (f.status === 'unavailable' && f.currentCumVolume === null && !volumeComparison(f))) ? dailyClose : undefined;
  if (!f && !fallback) return null;
  const early = f?.status === 'early_noise';
  const dailyText = fallback?.shares == null ? '今日量尚未取得' : '收盤量 ' + (marketVolumeUnit(symbol) === '股'
    ? compactShareCount(fallback.shares) + ' 股' : quantity(fallback.shares, symbol));
  return <div ref={host} className="stock-volume-shell" data-latest-volume-comparison
    onPointerEnter={e => { if (e.pointerType === 'mouse') setMode(m => m === 'closed' ? 'peek' : m); }}
    onPointerLeave={e => { if (e.pointerType === 'mouse') setMode(m => m === 'peek' ? 'closed' : m); }}
    onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setMode('closed'); }}>
    <button type="button" className={'volume-readout-chip stock-volume-chip' + (early ? ' early' : '')}
      data-testid="stock-volume-forecast" data-status={f?.status ?? 'unavailable'} aria-expanded={open} aria-controls={open ? id : undefined}
      aria-describedby={open ? id : undefined}
      onFocus={e => { if (e.currentTarget.matches(':focus-visible')) setMode(m => m === 'closed' ? 'peek' : m); }}
      onClick={() => setMode(m => m === 'pinned' ? 'closed' : 'pinned')}>
      <span className="stock-volume-chip-label">
        <span className="stock-volume-chip-copy">
          {fallback ? dailyText : f && <>{headline(f, symbol)}{chipNotes(f, symbol).map(note => <Fragment key={note}> <small>{note}</small></Fragment>)}</>}
        </span>
        <span aria-hidden="true">ⓘ</span>
      </span>
    </button>
    {open && <div className="stock-volume-tip" role="tooltip" id={id}>{fallback
      ? <p className="forecast-note">{formatDateTime(fallback.date, false)} · {fallback.shares == null
        ? '尚未取得可核對的當日日 K 收盤成交量。'
        : `日 K 收盤成交量：${quantity(fallback.shares, symbol, true)}。僅顯示日 K 來源數字，不作盤中估量或跨來源比較。`}</p>
      : f && <Facts symbol={symbol} forecast={f} />}</div>}
  </div>;
}
