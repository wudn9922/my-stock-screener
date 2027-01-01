import { profitQualityText } from '../fundamentals/peFigures';
import type { PatternRow } from '../report/chartPatterns';
import { stockDisplayName } from '../ui/format';
import { ScreenerSparkline } from './ScreenerSparkline';
import { ScreenerDisplayMetrics, type ScreenerDisplayMode } from './ScreenerDisplayGroup';
import { MetricCell, metric } from '../ui/MarketColumns';
import { useId, useState, type MouseEvent } from 'react';
import { itemStatusOf, type GroupItem } from '../report/schema';
import { type PeFigures } from '../app/dataSources';
import { ConsoleDialog } from '../ui/ConsoleDialog';
import { STATUS_VIEW_LABELS, gateForPill, isRedundantRowNote, metricPill, patternPill, type MetricPill, type PillContent } from './screenerItems';
import { type FilterState, type FixedScreenerMas } from './screenerFilters';
import { type GrowthFile } from '../fundamentals/GrowthProvider';
import { displayTicker, formatPercent, formatPrice, formatRatio, maDistance, maValue, toneClass } from '../ui/format';
import { serializeRoute } from '../app/routes';
import { getMarketProfile } from '../market-data/MarketProfile';
import { EarningsBadge } from '../ui/EarningsBadge';
import type { HotNote } from '../report/usHot';

export function rowMaDistance(item: GroupItem, period: number) {
  return period === 20 ? metric(item, 'ma') ?? null : maDistance(item.close, maValue(item.maValues, period));
}

/** Full-scale distance for the bars: the largest first-MA distance in the list, never below ±5%. */
export function maBarScale(items: readonly GroupItem[]) {
  let scale = 5;
  for (const item of items) {
    const period = item.maList[0];
    const distance = period === undefined ? null : rowMaDistance(item, period);
    if (distance !== null && Number.isFinite(distance)) scale = Math.max(scale, Math.abs(distance));
  }
  return scale;
}

/** Distance to the row's first MA as a centred bar: right (up) for above, left (down) for below, full at ±scale%. */
function MaBar({ distance, period, scale = 20 }: { distance: number | null; period?: number; scale?: number }) {
  const width = distance === null ? 0 : (Math.min(Math.abs(distance), scale) / scale) * 50;
  return (
    <span className={`row-ma-bar ${toneClass(distance, 1)}`} aria-hidden="true">
      <span className="ma-bar-track">
        <span className="ma-bar-fill" style={{ width: `${width}%` }} />
      </span>
      <span className="ma-bar-value">{period ? `MA${period} ` : null}{formatPercent(distance, 1)}</span>
    </span>
  );
}

