import { Fragment, useId, useRef, useState, type ReactNode } from 'react';
import type { DailyClosingVolume } from '../market-data/stockClosingQuote';
import type { VolumeForecast } from '../market-data/VolumeEstimator';
import { specialDayLabel } from '../market-data/MarketSpecialDayCalendar';
import { multiple, sampleSize, volumeComparison, volumeNotes } from '../../../supabase/functions/_shared/volumeForecastText';
import { compactShareCount, formatDateTime, formatMarketVolumeDetail, formatPercent, marketVolumeUnit } from './format';
import { ResearchNote } from './research/Common';
import type { OfficialDayTurnover } from './useOfficialIndexTurnover';
import { INDEX_VOLUME_PROXIES } from '../report/indexVolume';
import { US_VOLUME_INDICES } from '../market-data/MarketProfile';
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
  // Odd-lot shares belong in the details; the short readout shows whole lots, as the volume pane does.
  const lots = `${lotNumber.format(exact || shares < 100_000 ? shares / 1000 : Math.round(shares / 1000))} 張`;
  return exact ? `${lots}（${formatMarketVolumeDetail(shares, symbol)}）` : lots;
}
const hundredMillions = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 0 });
/** An index's market-wide money, in the 億 the market itself is quoted in. */
const money = (value: number | null) => value === null || !Number.isFinite(value) ? '—' : `${hundredMillions.format(value / 1e8)}億`;

/** A verified amount is all an index needs; without one the chart keeps its own volume note. */
export const hasIndexTurnover = (f: VolumeForecast | null | undefined): f is VolumeForecast =>
  f?.metric === 'turnover' && f.currentCumVolume !== null;

function turnoverHeadline(f: VolumeForecast) {
  const settled = f.status === 'post_close', predicting = f.status === 'ok' || f.status === 'early_noise';
  const change = (settled || predicting) && f.vsRefChangePct !== null
    ? ` · 較${f.isRefDateRolledBack && f.refDate ? ` ${f.refDate.slice(5).replace('-', '/')}` : '昨'} ${formatPercent(f.vsRefChangePct, 1)}` : '';
  if (settled) return `成交 ${money(f.currentCumVolume)}${change}`;
  if (predicting && f.estimatedFullDayVolume !== null) return `估全日 ${money(f.estimatedFullDayVolume)}${change}`;
  return `累計 ${money(f.currentCumVolume)}`;
}
/** An index is compared with its own earlier days only: these sums are not the day's published volume,
 * so percentages and ratios are shown and the quantities are not. */
function indexBasis(symbol: string, calibrated = false): { note?: string; source: string } | null {
  const proxy = INDEX_VOLUME_PROXIES[symbol];
  if (proxy) return { note: `以 ${proxy.symbol} 估`, source: `這個指數沒有成交量資料，改用 ${proxy.label} 的盤中量比較` };
  return US_VOLUME_INDICES.includes(symbol)
    ? { source: calibrated ? 'Yahoo · 指數 5 分量。已按照該指數的日 K 全日量校正，只列百分比與倍數'
      : 'Yahoo · 指數 5 分量。加總比日 K 公布的全日量少，只和前幾天同樣算法的量相比，所以只列百分比與倍數' } : null;
}
function headline(f: VolumeForecast, symbol: string) {
  if (f.metric === 'turnover') return turnoverHeadline(f);
  if (indexBasis(symbol)) return volumeComparison(f) ?? '量能暫不比較';
  return volumeComparison(f) ?? (f.status === 'post_close' ? `收盤量 ${quantity(f.currentCumVolume, symbol)}`
    : f.currentCumVolume !== null ? `累計 ${quantity(f.currentCumVolume, symbol)}` : '收盤量暫不估算');
}

/** The phone header has room for one small line; the notes stay complete in the tooltip and in alerts. */
function chipNotes(f: VolumeForecast, symbol: string): string[] {
  const notes = volumeNotes(f, symbol), proxy = indexBasis(symbol)?.note;
  if (proxy) return [...notes, proxy];
  return notes.length > 1 && f.status === 'ok' ? [`量少，至 ${f.timeKey}`] : notes;
}

/** Rows the 價量 page keeps in view; the others wait behind 「更多數字」. The headline already gives the change. */
const LEAD_ROWS = /^(預估全日量|實際收盤量|估計收盤量|今日實際累計量|20 日同期量比)$/;

const INDEX_HIDDEN_ROWS = /^(預估全日量|實際收盤量|估計收盤量|今日實際累計量|基準日正式盤總量|基準日日 K 成交量|已驗證成交格密度)$/;

