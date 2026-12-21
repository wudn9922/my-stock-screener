import { useEffect, useState, type ReactNode } from 'react';
import { ChevronLeft, Expand, Minimize2, SlidersHorizontal, ZoomIn, ZoomOut } from 'lucide-react';
import type { CandleWorkspaceParts } from '../ui/DrawableCandleChart';
import { DrawingToolGlyph, DrawingToolPicker } from '../ui/DrawingToolPicker';
import { IconButton } from '../ui/IconButton';
import { ConsoleDialog } from '../ui/ConsoleDialog';
import { useChartFocus } from '../ui/useChartFocus';
import { useCompactLayout } from '../ui/useCompactLayout';
import { useDialogFocus } from '../ui/useDialogFocus';
import '../ui/workspace.css';
import './mexcMarketChart.css';

/** Shared stock-workspace controls, but never a stock quote, ticker, chart preference or trading session. */
export function MexcChartWorkspace({ pair, marketLabel, onBack, price, candleDate, candleFinal, parts, children }: {
  pair: string; marketLabel: string; onBack: () => void; price?: string; candleDate?: string; candleFinal?: boolean;
  parts?: CandleWorkspaceParts; children?: ReactNode;
}) {
  const compact = useCompactLayout(), focus = useChartFocus<HTMLDivElement>(true);
  const [picker, setPicker] = useState(false);
  const [manageIndicators, setManageIndicators] = useState(false);
  useDialogFocus(picker || focus.isFocused, picker ? 'drawing-tool-picker' : 'mexc-chart-focus');
  const { isFocused, exit } = focus;
  useEffect(() => {
    if (!picker && !isFocused) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (picker) setPicker(false);
      else void exit();
    };
    document.addEventListener('keydown', escape);
    return () => document.removeEventListener('keydown', escape);
  }, [picker, isFocused, exit]);
  return <div ref={focus.containerRef} className={`app-shell mexc-workspace${parts ? ' drawable-candles' : ''}${isFocused ? ' chart-focus' : ''}`}
    role={isFocused ? 'dialog' : undefined} aria-modal={isFocused || undefined} aria-label={isFocused ? `${pair} 全螢幕圖表` : undefined}
    data-dialog-focus={isFocused ? 'mexc-chart-focus' : undefined} data-chart-identity={parts?.identity} data-session-calendar={parts?.calendar} data-drawing-symbol={parts?.symbol}>
    <header className="ws-header mexc-quote-header" inert={picker}>
      <IconButton label="返回" onClick={onBack}><ChevronLeft size={20} /></IconButton>
      <div className="ws-symbol-text"><h2>{pair}</h2><small>MEXC {marketLabel}</small></div>
      {price && <div className="ws-price-block"><div className="ws-quote"><b>{price}</b></div></div>}
      <small className="mexc-market-source">MEXC {marketLabel}公開 API · 日 K（UTC；台北 08:00 換日）
        {candleDate && <> · <time dateTime={candleDate}>{candleDate}</time> · {candleFinal ? '已收盤' : '擷取時尚未收盤'}</>}</small>
    </header>
    {parts ? <>
      <div className="chart-toolbar" inert={picker}>
        <div className="timeframe-buttons" aria-label="K 線週期"><span className="mexc-timeframe">1D</span></div>
        <span className="toolbar-divider" aria-hidden="true" />
        <button type="button" className="toolbar-button" aria-label="管理指標" aria-haspopup="dialog"
          aria-expanded={manageIndicators} onClick={() => setManageIndicators(true)}>
          <SlidersHorizontal size={17} aria-hidden="true" /><span>指標</span>
        </button>
        <button type="button" className={`toolbar-button drawing-tools-launcher${parts.drawing.activeTool === 'select' ? '' : ' active'}`}
          aria-label="繪圖工具" aria-haspopup="dialog" aria-expanded={picker} data-active-tool={parts.drawing.activeTool} onClick={() => setPicker(true)}>
          <DrawingToolGlyph tool={parts.drawing.activeTool} /><span>繪圖</span>
        </button>
        {parts.selectedActions && <div className="mexc-selection">{parts.selectedActions}</div>}
        {!compact && <div className="chart-status-quick-actions">
          <IconButton label="放大圖表" onClick={parts.drawing.onZoomIn}><ZoomIn size={17} /></IconButton>
          <IconButton label="縮小圖表" onClick={parts.drawing.onZoomOut}><ZoomOut size={17} /></IconButton>
        </div>}
        <div className="chart-toolbar-right">
          <IconButton className="focus-toggle" active={isFocused} label={isFocused ? '離開全螢幕' : '全螢幕圖表'}
            onClick={() => void (isFocused ? exit() : focus.enter())}>{isFocused ? <Minimize2 size={18} /> : <Expand size={18} />}</IconButton>
        </div>
      </div>
      <div className="workspace" inert={picker}><div className="main-workspace"><div className="chart-workspace"><div className="chart-stage"><div className="chart-plot-frame">
        {parts.plot}<div className="chart-overlay" role="group" aria-label={`${pair} 圖例`}>
          {!compact && <div className="chart-heading"><b>{pair}</b><span>· 1D · MEXC {marketLabel}</span></div>}
          {parts.ohlc}
        </div></div>
      </div></div></div></div>
      <div className="source-strip" inert={picker}>{parts.status}</div>
      {manageIndicators && <ConsoleDialog title="管理指標" onClose={() => setManageIndicators(false)}>
        <div className="mexc-indicator-controls">
          {parts.priceMas && <label><input type="checkbox" checked={parts.priceMas.visible && parts.priceMas.available}
            disabled={!parts.priceMas.available} onChange={event => parts.priceMas?.setVisible(event.currentTarget.checked)} />顯示價格均線</label>}
          <label><input type="checkbox" checked={parts.volumeIndicator.visible} disabled={!parts.volumeIndicator.available}
            onChange={event => parts.volumeIndicator.setVisible(event.currentTarget.checked)} />成交量與 MA20 量副圖</label>
          <p>{parts.volumeIndicator.available ? '採用 MEXC 原始 K 棒的成交量單位。' : 'MEXC 未提供可顯示的成交量。'}</p>
          <button type="button" className="ghost-button" onClick={() => setManageIndicators(false)}>回圖表</button>
        </div>
      </ConsoleDialog>}
      {picker && <DrawingToolPicker {...parts.drawing} mode={compact ? 'sheet' : 'desktop'} onClose={() => setPicker(false)} />}
    </> : children}
  </div>;
}
