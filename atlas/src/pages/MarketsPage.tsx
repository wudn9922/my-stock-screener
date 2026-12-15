import { PageFooterNote } from '../ui/PageFooterNote';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { OfficialAlerts } from '../ui/research/OfficialAlerts';
import { SecRadar } from '../ui/research/SecRadar';
import { useId, useMemo, useRef, useSyncExternalStore, type KeyboardEvent, type MouseEvent } from 'react';
import type { PageProps } from './pageProps';
import { ChartAttribution, ReportGate, TrendBadge } from './ReportGate';
import { MARKET_KEYS, type IndexStatus, type MarketKey, type Report } from '../report/schema';
import { LineTextCard } from '../ui/LineTextCard';
import { NewsDigestCard } from '../ui/NewsDigestCard';
import { BreadthCard } from '../ui/BreadthCard';
import { BreakoutCard } from '../ui/BreakoutCard';
import { BreakoutWarningCard } from '../ui/BreakoutWarningCard';
import { MarketWarningCard } from '../ui/MarketWarningCard';
import { MarginTemperatureCard } from '../ui/MarginTemperatureCard';
import { marketIndexTick } from '../chart/MarketTimeLabels';
import { MiniChart } from '../ui/MiniChart';
import { indicatorColors } from '../indicators/IndicatorRegistry';
import { formatDateTime, formatPercent, formatPrice, maDistance, maValue, toneClass } from '../ui/format';
import { serializeRoute } from '../app/routes';
import { useQuoteLoad } from '../ui/useLiveQuote';
import { TAIWAN_INDEX_EXCHANGES } from '../market-data/MarketProfile';
import { marketProxyAccess } from '../market-data/marketProxyAccess';
import { reportIndicatorDate, taiwanIndexObservation, usableTaiwanIndexQuote } from './taiwanIndexObservation';
import { awaitingIndexQuote, overseasIndexObservation } from './overseasIndexObservation';
import { marketIndexPeriods, useIndexMaParameters } from '../cloud/indexMaParameters';

export const MARKET_META: Record<MarketKey, { name: string; flag: string }> = {
  tw: { name: '台灣', flag: '🇹🇼' },
  jp: { name: '日本', flag: '🇯🇵' },
  kr: { name: '韓國', flag: '🇰🇷' },
  eu: { name: '歐洲', flag: '🇪🇺' },
  us: { name: '美國', flag: '🇺🇸' },
};

function singleMaPosition(index: Pick<IndexStatus, 'close' | 'maValues'> & { maList: readonly number[] }): string | null {
  if (index.maList.length !== 1) return null;
  const period = index.maList[0];
  const distance = maDistance(index.close, maValue(index.maValues, period));
  return distance === null ? null : `均線 MA${period}：${distance > 0 ? '在上方' : distance < 0 ? '在下方' : '持平'}`;
}

// The daily summary describes the report close, not the intraday quote on the card.
function marketSummary(text: string, indices: IndexStatus[]) {
  return text.replace(/^(.*)\n([ \t]*├[ \t]*)均線[:：].*\(.*\/1MA - (\d+)\)$/gm, (original, title: string, prefix: string, period: string) => {
    const index = indices.find(item => title.trim().endsWith(' ' + item.name) && item.maList[0] === Number(period));
    const position = index && singleMaPosition(index);
    return position ? `${title}\n${prefix}${position}` : original;
  });
}

