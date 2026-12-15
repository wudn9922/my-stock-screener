import { ChevronDown, Search, Share, Star, X } from 'lucide-react';
import type { ReactNode } from 'react';
import { IconButton } from './IconButton';
import './stockHeader.css';

export function stockSearchLabel(ticker?: string) {
  return ticker ? `切換股票（目前 ${ticker}）` : '搜尋其他股票';
}

/** Same identity and action controls on chart, financials, volume and research; each route owns its data row. */
export function StockHeaderSymbol({ ticker, suffix, name, market, compact, open, controls, onSearch, chart, className }: {
  ticker?: string; suffix?: string; name?: string | null; market?: string; compact?: boolean; open?: boolean;
  controls?: string; onSearch?: () => void; chart?: boolean; className?: string;
}) {
  const meta: ReactNode = <><span className="ws-symbol-name" title={name ?? undefined}>{name ?? market}</span>
    {market && <span className="ws-market-tag">{market}</span>}</>;
  const Glyph = open ? X : onSearch ? Search : ChevronDown;
  return <button type="button" className={`ws-symbol ${className ?? ''}`} aria-label={open ? '關閉搜尋' : stockSearchLabel(ticker && ticker + (suffix ?? ''))}
    title="搜尋並切換股票" aria-expanded={open} aria-controls={controls} onClick={onSearch}>
    <span className="ws-symbol-text">
      <b data-testid={chart ? 'active-symbol' : undefined}>{ticker ?? '財報分析'}{suffix && <span className="ws-ticker-suffix">{suffix}</span>}</b>
      {compact ? meta : <small>{meta}</small>}
    </span>
    <Glyph size={compact ? 15 : 16} className="ws-symbol-icon" aria-hidden="true" />
  </button>;
}

export function StockHeaderStar({ symbol, inList, open, ready, onOpen }: {
  symbol: string; inList: boolean; open: boolean; ready: boolean; onOpen: () => void;
}) {
  return <button type="button" className={`icon-button ws-list-star ${inList ? 'active' : ''}`}
    aria-label={inList ? `已在清單中，管理 ${symbol} 的清單` : `加入清單：${symbol}`}
    title={inList ? '已在清單中（點選管理）' : '加入清單'} aria-haspopup="dialog" aria-expanded={open}
    data-testid="list-star" disabled={!ready} onClick={onOpen}>
    <Star size={22} fill={inList ? 'currentColor' : 'none'} strokeWidth={1.8} aria-hidden="true" />
  </button>;
}

export function StockHeaderShare({ onShare, inMenu = false }: { onShare: () => void; inMenu?: boolean }) {
  if (inMenu) return <button type="button" className="ghost-button ws-share-link" onClick={onShare}>
    <Share size={16} strokeWidth={1.8} aria-hidden="true" />分享個股連結
  </button>;
  return <IconButton label="分享個股連結" onClick={onShare}><Share size={21} strokeWidth={1.8} aria-hidden="true" /></IconButton>;
}

export async function shareStockLink(title: string, url: string, onNotice: (text: string) => void) {
  if (typeof navigator.share === 'function') {
    try {
      await navigator.share({ title, url });
    } catch (error) {
      if ((error as Error | undefined)?.name !== 'AbortError') onNotice('無法開啟分享，請從網址列複製連結。');
    }
    return;
  }
  try {
    await navigator.clipboard.writeText(url);
    onNotice('已複製個股連結');
  } catch {
    onNotice('無法複製連結，請從網址列複製。');
  }
}