/** `page`: the 價量 page drops rows without a value; the chart's tooltip keeps them as 「—」. */
function Facts({ symbol, forecast: f, page = false }: { symbol: string; forecast: VolumeForecast; page?: boolean }) {
  const turnover = f.metric === 'turnover', basis = turnover ? null : indexBasis(symbol, !!f.dailyCalibration);
  const marketClock = turnover || marketVolumeUnit(symbol) === '張' ? '台北' : '紐約';
  const amount = (value: number | null) => turnover ? value === null ? '—' : `${money(value)}元` : quantity(value, symbol, true);
  const [volumeWord, totalWord, estimateWord] = turnover ? ['成交金額', '全日成交金額', '估計金額'] : ['量', '正式盤總量', '估量'];
  const source = basis ? basis.source : turnover ? '富果 · 大盤 5 分成交金額（盤中統計，和收盤後公布的全日統計可能略有不同）'
    : f.source === 'fugle-regular-lots' ? '富果 · 台股正式盤整股（不含零股）'
    : f.source === 'yahoo-us-rth' ? 'Yahoo · 美股正式盤（非回測 SIP 資料，涵蓋範圍未驗證）' : null;
  const skip = f.status === 'special_day_skipped';
  const settled = f.status === 'post_close';
  const predicting = f.status === 'ok' || f.status === 'early_noise';
  const change = (predicting || settled) && f.vsRefChangePct !== null ? formatPercent(f.vsRefChangePct, 1) : null;
  const allRows: [string, string][] = [
    ...(!skip && !settled ? [[turnover ? '預估全日成交金額' : '預估全日量', amount(predicting ? f.estimatedFullDayVolume : null)] as [string, string]] : []),
    [turnover ? settled ? '全日成交金額' : '今日累計成交金額' : settled ? f.closeVolumeBasis === 'estimated' ? '估計收盤量' : '實際收盤量' : '今日實際累計量',
      amount(f.closeVolumeBasis ? f.estimatedFullDayVolume : f.currentCumVolume)],
    ...(skip ? [] : [
      ['歷史累計進度 F(t)', percent(f.historicalProgressF)],
      ['基準日', f.refDate ? formatDateTime(f.refDate, false) : '—'],
      [f.dailyCalibration ? '基準日日 K 成交量' : `基準日${totalWord}`, amount(f.refFullDayVolume)],
      [`${settled ? turnover ? volumeWord : `收盤${volumeWord}` : estimateWord}較基準日`, change ? `${change}（${multiple(f.vsRefRatio)}）` : '—'],
      [turnover ? '20 日同時段倍數' : '20 日同期量比', multiple(f.rvol20SameTime) + sampleSize(f)],
      [turnover ? '基準日同時段倍數' : '基準日同期量比', multiple(f.vsRefSameTimeRatio)],
      ['有效正常歷史', `${f.validHistoryDays} 日（最多 20 日）`],
      ...(turnover ? [] : [['已驗證成交格密度', f.activeBarRatio !== null && f.densityHistoryDays
        ? `${percent(f.activeBarRatio)}（${f.densityHistoryDays} 日）` : percent(f.activeBarRatio)]]),
    ] as [string, string][]),
  ];
  const rows = basis ? allRows.filter(([name]) => !INDEX_HIDDEN_ROWS.test(name)) : allRows;
  const facts = (shown: typeof rows) => shown.length > 0 && <dl className="forecast-facts">
    {shown.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
  </dl>;
  const known = rows.filter(([, value]) => !value.startsWith('—'));
  const notes = <>
    {!skip && f.isRefDateRolledBack && <p className="forecast-note">基準日已回溯{f.refRollbackReason ? `：${specialDayLabel(f.refRollbackReason)}` : ''}。</p>}
    {!skip && !turnover && !basis && f.activeBarRatio !== null && <p className="forecast-note">成交格密度＝有成交的已驗證時段／應有時段；沒有成交的時段以 0 計，無法確認的不計。</p>}
  </>;
  const caution = <>
    {f.lowDensityWarning && !skip && <p className="forecast-note">{settled || f.status !== 'ok' && f.status !== 'early_noise' ? '平日成交量少或時段稀疏。' : '平日成交量少或時段稀疏，估量僅供參考。'}</p>}
    {f.infoBadge && <p className="forecast-note">{f.infoBadge}</p>}
  </>;
  const origin = source && <p className="forecast-source">{source}。{turnover ? '只加總已完成的 5 分 K。' : f.dailyCalibration
    ? `估量依近 ${f.dailyCalibration.days} 個可比交易日的日 K 成交量校正；同期量比仍採正式盤 5 分 K。`
    : basis ? '只加總已完成的 5 分 K。' : '僅加總已完成的正式盤 5 分 K，不混用日 K 成交量。'}</p>;
  return <>
    <p className="forecast-stamp"><time dateTime={f.date}>{formatDateTime(f.date, false)}</time>
      {f.timeKey ? ` · 累計至 ${f.timeKey}（${marketClock}）` : `（${marketClock}交易日）`}
      {f.delayMinutes !== null && f.delayMinutes > 0 && ` · 截止時點落後 ${f.delayMinutes} 分鐘`}
    </p>
    {skip && <p className="forecast-note">特殊日略過估量：{specialDayLabel(f.statusReason)}</p>}
    {!skip && f.status !== 'ok' && f.status !== 'post_close' && (
      <p className="forecast-note">{f.status === 'early_noise' ? '早盤波動大，僅供參考。' : f.statusReason}</p>
    )}
    {settled && f.statusReason && <p className="forecast-note">{turnover ? f.statusReason.replace('實際總量', '實際總額') : f.statusReason}</p>}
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

/** One small pressable line over the chart; the numbers behind it open on hover, focus or a tap. */
function VolumeShell({ status, early = false, label, children }: { status: string; early?: boolean; label: ReactNode; children: ReactNode }) {
  const [mode, setMode] = useState<'closed' | 'peek' | 'pinned'>('closed');
  const host = useRef<HTMLDivElement>(null);
  const id = useId();
  const open = mode !== 'closed';
  useDismissOutside(open, () => [host.current], () => setMode('closed'));
  return <div ref={host} className="stock-volume-shell" data-latest-volume-comparison
    onPointerEnter={e => { if (e.pointerType === 'mouse') setMode(m => m === 'closed' ? 'peek' : m); }}
    onPointerLeave={e => { if (e.pointerType === 'mouse') setMode(m => m === 'peek' ? 'closed' : m); }}
    onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setMode('closed'); }}>
    <button type="button" className={'volume-readout-chip stock-volume-chip' + (early ? ' early' : '')}
      data-testid="stock-volume-forecast" data-status={status} aria-expanded={open} aria-controls={open ? id : undefined}
      aria-describedby={open ? id : undefined}
      onFocus={e => { if (e.currentTarget.matches(':focus-visible')) setMode(m => m === 'closed' ? 'peek' : m); }}
      onClick={() => setMode(m => m === 'pinned' ? 'closed' : 'pinned')}>
      <span className="stock-volume-chip-label">
        <span className="stock-volume-chip-copy">{label}</span>
        <span aria-hidden="true">ⓘ</span>
      </span>
    </button>
    {open && <div className="stock-volume-tip" role="tooltip" id={id}>{children}</div>}
  </div>;
}

