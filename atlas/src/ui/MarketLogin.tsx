import { useSyncExternalStore } from 'react';
import { SCREENER_HOSTING } from '../app/HostingMode';
import { StorageNotice } from '../auth/StorageNotice';
import { MARKET_LOGIN_MESSAGE, marketProxyAccess, type MarketAccessSnapshot } from '../market-data/marketProxyAccess';
import type { Timeframe } from '../market-data/Timeframes';
import './marketLogin.css';

/** Signed in / signed out / over quota, for the market-chart function (re-renders on every change). */
export function useMarketAccess(): MarketAccessSnapshot {
  return useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot);
}

/** Sign-in controls for charts and quotes that require an Atlas account. */
export function MarketLoginPrompt({ compact = false, timeframe, compactMessage }: { compact?: boolean; timeframe?: Timeframe; compactMessage?: string }) {
  const intraday = timeframe !== undefined && !['1D', '1W', '1M'].includes(timeframe);
  const message = compact && compactMessage ? compactMessage : intraday ? '此週期需登入' : MARKET_LOGIN_MESSAGE;
  return <div className={`market-login-prompt${compact ? ' compact' : ''}`} role="group" aria-label={message}>
    <b>{message}</b>
    {!compact && <p>{intraday
      ? `${timeframe} 需登入 Atlas（免費）後查看。可先切換日 K、週 K 或月 K，查看已收錄的公開資料。`
      : '公開資料庫目前無法提供此代號的日 K；即時行情與更多代號需要登入 Atlas（免費）。'}</p>}
    {SCREENER_HOSTING && <StorageNotice variant="prompt" />}
  </div>;
}

/** Site-wide, non-blocking: the function's quota text while a 429 is in force. */
export function MarketQuotaNotice() {
  const access = useMarketAccess();
  if (access.status !== 'quota' || !access.message) return null;
  return <p className="market-quota-notice" role="status" data-market-quota={access.code}>
    {access.message}
  </p>;
}
