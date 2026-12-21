import { DrawableCandleChart } from '../ui/DrawableCandleChart';
import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import type { Bar } from '../market-data/MarketDataProvider';
import { loadMexcCandles, mexcDailyCandleFinal } from '../market-data/MexcCandleProvider';
import { mexcPairParts, type MexcMarket } from './mexcPair';
import { PageState } from '../ui/PageState';
import { isMarketLoginRequired, isMarketQuotaError, MARKET_LOGIN_MESSAGE } from '../market-data/marketProxyAccess';
import { accessState } from '../auth/access';
import { useMarketAccess } from '../ui/MarketLogin';
import { StorageNotice } from '../auth/StorageNotice';
import { ChartViewport } from '../ui/ChartViewport';
import { MexcChartWorkspace } from './MexcChartWorkspace';

type Result = { status: 'loading' } | { status: 'ready'; bars: Bar[]; observedAt: number } | { status: 'error'; message: string; needsLogin?: boolean };

const numberFormat = new Intl.NumberFormat('zh-TW', { maximumSignificantDigits: 10 });

function displayPricePrecision(bars: Bar[]) {
  const decimals = (price: number) => {
    const [coefficient, exponent = '0'] = String(price).split('e');
    return (coefficient?.split('.')[1]?.length ?? 0) - Number(exponent);
  };
  // Axis precision from observed prices only; this is not an exchange tick-size claim.
  const precision = Math.max(2, ...bars.flatMap(({ open, high, low, close }) => [open, high, low, close].map(decimals)));
  return Math.min(precision, 18);
}

type WorkspaceProps = { market: MexcMarket; pair: string; marketLabel: string; onBack: () => void };
function MarketCandles({ market, pair, quote, marketLabel, onBack }: WorkspaceProps & { quote: string }) {
  const [result, setResult] = useState<Result>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      controller.abort();
      setResult({ status: 'error', message: 'MEXC 行情請求逾時，請稍後再試。' });
    }, 15_000);
    void loadMexcCandles(market, pair, controller.signal).then((bars) => {
      if (!controller.signal.aborted) setResult({ status: 'ready', bars, observedAt: Date.now() / 1000 });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setResult({
        status: 'error',
        message: isMarketLoginRequired(error) || isMarketQuotaError(error) ||
          error instanceof Error && error.message.startsWith('MEXC ')
          ? error.message : '無法連線至 MEXC 公開行情，請稍後再試。',
        needsLogin: isMarketLoginRequired(error),
      });
    }).finally(() => window.clearTimeout(timeout));
    return () => {
      controller.abort();
      window.clearTimeout(timeout);
    };
  }, [market, pair, attempt]);
  const retry = () => {
    setResult({ status: 'loading' });
    setAttempt((value) => value + 1);
  };

  // An EMA is an estimate: its floating-point tail is not extra exchange precision.
  // Use the same displayed decimals for latest and MA tags; only scale ticks trim zeros.
  const precision = result.status === 'ready' ? displayPricePrecision(result.bars) : 2;
  const chartPrice = useMemo(() => new Intl.NumberFormat('zh-TW', {
    minimumFractionDigits: precision, maximumFractionDigits: precision,
  }).format, [precision]);
  const frame = { pair, marketLabel, onBack };
  if (result.status === 'loading') return <MexcChartWorkspace {...frame}><PageState kind="loading" title="載入 MEXC K 線" /></MexcChartWorkspace>;
  if (result.status === 'error') return <MexcChartWorkspace {...frame}><PageState kind="error" title="MEXC K 線未載入" message={result.message} onRetry={retry}>
    {result.needsLogin && <StorageNotice variant="prompt" />}
  </PageState></MexcChartWorkspace>;
  if (!result.bars.length) return <MexcChartWorkspace {...frame}><PageState kind="empty" title="MEXC 沒有提供這個交易對的 K 線" onRetry={retry} /></MexcChartWorkspace>;
  const bars = result.bars, latest = bars.at(-1)!;
  const candleFinal = mexcDailyCandleFinal(latest.time, result.observedAt);
  return <DrawableCandleChart identity={`mexc:${market}:${pair}`} bars={bars}
      renderWorkspace={parts => <MexcChartWorkspace {...frame} parts={parts}
        candleDate={new Date(latest.time * 1000).toISOString().slice(0, 10)} candleFinal={candleFinal}
        price={`${candleFinal ? '收盤' : '最新價'} ${numberFormat.format(latest.close)} ${quote}`} />}
      source={`${pair} MEXC ${marketLabel}`} unit={quote} calendar="continuous-utc" dailyOnly showIndicators="pair-moving-averages"
      plotLabel={`${pair} MEXC ${marketLabel}日 K 線圖`} precision={precision} priceFormatter={chartPrice} />;
}

/** Uses Atlas' signed-in proxy for public, read-only market data; no MEXC credentials or stock state. */
export function MexcMarketChart({ market, pair, onBack }: Omit<WorkspaceProps, 'marketLabel'>) {
  const parts = mexcPairParts(market, pair);
  const { epoch } = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const access = useMarketAccess();
  const marketLabel = market === 'spot' ? '現貨' : '合約';
  const frame = { pair, marketLabel, onBack };
  return <section className="mexc-market-chart" aria-label={`${pair} MEXC ${marketLabel}行情`}><ChartViewport>
    {parts && access.status !== 'pending' && access.status !== 'signed-out'
      ? <MarketCandles key={`${epoch}:${market}:${pair}`} market={market} quote={parts.quote} {...frame} />
      : <MexcChartWorkspace {...frame}>{!parts ? <PageState kind="empty" title="無法辨識 MEXC 交易對" />
        : access.status === 'pending' ? <PageState kind="loading" title="載入 MEXC K 線" />
        : <PageState kind="empty" title={MARKET_LOGIN_MESSAGE}><StorageNotice variant="prompt" /></PageState>}
      </MexcChartWorkspace>}
  </ChartViewport></section>;
}
