import { useLayoutEffect, useMemo, useState, type MouseEvent } from 'react';
import { createPortal } from 'react-dom';
import { chartList } from '../app/listContext';
import { usePageActive } from '../app/pageActivity';
import { serializeRoute, type Route } from '../app/routes';
import { breakoutDistanceText, CHART_PATTERN_LABELS, nearBreakouts, type NearBreakout } from '../report/chartPatterns';
import type { GroupItem } from '../report/schema';
import type { UniverseMarketKey } from '../report/universe';
import { displayTicker, formatDateTime, formatPercent, formatPrice, stockDisplayName, toneClass } from '../ui/format';
import { PageFooterNote } from '../ui/PageFooterNote';
import { PageState } from '../ui/PageState';
import { useChartPatterns } from '../ui/useChartPatterns';
import { useCompactLayout } from '../ui/useCompactLayout';
import { BreakoutSpark } from './BreakoutSpark';
import type { PageProps } from './pageProps';
import { useUniverse } from './useScreenerSources';
import './near-breakouts.css';

type ScreenerRoute = Extract<Route, { page: 'screener' }>;
type Sort = 'near' | 'strong';
type Row = NearBreakout & { item?: GroupItem; changePct?: number | null };
const MARKETS = [['TW', '台股'], ['US', '美股']] as const;
const SORTS = [['near', '最接近'], ['strong', '最強勢']] as const;
const plainClick = (event: MouseEvent) => !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey);

/** The two halves of 選股: the condition screener and the ready-made 快突破 list. Phones and tablets show it beside the page title. */
export function ScreenerViewNav({ near, filterRoute, navigate }: { near: boolean; filterRoute: ScreenerRoute; navigate: PageProps['navigate'] }) {
  const compact = useCompactLayout();
  const active = usePageActive();
  const [titleSlot, setTitleSlot] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => setTitleSlot(document.getElementById('site-title-nav')), []);
  const tabs = [['篩選', filterRoute, !near], ['快突破', { page: 'screener', view: 'near' }, near]] as const;
  const nav = <nav className="market-section-nav screener-view-nav" aria-label="選股分頁">
    {tabs.map(([label, route, current]) => <a key={label} href={serializeRoute(route)} className={current ? 'active' : ''}
      aria-current={current ? 'page' : undefined} onClick={event => {
        if (!plainClick(event)) return;
        event.preventDefault();
        if (!current) navigate(route);
      }}>{label}</a>)}
  </nav>;
  if (!compact) return nav;
  return titleSlot && active ? createPortal(nav, titleSlot) : null;
}

export function sortNear(rows: readonly Row[], sort: Sort): Row[] {
  // The source order is already the closest first; equal strength keeps it.
  return sort === 'near' ? [...rows] : [...rows].sort((a, b) => (b.item?.metrics?.rsRank ?? -1) - (a.item?.metrics?.rsRank ?? -1));
}

function StockRow({ row, onOpen }: { row: Row; onOpen: () => void }) {
  const { symbol, item, level } = row;
  const rs = item?.metrics?.rsRank;
  const name = item ? stockDisplayName(symbol, item.name) : '';
  return <li><a className="near-row" href={serializeRoute({ page: 'chart', symbol, tf: '1D' })} onClick={event => {
    if (!plainClick(event)) return;
    event.preventDefault();
    onOpen();
  }}>
    <span className="near-id">
      <span className="near-name"><b>{displayTicker(symbol)}</b>{name !== symbol && <span>{name}</span>}</span>
      <small>{CHART_PATTERN_LABELS[row.pattern]}{rs != null && ` · RS ${rs}`}</small>
    </span>
    <BreakoutSpark symbol={symbol} level={level} />
    <span className="near-price">
      <b>{formatPrice(row.close)}</b>
      <small className={toneClass(row.changePct)}>{formatPercent(row.changePct ?? null)}</small>
    </span>
    <span className="near-gap">
      <b className={row.close !== undefined && row.close > level ? 'up' : undefined}>{breakoutDistanceText(row)}</b>
      <small><span className="sr-only">突破價 </span>{formatPrice(level)}</small>
    </span>
  </a></li>;
}

/** 快突破: one row per stock whose close is just under its pattern's breakout price. Wide screens show both markets. */
export function NearBreakoutList({ market, navigate, openChart }: { market: UniverseMarketKey } & Pick<PageProps, 'navigate' | 'openChart'>) {
  const [attempt, setAttempt] = useState(0);
  const [sort, setSort] = useState<Sort>('near');
  const compact = useCompactLayout();
  const file = useChartPatterns(true, attempt);
  const { state: universe } = useUniverse('TW');
  const lists = useMemo(() => {
    const markets = universe.status === 'ok' ? universe.universe.markets : {};
    return MARKETS.map(([key, label]) => {
      const items = new Map(markets[key]?.items.map(item => [item.symbol, item]));
      const sameDayClose = (symbol: string) => {
        const item = items.get(symbol);
        return item?.asOf === file?.[key]?.asOf ? item?.close : undefined;
      };
      const rows = nearBreakouts(file, key, sameDayClose).map(row => {
        const item = items.get(row.symbol);
        return { ...row, item, changePct: row.close !== undefined && sameDayClose(row.symbol) === row.close ? item?.changePct : null };
      });
      return { key, label, asOf: file?.[key]?.asOf, rows: sortNear(rows, sort) };
    });
  }, [file, universe, sort]);
  if (file === undefined) return <PageState kind="loading" title="載入中…" />;
  if (file === null) return <PageState kind="error" title="快突破清單暫時無法取得" onRetry={() => setAttempt(value => value + 1)} />;
  const shown = compact ? lists.filter(list => list.key === market) : lists;
  return <div className="near-breakouts">
    <div className="near-head">
      {compact && <div className="near-switch" role="group" aria-label="市場">
        {lists.map(({ key, label, rows }) => <button key={key} type="button" className={key === market ? 'active' : ''} aria-pressed={key === market}
          onClick={() => navigate({ page: 'screener', view: 'near', market: key === 'US' ? 'us' : 'tw' }, { replace: true })}>{label} {rows.length}</button>)}
      </div>}
      <div className="near-switch near-sort" role="group" aria-label="排序">
        {SORTS.map(([key, label]) => <button key={key} type="button" className={key === sort ? 'active' : ''} aria-pressed={key === sort}
          onClick={() => setSort(key)}>{label}</button>)}
      </div>
    </div>
    <div className="near-markets">
      {shown.map(({ key, label, asOf, rows }) => <section key={key} aria-label={`${label}快突破`}>
        <h3>{!compact && <b>{label} {rows.length} 檔</b>}{asOf && <span>{formatDateTime(asOf, false)} 收盤</span>}</h3>
        {rows.length === 0 ? <p className="near-empty">{asOf ? '今天沒有快突破的股票' : '資料尚未產生'}</p> : <>
          <div className="near-columns" aria-hidden="true"><span>股票</span><span>近 60 日</span><span>收盤</span><span>距突破價</span></div>
          <ol>{rows.map(row => <StockRow key={row.symbol} row={row} onOpen={() => openChart({
            symbol: row.symbol, name: row.item?.name,
            list: chartList(`${label}快突破`, rows.map(entry => ({ symbol: entry.symbol, name: entry.item?.name }))),
          })} />)}</ol>
        </>}
      </section>)}
    </div>
    <PageFooterNote><p>虛線是突破價。每天收盤後更新，只列收盤價離突破價很近（不到平常半天的波動幅度）的股票。</p></PageFooterNote>
  </div>;
}