function IndexCard({ index: reported, onOpen }: { index: IndexStatus; onOpen: () => void }) {
  // The report gives the last close; during the session the card follows the live refresh.
  const { data: live, failed } = useQuoteLoad(reported.symbol, true, true);
  const { status: access } = useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot);
  const updating = access === 'ready' && !live && !failed && awaitingIndexQuote(reported.symbol, reported.asOf, Date.now() / 1000);
  const indicatorDate = reportIndicatorDate(reported.asOf);
  const displayLive = Object.hasOwn(TAIWAN_INDEX_EXCHANGES, reported.symbol) ? usableTaiwanIndexQuote(reported.symbol, reported.asOf, live) : live;
  // The same index_configs MAs as the full index chart (report maList while loading or when the read fails).
  const maList = marketIndexPeriods(useIndexMaParameters(), reported.symbol, reported.maList);
  const quoted = displayLive?.quote ? { ...reported, close: displayLive.quote.price, changePct: displayLive.quote.changePercent } : reported;
  const index = { ...quoted, maList };
  // The daily trend, averages and score are one published observation. Do not combine
  // today's price with yesterday's average and present the result as either a live or report score.
  const indicatorClose = reported.close;
  const position = singleMaPosition({ ...index, close: indicatorClose });
  const observation = taiwanIndexObservation(reported.symbol, reported.asOf, displayLive)
    ?? overseasIndexObservation(reported.symbol, reported.asOf, displayLive);
  const observationId = useId();
  const tone = toneClass(index.changePct);
  // Phone and tablet draw ▲/▼ plus the unsigned value; the signed text stays for the desktop card.
  const change = formatPercent(index.changePct);
  const changeSign = /^[+-]/.test(change) ? change[0] : '';
  const changeValue = changeSign ? change.slice(1) : change;
  const open = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    onOpen();
  };
  const href = serializeRoute({ page: 'chart', symbol: index.symbol, tf: '1D' });
  return (
    <article className="card index-card" aria-label={index.name}>
      <a className="index-card-link" aria-describedby={observation ? observationId : undefined} href={href} onClick={open} aria-label={`${index.name}，開啟完整圖表`}>
      <div className="index-card-head">
        <div className="index-card-name">
          <b>{index.name}</b>
          <small>{index.symbol}</small>
        </div>
        <div className={`index-card-quote ${tone}`}>
          <b>{formatPrice(index.close)}</b>
          <span className="index-card-change"><i className="index-card-sign">{changeSign}</i>{changeValue}</span>
          {observation && <small id={observationId} className="index-card-live index-card-observation" data-testid="index-observation" aria-live="polite">{updating ? `更新中 · 上次${observation}` : observation}</small>}
        </div>
      </div>
      <TrendBadge trend={index.trend} label={index.trendLabel} />
      <small className="index-card-observation index-indicator-date">{indicatorDate}</small>
      </a>
      <MiniChart symbol={index.symbol} ariaLabel={`${index.name} 日 K 圖`} height={244} tickMarkFormatter={marketIndexTick} maPeriods={index.maList} marketAxisPrice={index.close} marketAxisChange={index.changePct} interactive showVolume live />
      <div className="index-card-foot">
        <span className="ma-legend">
          {index.maList.length ? (
            index.maList.map((period, i) => {
              const distance = maDistance(indicatorClose, maValue(index.maValues, period));
              return (
                <span key={period} className="ma-chip">
                  <i style={{ background: indicatorColors[i % indicatorColors.length] }} aria-hidden="true" />
                  <span className="ma-chip-label"><span className="ma-chip-prefix">距 </span>MA{period}</span>
                  {distance !== null && <em className={toneClass(distance)}>{formatPercent(distance, 1)}</em>}
                </span>
              );
            })
          ) : (
            <span className="muted-text">未設定均線（顯示預設 EMA20）</span>
          )}
        </span>
        <span className="index-score">
          {position ? <b>{position}</b> : <>
            {index.scoreLabel && <b>{index.scoreLabel}</b>}
            {index.score !== null && index.scoreMax ? ` ${index.score > 0 ? '+' : ''}${index.score}/${index.scoreMax}` : ''}
          </>}
        </span>
      </div>
    </article>
  );
}

function sourceSummary(indices: readonly IndexStatus[]) {
  const sources = [...new Set(indices.map((index) => index.source).filter(Boolean))];
  const asOf = indices
    .map((index) => index.asOf)
    .filter((value): value is string => !!value)
    .sort()
    .at(-1);
  return { sources, asOf };
}

