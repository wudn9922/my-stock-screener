import { useSyncExternalStore } from 'react';
import { SCREENER_HOSTING } from '../app/HostingMode';
import { StorageNotice } from '../auth/StorageNotice';
import { MARKET_LOGIN_MESSAGE, marketProxyAccess, type MarketAccessSnapshot } from '../market-data/marketProxyAccess';
import './marketLogin.css';

/** Signed in / signed out / over quota, for the market-chart function (re-renders on every change). */
export function useMarketAccess(): MarketAccessSnapshot {
  return useSyncExternalStore(marketProxyAccess.subscribe, marketProxyAccess.getSnapshot);
}

/** Sign-in controls for charts and quotes that require an Atlas account. */
export function MarketLoginPrompt({ compact = false }: { compact?: boolean }) {
  return <div className={`market-login-prompt${compact ? ' compact' : ''}`} role="group" aria-label={MARKET_LOGIN_MESSAGE}>
    <b>{MARKET_LOGIN_MESSAGE}</b>
    {!compact && <p>公開資料庫未收錄此股票；即時行情與更多股票需要登入 Atlas（免費）。</p>}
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