export function Row({
  item,
  pe,
  pills,
  growth,
  growthSourceFailed,
  filters,
  fixedMAs,
  top,
  onOpen,
  marketDate,
  cards, simple,
  compact = false,
  barScale,
  displayMode,
  hot,
  patterns = [],
  foreign = null,
}: {
  item: GroupItem;
  pe: PeFigures | undefined;
  pills: readonly MetricPill[];
  growth: GrowthFile | null | undefined;
  growthSourceFailed: boolean;
  /** The applied conditions: 「含虧轉盈」 (whether a turnaround counts) and the growth gates the pills count against. */
  filters: FilterState;
  fixedMAs?: FixedScreenerMas;
  top: number;
  onOpen: () => void;
  marketDate?: string | null;
  /** Phone and tablet grid: distance bar, P/E column, ▲/▼ change; the MA list and the note move into the title. */
  compact?: boolean;
  simple: boolean;
  cards: boolean;
  barScale?: number;
  displayMode: ScreenerDisplayMode;
  /** 美股熱門 only: state tag, main reason and the Yahoo badge. */
  hot?: HotNote;
  /** The row's chart patterns that satisfy the applied pattern condition. */
  patterns?: readonly PatternRow[];
  foreign?: PillContent | null;
}) {
  const [growthDetail, setGrowthDetail] = useState<PillContent['growth']>();
  const [showProfit, setShowProfit] = useState(false);
  const tone = toneClass(item.changePct);
  const status = itemStatusOf(item);
  const ticker = <b>{displayTicker(item.symbol)}</b>;
  const metricPills = (displayMode === 'default' ? pills : pills.filter((key) => key === 'ema20' || key === 'kp' || key === 'fbuy')).flatMap((key) => {
    const pill = key === 'kp' ? patternPill(patterns) : key === 'fbuy' ? foreign : metricPill(item, key, growth, filters.turn, gateForPill(filters, key), key === 'ema20' && !filters.ema20 ? undefined : fixedMAs);
    return pill ? [{ key, pill }] : [];
  });
  // A failed row has no close, so its MA distances would only read "—".
  const distances = (status === 'failed' ? [] : item.maList).slice(0, 3).map((period) => ({
    period,
    distance: rowMaDistance(item, period),
  }));
  const note = item.note && !isRedundantRowNote(item.note) ? item.note : '';
  const change = formatPercent(item.changePct);
  const changeSign = /^[+-]/.test(change) ? change[0] : '';
  const shownPills = compact
    ? [...metricPills.filter(({ pill }) => pill.growth), ...metricPills.filter(({ pill }) => !pill.growth)].slice(0, 2)
    : metricPills;
  const peEligible = status !== 'failed' && !item.symbol.startsWith('^');
  const pePending = peEligible && pe === undefined;
  const ttmMissing = pe?.peTtmMissing;
  const hasPe = !!pe && (ttmMissing || pe.pe !== null || pe.peTtm !== null || pe.peTtmLoss || pe.peLoss);
  const peBasis = ttmMissing || pe?.peTtmLoss || pe?.peTtm != null ? '近四季' : '年度';
  const quality = pe?.profitQuality ? profitQualityText(pe.profitQuality) : null;
  const peDescription = pe && (ttmMissing ? pe.reason ?? '近四季 EPS 資料不足' : hasPe ? [
    `近四季本益比：${pe.peTtmLoss ? '虧損，不適用' : pe.peTtm === null ? '暫無資料' : formatRatio(pe.peTtm)}`,
    `${pe.fiscalYear == null ? '' : `${pe.fiscalYear} `}年度本益比：${pe.peLoss ? '虧損，不適用' : pe.pe === null ? '暫無資料' : formatRatio(pe.pe)}`,
    quality?.info,
  ].filter(Boolean).join('；') : pe.reason);
  const unresolvedPeText = pePending ? '本益比載入中' : peEligible && !hasPe ? peDescription ?? '本益比暫無資料' : null;
  const id = useId();
  const hasGrowthButton = shownPills.some(({ pill }) => pill.growth);
  // With a sparkline inside the link, the AX tree exposes both the link name
  // and its text nodes. Reference one hidden metrics label for the whole card.
  const cardLink = cards && !simple && !hasGrowthButton && !quality;
  const maLabel = distances.length ? `距 ${distances.map(({ period, distance }) => `MA${period} ${formatPercent(distance, 1)}`).join('、')}` : '';
  const compactTitle = compact ? [cards ? '' : maLabel, note].filter(Boolean).join(' · ') : '';
  const rowProps = {
    className: status === 'matched' ? 'screener-row' : `screener-row is-${status}`,
    style: { transform: `translateY(${top}px)` },
    title: compactTitle || note || undefined,
  };
  const linkProps = {
    href: serializeRoute({ page: 'chart', symbol: item.symbol, tf: '1D' }),
    onClick: (event: MouseEvent<HTMLAnchorElement>) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      onOpen();
    },
  };
  const visibleName = stockDisplayName(item.symbol, item.name);
  const identity = (
    <span className="row-id" id={cardLink ? id : undefined}>
      {status === 'matched' ? (
        ticker
      ) : (
        <span className="row-sym">
          {ticker}
          <span className={`status-badge ${status}`} title={status === 'failed' ? '缺少可用行情，無法判定是否符合均線條件' : '有行情，但未符合均線條件'}>
            {status === 'failed' ? '無法判定' : STATUS_VIEW_LABELS[status]}
          </span>
        </span>
      )}
      <EarningsBadge symbol={item.symbol} />
      <small>{visibleName !== item.symbol ? visibleName : getMarketProfile(item.symbol).market === 'TW' ? '台股' : '美股'}</small>
      {marketDate && item.asOf !== marketDate && (
        <small className="row-observation-date" title={`市場資料日 ${marketDate}；本列未與其他日期直接比較`}>
          {item.asOf ? `資料日 ${item.asOf}` : '資料日不明'}
        </small>
      )}
    </span>
  );
  const defaultMetricCell = displayMode === 'default' && (
      <span className={compact ? (shownPills.length ? 'row-mas has-metrics' : 'row-mas') : 'has-metrics'}>
        {shownPills.map(({ key, pill }) => pill.growth ? (
          <button
            key={key}
            type="button"
            className="growth-pill"
            aria-label={[pill.text, ...pill.growth.marks, '資料說明'].join(' ')}
            aria-haspopup="dialog"
            onClick={() => setGrowthDetail(pill.growth)}
          >
            <span className={`metric-pill ${pill.tone}`} title={pill.title}>{pill.text}</span>
            {pill.growth.marks.length > 0 && (
              <span className="growth-pill-marks">
                {pill.growth.marks.map((mark) => <span key={mark}>{mark}</span>)}
              </span>
            )}
          </button>
        ) : (
          <span key={key} className={`metric-pill ${pill.tone}`} title={pill.title}>
            {pill.text}
          </span>
        ))}
        {compact && !shownPills.length && <MaBar distance={distances[0]?.distance ?? null} scale={barScale} period={cards ? distances[0]?.period : undefined} />}
        {compact && distances.map(({ period, distance }) => (
          <span key={period} aria-hidden={cardLink || undefined} className={`ma-pill ${toneClass(distance, 1)}`} title={`收盤相對 MA${period} 的乖離`}>
            {cards ? '距 ' : ''}MA{period} {distance === null ? '—' : formatPercent(distance, 1)}
          </span>
        ))}
        {/* Repeats the close and MA pills, so it is hidden; search still reads the note. */}
        {note && <span className="row-note">{note}</span>}
      </span>
  );
  const changeCell = (
    <span id={cardLink ? `${id}-price` : undefined} className={`row-quote ${tone}`}>
      {!simple && <b>{formatPrice(item.close)}</b>}
      <span className="change-pill"><i className="change-sign">{changeSign}</i>{changeSign ? change.slice(1) : change}</span>
    </span>
  );
  const hotLine = hot && (
    <span className="row-hot" id={cardLink ? `${id}-hot` : undefined}>
      <span className="hot-state" data-state={hot.state}>{hot.state}</span>
      {hot.trending && <span className="hot-trending">Yahoo 熱搜</span>}
      <span className="hot-reason">{hot.text}</span>
    </span>
  );
  if (simple) return <a {...rowProps} {...linkProps}>{identity}{changeCell}{hotLine}</a>;
  const indicators = (
    <>
      {displayMode === 'default' ? compact ? defaultMetricCell : <>
        <span className="row-mas column-ma">
          <span className="sr-only">MA20 </span><MetricCell item={item} column="ma"/>
          {(shownPills.length > 0 || note) && defaultMetricCell}
        </span>
        <MetricCell item={item} column="rs" className="row-rs"/><MetricCell item={item} column="high"/><MetricCell item={item} column="ratio"/><MetricCell item={item} column="month"/>
      </> : (
        <ScreenerDisplayMetrics mode={displayMode} item={item} growth={growth} growthSourceFailed={growthSourceFailed} ema={shownPills.find(({ key }) => key === 'ema20')?.pill} />
      )}
      <span className="row-pe" aria-hidden={cardLink || undefined} title={unresolvedPeText ?? peDescription ?? undefined}>
        {cards && <small className="card-pe-label" aria-hidden="true">本益比</small>}
        {hasPe && pe ? (
          <>
            <span className="sr-only">{peDescription}</span>
            {ttmMissing ? (
              <span className="row-pe-none" aria-hidden="true">—</span>
            ) : pe.peTtmLoss || (pe.peTtm === null && pe.pe === null) ? (
              <span className="pe-loss" aria-hidden="true">虧損</span>
            ) : (
              <span className="pe-value" aria-hidden="true">{formatRatio(pe.peTtm ?? pe.pe)}</span>
            )}
            {(!quality || !pe.peLoss) && <small className="pe-basis" aria-hidden="true">{peBasis}</small>}
            {quality && <button type="button" className="row-profit-warning" title={quality.info} aria-label={quality.label}
              onClick={() => setShowProfit(true)}>{pe.peLoss ? '近四季 ⓘ' : pe.profitQuality?.nonOp ? '業外占比高' : '淨利率偏高'}</button>}
            {pe.peTtm !== null && pe.peLoss && (
              <small className="pe-other-basis" aria-hidden="true">年度虧損</small>
            )}
          </>
        ) : unresolvedPeText ? (
          <>
            <span className="sr-only">{unresolvedPeText}</span>
            <span className="row-pe-none" aria-hidden="true">{pePending ? '…' : '—'}</span>
          </>
        ) : compact ? (
          <span className="row-pe-none">—</span>
        ) : null}
      </span>
    </>
  );
  const cells = (
    <>
      {cards ? (
        <span className="screener-card-data" id={cardLink ? `${id}-data` : undefined}>
          {displayMode === 'default' && !shownPills.length && <span className="card-rs" title="相對強弱百分位">RS 百分位 {item.metrics?.rsRank ?? '—'}</span>}
          {indicators}
          <ScreenerSparkline symbol={item.symbol} changePct={item.changePct} />
        </span>
      ) : indicators}
      {changeCell}
      {hotLine}
    </>
  );
  if (!hasGrowthButton && !quality) return (
    <a {...rowProps} {...linkProps} aria-labelledby={cardLink ? `${id} ${id}-price ${id}-data ${id}-metrics${hot ? ` ${id}-hot` : ''}` : undefined}>
      {identity}{cells}
      {cardLink && <span hidden id={`${id}-metrics`}>
        {[displayMode === 'default' ? maLabel : '', unresolvedPeText ?? peDescription].filter(Boolean).join('；')}
      </span>}
    </a>
  );
  // Keep the chart link and the growth details buttons separate interactive targets.
  return (
    <div {...rowProps}>
      <a {...linkProps} className="screener-row-link" aria-label={`開啟 ${displayTicker(item.symbol)} ${visibleName} 圖表`}>{identity}</a>
      {cells}
      {showProfit && quality && (
        <ConsoleDialog title={quality.label} onClose={() => setShowProfit(false)}>
          <p>{quality.info}</p>
          <button type="button" className="ghost-button" onClick={() => setShowProfit(false)}>關閉</button>
        </ConsoleDialog>
      )}
      {growthDetail && (
        <ConsoleDialog title={`${displayTicker(item.symbol)} 成長率資料`} onClose={() => setGrowthDetail(undefined)}>
          {growthDetail.details.map((line, index) => <p key={index}>{line}</p>)}
          <button type="button" className="ghost-button" onClick={() => setGrowthDetail(undefined)}>關閉</button>
        </ConsoleDialog>
      )}
    </div>
  );
}