function MarketView({ report, market, openChart }: { report: Report; market: MarketKey } & Pick<PageProps, 'openChart'>) {
  const data = report.markets.find((entry) => entry.key === market);
  const meta = MARKET_META[market];
  const { sources, asOf } = sourceSummary(data?.indices ?? []);
  const summaryDates = [...new Set(data?.indices.map(index => index.asOf).filter(Boolean).map(date => formatDateTime(date, false)))];
  const counts = useMemo(() => {
    const out = { bull: 0, bear: 0, other: 0 };
    for (const index of data?.indices ?? [])
      if (index.trend === 'bull') out.bull++;
      else if (index.trend === 'bear') out.bear++;
      else out.other++;
    return out;
  }, [data]);
  if (!data)
    return (
      <div className="page-state empty" role="status">
        <b>{meta.name}市場今日沒有資料</b>
        <p>報告未包含此市場，請切換其他市場或稍後再看。</p>
      </div>
    );
  return (
    <div className="markets-layout">
      <section className="markets-main" aria-label={`${data.name || meta.name}指數`}>
        <div className="section-bar">
          <h2>
            {data.name || meta.name}主要指數
            <span className="count-pill">{data.indices.length}</span>
          </h2>
          {data.indices.length > 0 && (
            <span className="breadth" aria-label={`多頭 ${counts.bull}、空頭 ${counts.bear}、中性 ${counts.other}`}>
              <span className="trend-dot bull" />多 {counts.bull}
              <span className="trend-dot bear" />空 {counts.bear}
              {counts.other > 0 && (
                <>
                  <span className="trend-dot neutral" />中性 {counts.other}
                </>
              )}
            </span>
          )}
        </div>
        {data.indices.length ? (
          <div className="index-grid">
            {data.indices.map((index) => (
              <IndexCard
                key={index.symbol}
                index={index}
                onOpen={() => openChart({ symbol: index.symbol, name: index.name, tf: '1D' })}
              />
            ))}
          </div>
        ) : (
          <p className="muted-text">此市場沒有啟用的指數。</p>
        )}
        {market === 'tw' && <MarginTemperatureCard />}
      </section>
      <aside className="markets-side">
        {(market === 'tw' || market === 'us') && (
          <>
            <MarketWarningCard key={market} market={market} />
            <BreakoutWarningCard key={`bw-${market}`} market={market} />
            <BreakoutCard market={market} />
            <BreadthCard market={market} />
          </>
        )}
        <LineTextCard title={`${data.flag || meta.flag} ${data.name || meta.name} LINE 摘要`}
          text={marketSummary(data.lineText, data.indices)}
          reportDate={summaryDates.join('、') || formatDateTime(report.reportDate, false)} />
        {market === 'us' && <NewsDigestCard />}
        <HelpDisclosure label="資料來源">
          <p>資料來源：{sources.length ? sources.join('、') : '每日量化報告'}
          {asOf ? ` · 資料時間 ${formatDateTime(asOf)}` : ''}</p>
        </HelpDisclosure>
      </aside>
    </div>
  );
}

export default function MarketsPage({ report, reload, navigate, openChart, market }: PageProps & { market: MarketKey }) {
  const tabRefs = useRef<Partial<Record<MarketKey, HTMLButtonElement | null>>>({});
  function moveTab(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    let next: MarketKey;
    switch (event.key) {
      case 'ArrowRight': next = MARKET_KEYS[(index + 1) % MARKET_KEYS.length]; break;
      case 'ArrowLeft': next = MARKET_KEYS[(index + MARKET_KEYS.length - 1) % MARKET_KEYS.length]; break;
      case 'Home': next = MARKET_KEYS[0]; break;
      case 'End': next = MARKET_KEYS[MARKET_KEYS.length - 1]; break;
      default: return;
    }
    event.preventDefault();
    tabRefs.current[next]?.focus();
    if (next !== market) navigate({ page: 'markets', market: next });
  }
  return (
    <div className="page markets-page">
      <div className="page-head">
        <div>
          <h2 className="page-title">大盤</h2>
          {report.status === 'ok' && (
            <PageFooterNote><p className="page-sub">
              報告日 {formatDateTime(report.report.reportDate, false)}
              {report.report.generatedAt ? ` · 產生於 ${formatDateTime(report.report.generatedAt)}` : ''}
            </p></PageFooterNote>
          )}
        </div>
      </div>
      <div className="tabs market-tabs" role="tablist" aria-label="市場">
        {MARKET_KEYS.map((key, index) => {
          const entry = report.status === 'ok' ? report.report.markets.find((m) => m.key === key) : undefined;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              ref={(button) => { tabRefs.current[key] = button; }}
              id={`market-tab-${key}`}
              aria-controls="markets-active-panel"
              aria-selected={market === key}
              tabIndex={market === key ? 0 : -1}
              onKeyDown={(event) => moveTab(event, index)}
              className={market === key ? 'active' : ''}
              onClick={() => navigate({ page: 'markets', market: key })}
            >
              <span aria-hidden="true" className="flag">{entry?.flag || MARKET_META[key].flag}</span>
              {MARKET_META[key].name}
            </button>
          );
        })}
      </div>
      <div role="tabpanel" id="markets-active-panel" aria-labelledby={`market-tab-${market}`}>
        <ReportGate report={report} reload={reload}>
          {(data) => <MarketView report={data} market={market} openChart={openChart} />}
        </ReportGate>
        {market === 'tw' && <OfficialAlerts/>}
        {market === 'us' && <SecRadar/>}
      </div>
      <footer className="page-foot">
        <HelpDisclosure label="行情備註">延遲行情，僅供研究參考，非投資建議。</HelpDisclosure>
        <ChartAttribution />
      </footer>
    </div>
  );
}