export function StockVolumeForecastChip({ symbol, forecast: f, dailyClose, holiday = false }: ForecastProps & {
  dailyClose?: DailyClosingVolume; holiday?: boolean;
}) {
  if (f?.metric === 'turnover' && !hasIndexTurnover(f)) return null;
  if (holiday && f?.metric !== 'turnover') return <VolumeShell status="market_closed" label="今日休市">
    <p className="forecast-note">依交易所行事曆，今日沒有交易時段。</p>
  </VolumeShell>;
  // Only replace an empty readout; verified RTH estimates, special sessions, ratios and actuals keep their own scope.
  const fallback = dailyClose && (!f || (f.status === 'unavailable' && f.currentCumVolume === null && !volumeComparison(f))) ? dailyClose : undefined;
  if (!f && !fallback) return null;
  const dailyText = fallback?.shares == null ? '今日量尚未取得' : '收盤量 ' + (marketVolumeUnit(symbol) === '股'
    ? compactShareCount(fallback.shares) + ' 股' : quantity(fallback.shares, symbol));
  return <VolumeShell status={f?.status ?? 'unavailable'} early={f?.status === 'early_noise'}
    label={fallback ? dailyText : f && <>{headline(f, symbol)}{chipNotes(f, symbol).map(note => <Fragment key={note}> <small>{note}</small></Fragment>)}</>}>
    {fallback
      ? <p className="forecast-note">{formatDateTime(fallback.date, false)} · {fallback.shares == null
        ? '尚未取得可核對的當日日 K 收盤成交量。'
        : `日 K 收盤成交量：${quantity(fallback.shares, symbol, true)}。僅顯示日 K 來源數字，不作盤中估量或跨來源比較。`}</p>
      : f && <Facts symbol={symbol} forecast={f} />}
  </VolumeShell>;
}

/** The exchange's own total for the last finished day, for the hours when no live amount is available. */
export function OfficialTurnoverChip({ day }: { day: OfficialDayTurnover }) {
  const short = (date: string) => date.slice(5).replace('-', '/');
  const change = day.previous ? formatPercent((day.amount / day.previous.amount - 1) * 100, 1) : null;
  return <VolumeShell status="official" label={`${short(day.date)} 成交 ${money(day.amount)}${change ? ` · 較前日 ${change}` : ''}`}>
    <p className="forecast-stamp"><time dateTime={day.date}>{formatDateTime(day.date, false)}</time>（台北交易日）</p>
    <dl className="forecast-facts">
      <div><dt>全日成交金額</dt><dd>{money(day.amount)}元</dd></div>
      <div><dt>前一交易日</dt><dd>{day.previous ? `${money(day.previous.amount)}元（${short(day.previous.date)}）` : '—'}</dd></div>
    </dl>
    <p className="forecast-note">這是收盤後公布的全日統計，和盤中用 5 分 K 加總的金額範圍不同，兩者會差幾個百分點。</p>
    <p className="forecast-source">{day.notice}</p>
  </VolumeShell>;
}
