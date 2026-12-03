import { useState } from 'react';
import type { Timeframe } from '../market-data/MarketDataProvider';
import { stockMaSync, useStockMaSyncState } from '../app/useStockMaSync';
import { retryStockParameterCleanup } from '../cloud/saveStockParameters';

const list = (periods: readonly number[]) => periods.length ? periods.join(' / ') : '無';

/** One-time alignment choice, save failures and the 4-line limit for the stock and index MA sync. */
export function StockMaSyncNotice({ symbol, timeframe }: { symbol: string; timeframe: Timeframe }) {
  const { view, info } = useStockMaSyncState(symbol, timeframe);
  const index = info?.kind === 'index';
  const [busy, setBusy] = useState(false);
  const [cleanupError, setCleanupError] = useState('');
  if (!view) return null;
  if (view.kind === 'ask') return (
    <div className="ma-sync-notice" role="region" aria-label={index ? '指數均線對齊' : '個股均線對齊'} data-testid="ma-sync-align">
      <p>{timeframe} 圖表均線（{list(view.chart)}）與{index ? '指數均線（所有人共用' : '個股均線（所有清單共用'}：{list(view.parameters)}）不同，請選擇要以哪一邊為準。</p>
      <div className="ma-sync-actions">
        <button type="button" className="ghost-button" onClick={() => stockMaSync.chooseChart(symbol, timeframe)}>以圖表為準</button>
        <button type="button" className="ghost-button" onClick={() => stockMaSync.chooseParameters(symbol, timeframe)}>以參數為準</button>
      </div>
    </div>
  );
  if (view.kind === 'readonly') return (
    <div className="ma-sync-notice" role="status" data-testid="ma-sync-readonly">
      <p>{view.message}，圖表已恢復為共用的指數均線。</p>
      <div className="ma-sync-actions">
        <button type="button" className="ghost-button" onClick={() => stockMaSync.dismiss(symbol, timeframe)}>知道了</button>
      </div>
    </div>
  );
  if (view.kind === 'limit') return (
    <div className="ma-sync-notice" role="status" data-testid="ma-sync-limit"><p>{view.message}</p></div>
  );
  if (view.kind === 'error') return (
    <div className="ma-sync-notice ma-sync-error" role="alert" data-testid="ma-sync-error">
      <p>{view.message}</p>
      <div className="ma-sync-actions">
        <button type="button" className="ghost-button" onClick={() => stockMaSync.retry(symbol, timeframe)}>重試同步</button>
      </div>
    </div>
  );
  return (
    <div className="ma-sync-notice ma-sync-error" role="alert" data-testid="ma-sync-cleanup">
      <p>{cleanupError || view.failure.message}</p>
      <div className="ma-sync-actions">
        <button type="button" className="ghost-button" disabled={busy} onClick={() => {
          setBusy(true);
          setCleanupError('');
          void retryStockParameterCleanup(view.failure).then(() => stockMaSync.dismiss(symbol, timeframe))
            .catch(caught => setCleanupError(caught instanceof Error ? caught.message : '重複資料清除失敗'))
            .finally(() => setBusy(false));
        }}>重試清除重複資料</button>
      </div>
    </div>
  );
}
