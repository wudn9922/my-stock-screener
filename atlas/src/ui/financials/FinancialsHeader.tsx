import { StockHeaderSymbol } from '../StockHeaderIdentity';
import { getMarketProfile } from '../../market-data/MarketProfile';
import { useEffect, useState, type ReactNode } from 'react';
import { ChevronLeft, Info } from 'lucide-react';
import type { FinancialHistory, PeriodKind } from '../../fundamentals/FinancialHistory';
import type { FinancialsDisplayMode, FinancialsPart } from '../../app/routes';
import { SymbolSearch, type LocalSymbol, type SearchResult } from '../SymbolSearch';
import { StockSubTabs, StockTabs, type StockView } from '../StockTabs';
import { displayTicker, formatPrice, formatPercent, toneClass } from '../format';
import { adrRatioText, type TwAdrListing } from '../../fundamentals/adrListings';
import { issueText, revisionText } from './financialsView';
import { LEVEL_TEXT } from './qualityLabels';
import { FinancialNote } from './FinancialNote';
import { useLiveQuote } from '../useLiveQuote';
import { isLiveSymbol } from '../../market-data/LiveQuotes';
import { quoteStatus } from '../../market-data/quoteStatus';
import '../stockHeader.css';

const PARTS = [{ id: 'overview', label: '總覽' }, { id: 'reports', label: '財報' }, { id: 'valuation', label: '估值' }] as const;

export interface FinancialsHeaderProps {
  symbol: string | undefined;
  name: string | null;
  history: FinancialHistory | null;
  kind: PeriodKind;
  /** The issuer reports twice a year: the second period choice reads 半年. */
  halfYearly?: boolean;
  showQuarterly: boolean;
  /** Futu spells US share classes with a dot (BRK.B). */
  futuSymbol: string | null;
  mode: FinancialsDisplayMode;
  /** null: no company reports here, so no sub-pages. */
  part: FinancialsPart | null;
  onPart: (part: FinancialsPart) => void;
  localSymbols: readonly LocalSymbol[];
  /** Taiwan listing of the ADR being viewed: the header links to its financials. */
  homeListing?: TwAdrListing | null;
  commonActions?: ReactNode;
  /** Returns to the chart page, optionally in its 籌碼／分析 view. */
  onBack: (view?: StockView) => void;
  onExit: () => void;
  /** The chart page offers 籌碼／分析 views (site build); otherwise only 「K線｜財務」. */
  stockViews?: boolean;
  onKind: (kind: PeriodKind) => void;
  onMode: (mode: FinancialsDisplayMode) => void;
  onSymbol: (result: SearchResult) => void;
  onHomeListing?: (listing: TwAdrListing) => void;
}

type ArchivedClose = NonNullable<Awaited<ReturnType<typeof import('../../app/dataSources')['getArchivedClose']>>>;

/** 「收盤 12/22」; a close from another year keeps its year. */
export function archivedCloseLabel(day: string, today = new Date()): string {
  return `收盤 ${(day.startsWith(`${today.getFullYear()}-`) ? day.slice(5) : day).replaceAll('-', '/')}`;
}

function useArchivedClose(symbol: string | undefined): ArchivedClose | null {
  const [value, setValue] = useState<{ symbol: string; close: ArchivedClose | null }>();
  useEffect(() => {
    if (!symbol || !isLiveSymbol(symbol)) return;
    const abort = new AbortController();
    void import('../../app/dataSources').then(module => module.getArchivedClose(symbol, abort.signal))
      .then(close => { if (!abort.signal.aborted) setValue({ symbol, close }); })
      .catch(() => undefined); // The header then keeps 「報價暫未取得」.
    return () => abort.abort();
  }, [symbol]);
  return value?.symbol === symbol ? value?.close ?? null : null;
}

