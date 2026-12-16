import { stockDisplayName } from './format';
import { useEffect, useRef, useState } from 'react';
import { getPeFigures, type PeFigures } from '../app/dataSources';
import { usePageActive } from '../app/pageActivity';
import { loadPeRiverFile, type PeRiverFile } from '../fundamentals/peRiverRank';
import { liveQuotes } from '../market-data/LiveQuotes';
import type { Quote } from '../market-data/MarketDataProvider';
import { getMarketProfile, unsupportedMainlandSymbol } from '../market-data/MarketProfile';
import { loadUniverse } from '../report/universe';
import type { GroupItem } from '../report/schema';
import { displayTicker, formatPe, formatPercent, formatPrice, toneClass } from './format';

export function figuresForSymbol(pe: { symbol: string; result: PeFigures } | undefined, symbol: string) {
  return pe?.symbol === symbol ? pe.result : undefined;
}

type Row = { symbol: string; name: string };
type Source = { items: Map<string, GroupItem>; river: PeRiverFile | null };
const capFormat = new Intl.NumberFormat('zh-TW', { notation: 'compact', maximumFractionDigits: 2 });

/** Prices may refresh every minute; cap and RS are the published universe observations, not live estimates. */
export function WatchlistDetailTable({ rows, onOpen }: { rows: Row[]; onOpen: (row: Row) => void }) {
  const [sources, setSources] = useState<Partial<Record<'TW' | 'US', Source>>>({});
  const active = usePageActive();
  const markets = [
    ...new Set(
      rows.filter((r) => !unsupportedMainlandSymbol(r.symbol)).map((r) => getMarketProfile(r.symbol).market),
    ),
  ]
    .sort()
    .join(',');
  useEffect(() => {
    if (!active || !markets) return;
    let current = true;
    const universe = loadUniverse();
    for (const market of ['TW', 'US'] as const) {
      if (!markets.split(',').includes(market)) continue;
      void Promise.all([universe, loadPeRiverFile(market)]).then(([data, river]) => {
        if (!current) return;
        const items = new Map(
          (data.status === 'ok' ? (data.universe.markets[market]?.items ?? []) : []).map((i) => [
            i.symbol,
            i,
          ]),
        );
        setSources((prior) => ({ ...prior, [market]: { items, river } }));
      });
    }
    return () => {
      current = false;
    };
  }, [active, markets]);
  return (
    <section className="wb-detail" aria-label="行情明細">
      <div tabIndex={0} className="wb-detail-scroll" aria-label="行情明細表，可左右捲動">
        <table>
          <caption className="sr-only">自選行情明細</caption>
          <thead>
            <tr>
              {['股票', '價格', '漲跌幅', '市值', '本益比（近四季）', '歷史本益比位置', 'RS 百分位'].map(
                (h) => (
                  <th key={h} scope="col">
                    {h}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <DetailRow
                key={row.symbol}
                row={row}
                active={active}
                source={sources[getMarketProfile(row.symbol).market]}
                onOpen={onOpen}
              />
            ))}
          </tbody>
        </table>
      </div>
      <small>
        可左右滑動比較；市值、RS 取自全市場快照，歷史本益比位置為個股自身百分位。— 表示無可用資料。
      </small>
    </section>
  );
}

function DetailRow({
  row,
  active,
  source,
  onOpen,
}: {
  row: Row;
  active: boolean;
  source?: Source;
  onOpen: (r: Row) => void;
}) {
  const ref = useRef<HTMLTableRowElement>(null);
  const [visible, setVisible] = useState(false);
  const [quote, setQuote] = useState<Quote>();
  const [pe, setPe] = useState<{ symbol: string; result: PeFigures }>();
  const unsupported = unsupportedMainlandSymbol(row.symbol);
  const item = source?.items.get(row.symbol),
    profile = getMarketProfile(row.symbol);
  const price = quote?.price ?? item?.close ?? null,
    pct = quote?.changePercent ?? item?.changePct;
  const river = source?.river?.items[row.symbol];
  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === 'undefined') {
      setVisible(true);
      return;
    }
    const io = new IntersectionObserver((es) => setVisible(es.some((e) => e.isIntersecting)));
    io.observe(ref.current);
    return () => io.disconnect();
  }, []);
  useEffect(() => {
    if (active && visible && !unsupported)
      return liveQuotes().subscribe(row.symbol, (v) => {
        if (v.quote) setQuote(v.quote);
      });
  }, [active, visible, unsupported, row.symbol]);
  useEffect(() => {
    if (!active || !visible || unsupported) return;
    let current = true;
    void getPeFigures(row.symbol, price).then((result) => {
      if (current) setPe({ symbol: row.symbol, result });
    });
    return () => {
      current = false;
    };
  }, [active, visible, unsupported, row.symbol, price]);
  const figures = figuresForSymbol(pe, row.symbol);
  const displayName = stockDisplayName(row.symbol, row.name !== row.symbol ? row.name : (item?.name !== row.symbol ? item?.name : null) ?? '');
  const quoteDate = quote
    ? new Intl.DateTimeFormat('zh-TW', {
        timeZone: profile.timezone,
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hourCycle: 'h23',
      }).format(quote.asOf * 1000)
    : item?.asOf
      ? '快照 ' + item.asOf
      : '';
  return (
    <tr ref={ref}>
      <th scope="row">
        {unsupported ? (
          row.name
        ) : (
          <a
            href={'?page=chart&symbol=' + encodeURIComponent(row.symbol)}
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
              e.preventDefault();
              onOpen(row);
            }}
          >
            {displayTicker(row.symbol)}
            <small title={displayName}>{displayName}</small>
          </a>
        )}
      </th>
      <td>
        {formatPrice(price)}
        <small>{quoteDate}</small>
      </td>
      <td className={toneClass(pct)}>{formatPercent(pct)}</td>
      <td title={item?.asOf ?? ''}>
        {item?.profile?.marketCap != null
          ? capFormat.format(item.profile.marketCap) + ' ' + profile.currency
          : '—'}
      </td>
      <td title={figures?.reason ?? figures?.source ?? ''}>
        {formatPe(figures?.peTtm, figures?.peTtmLoss ?? false)}
      </td>
      <td title={source?.river?.priceThrough ?? ''}>
        {river ? 'P' + river[0] : '—'}
        {river?.[1] === 1 && <small>歷史偏短</small>}
      </td>
      <td title={item?.asOf ?? ''}>{item?.metrics?.rsRank ?? '—'}</td>
    </tr>
  );
}