export function FinancialsHeader({
  symbol, name, history, kind, halfYearly = false, showQuarterly, futuSymbol, mode, part, onPart, localSymbols, homeListing, commonActions, onBack, onExit, stockViews = false, onKind, onMode, onSymbol, onHomeListing,
}: FinancialsHeaderProps) {
  const [searching, setSearching] = useState(!symbol);
  const [qualityOpen, setQualityOpen] = useState(false);
  const ticker = symbol ? displayTicker(symbol) : null;
  const market = getMarketProfile(symbol);
  const snapshot = useLiveQuote(symbol ?? '', !!symbol && isLiveSymbol(symbol));
  const quote = snapshot?.quote;
  const validQuote = quote && quote.symbol === symbol && quote.price > 0 && Number.isFinite(quote.price) &&
    quote.asOf > 0 && quote.asOf <= Date.now() / 1000 && quote.dataState !== 'simulated' ? quote : null;
  const archived = useArchivedClose(symbol);
  const change = validQuote && Number.isFinite(validQuote.changePercent) ? validQuote.changePercent : null;
  const quoteLabel = symbol && validQuote ? quoteStatus(symbol, validQuote) : null;
  const shortQuoteLabel = quoteLabel?.replace(/^已收盤 · 最後成交 /, '收盤 ')
    .replace(/^已收盤 · 尚待收盤價（最近報價 (.+)）$/, '待收盤 $1')
    .replace(' · 更新於 ', ' ');

  const marketLabel = !symbol ? undefined : market.market === 'TW' ? market.exchange === 'TWSE' ? '上市' : '上櫃' : '美股';
  const level = history?.quality.level ?? null;
  // The provider rates historical coverage and quality, not the completeness of the most recent quarter.
  const historyLabel = level ? LEVEL_TEXT[level] : '未評定';
  const issues = history?.quality.issues ?? [];
  const visibleIssues = issues;
  const visibleRevisions = history?.quality.revisions ?? [];
  return (
    <header className="fin-head">
      <div className="ws-header ws-header-compact fin-stock-header">
        <div className="ws-title-row fin-head-main">
          <button type="button" className="icon-button ws-back fin-back" onClick={symbol ? onExit : () => onBack()} aria-label={symbol ? '返回' : '回到圖表'}>
            <ChevronLeft size={22} aria-hidden="true" />
          </button>
          <StockHeaderSymbol compact ticker={ticker ?? undefined} suffix={symbol?.slice(ticker?.length ?? 0)}
            name={name && symbol && name.toUpperCase() !== symbol && name !== ticker ? name : undefined}
            market={marketLabel} className="fin-title" open={searching} controls="fin-symbol-search" onSearch={() => setSearching(value => !value)} />
          {commonActions}
        </div>
        {symbol && <div className="fin-header-quote" data-testid="financials-header-quote">
          {validQuote ? <>
            <span className="fin-quote-figures">
              <strong>{formatPrice(validQuote.price)}</strong>
              {change !== null && <span className={toneClass(change)}>{formatPercent(change)}</span>}
            </span>
            <small title={quoteLabel ?? undefined}>{shortQuoteLabel}</small>
          </> : archived ? <>
            <span className="fin-quote-figures">
              <strong>{formatPrice(archived.close)}</strong>
              {archived.changePercent !== null && <span className={toneClass(archived.changePercent)}>{formatPercent(archived.changePercent)}</span>}
            </span>
            <small title={`日 K 封存收盤 ${archived.day}，非即時報價`}>{archivedCloseLabel(archived.day)}</small>
          </> : <small>報價暫未取得</small>}
        </div>}
        {symbol && (
          <div className="ws-stock-controls stock-page-controls">
            <StockTabs active="financials" tabs={stockViews ? undefined : ['chart', 'financials']}
              onSelect={tab => tab !== 'financials' && onBack(tab)} />
          </div>
        )}
      </div>
      {part && <div className="stock-subtabs-row"><StockSubTabs label="財務項目" testId="financials-part" items={PARTS} active={part} onSelect={onPart} /></div>}
      {part === 'reports' && <div className="fin-head-row">
        <div className="fin-head-tools">
            {(futuSymbol || homeListing && onHomeListing) && (
              <FinancialNote label="其他財報查詢" className="fin-other-queries">
                {futuSymbol && (
                  <div className="fin-outbound-row">
                    <a className="fin-futu-link" href={`https://www.futunn.com/stock/${encodeURIComponent(futuSymbol)}-US`} target="_blank" rel="noopener noreferrer">在富途網頁查看財報</a>
                    <a className="fin-futu-link" href={`ftnn://quote/2/${encodeURIComponent(futuSymbol)}/`}>在富途 App 開啟</a>
                  </div>
                )}
                {homeListing && onHomeListing && (
                  <p className="fin-home-listing">
                    也可查看{' '}
                    <button type="button" className="fin-home-link" title={`${homeListing.twName}（台股）`} onClick={() => onHomeListing(homeListing)}>
                      {homeListing.tw}（台股）財報
                    </button>
                    <span className="fin-home-ratio">{adrRatioText(homeListing)}</span>
                  </p>
                )}
              </FinancialNote>
            )}
            {history && level && (
              <button
                type="button"
                className={`fin-quality ${level}`}
                aria-expanded={qualityOpen}
                aria-controls="fin-quality-details"
                onClick={() => setQualityOpen((open) => !open)}
                title="資料品質說明"
              >
                <Info size={12} aria-hidden="true" />
                {historyLabel}
              </button>
            )}
        </div>
        {showQuarterly && (
          <div className="segmented compact" role="group" aria-label="期間">
            {(
              [
                ['annual', '年度'],
                ['quarterly', halfYearly ? '半年' : '季度'],
              ] as const
            ).map(([value, label]) => (
              <button key={value} type="button" className={kind === value ? 'active' : ''} aria-pressed={kind === value} onClick={() => onKind(value)}>
                {label}
              </button>
            ))}
          </div>
        )}
        <div className="segmented compact" role="group" aria-label="顯示方式">
          {(
            [
              ['chart', '圖表'],
              ['table', '表格'],
            ] as const
          ).map(([value, label]) => (
            <button key={value} type="button" className={mode === value ? 'active' : ''} aria-pressed={mode === value} onClick={() => onMode(value)}>
              {label}
            </button>
          ))}
        </div>
      </div>}
      {searching && (
        <div className="fin-search" id="fin-symbol-search">
          <SymbolSearch
            mode="dropdown"
            autoFocus={!!symbol}
            localSymbols={localSymbols}
            onSelect={(result) => {
              setSearching(false);
              onSymbol(result);
            }}
          />
        </div>
      )}
      {part === 'reports' && qualityOpen && history && (
        <div className="fin-quality-panel" id="fin-quality-details" role="note">
          <p>
            <b>歷史資料評級：{historyLabel}</b>
            {`：年度 ${history.annual.end.length} 期、季度 ${history.quarterly.end.length} 期。這項評級不代表當季欄位齊全。`}
          </p>
          {visibleIssues.length ? (
            <ul>
              {visibleIssues.map((code) => (
                <li key={code}>{issueText(code)}</li>
              ))}
            </ul>
          ) : (
            <p>沒有其他已標記的品質問題。</p>
          )}
          {visibleRevisions.length > 0 && (
            <>
              <p className="fin-revisions-title">修訂紀錄（最近 {Math.min(5, visibleRevisions.length)} 筆）</p>
              <ul>
                {visibleRevisions
                  .slice(-5)
                  .reverse()
                  .map((revision) => (
                    <li key={`${revision.kind}|${revision.period}|${revision.end}|${revision.field}|${revision.seen ?? ''}`}>{revisionText(history, revision)}</li>
                  ))}
              </ul>
            </>
          )}
        </div>
      )}
    </header>
  );
}
