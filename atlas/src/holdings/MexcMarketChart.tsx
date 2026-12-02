import { CandlestickSeries, ColorType, createChart, type UTCTimestamp } from 'lightweight-charts';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { Bar } from '../market-data/MarketDataProvider';
import { loadMexcCandles } from '../market-data/MexcCandleProvider';
import { mexcPairParts, type MexcMarket } from './mexcPair';
import { PageState } from '../ui/PageState';
import { isMarketLoginRequired, isMarketQuotaError, MARKET_LOGIN_MESSAGE } from '../market-data/marketProxyAccess';
import { accessState } from '../auth/access';
import { useMarketAccess } from '../ui/MarketLogin';
import { StorageNotice } from '../auth/StorageNotice';
import './mexcMarketChart.css';

type Result = { status: 'loading' } | { status: 'ready'; bars: Bar[] } | { status: 'error'; message: string; needsLogin?: boolean };

const numberFormat = new Intl.NumberFormat('zh-TW', { maximumSignificantDigits: 10 });

function displayPriceBase(bars: Bar[]) {
  const decimals = (price: number) => {
    const [coefficient, exponent = '0'] = String(price).split('e');
    return (coefficient?.split('.')[1]?.length ?? 0) - Number(exponent);
  };
  // Axis precision from observed prices only; this is not an exchange tick-size claim.
  const precision = Math.max(2, ...bars.flatMap(({ open, high, low, close }) => [open, high, low, close].map(decimals)));
  return 10 ** Math.min(precision, 18);
}

function Candles({ bars, label, quote }: { bars: Bar[]; label: string; quote: string }) {
  const hostRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!hostRef.current) return;
    const chart = createChart(hostRef.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: '#a0aaba', attributionLogo: true },
      grid: { vertLines: { color: '#242b38' }, horzLines: { color: '#242b38' } },
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: false, pinch: true, axisPressedMouseMove: false },
    });
    const series = chart.addSeries(CandlestickSeries, {
      priceFormat: { type: 'custom', base: displayPriceBase(bars), formatter: (value: number) => numberFormat.format(value) },
    });
    series.setData(bars.map(({ time, open, high, low, close }) => ({ time: time as UTCTimestamp, open, high, low, close })));
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [bars]);

  const latest = bars.at(-1)!;
  return <>
    <p className="mexc-market-last">最新 K 線：{new Date(latest.time * 1000).toISOString().slice(0, 10)}（UTC 開盤日） ·
      收盤 {numberFormat.format(latest.close)} {quote}</p>
    <div ref={hostRef} className="mexc-market-plot" role="img" aria-label={label} />
  </>;
}

function MarketCandles({ market, pair, quote, label }: { market: MexcMarket; pair: string; quote: string; label: string }) {
  const [result, setResult] = useState<Result>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      controller.abort();
      setResult({ status: 'error', message: 'MEXC 行情請求逾時，請稍後再試。' });
    }, 15_000);
    void loadMexcCandles(market, pair, controller.signal).then((bars) => {
      if (!controller.signal.aborted) setResult({ status: 'ready', bars });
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

  if (result.status === 'loading') return <PageState kind="loading" title="載入 MEXC K 線" />;
  if (result.status === 'error') return <PageState kind="error" title="MEXC K 線未載入" message={result.message} onRetry={retry}>
    {result.needsLogin && <StorageNotice variant="prompt" />}
  </PageState>;
  if (!result.bars.length) return <PageState kind="empty" title="MEXC 沒有提供這個交易對的 K 線" onRetry={retry} />;
  return <Candles bars={result.bars} quote={quote} label={label} />;
}

/** Uses Atlas' signed-in proxy for public, read-only market data; no MEXC credentials or stock state. */
export function MexcMarketChart({ market, pair }: { market: MexcMarket; pair: string }) {
  const parts = mexcPairParts(market, pair);
  const { epoch } = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const access = useMarketAccess();
  const marketLabel = market === 'spot' ? '現貨' : '合約';
  return <section className="mexc-market-chart">
    <h2>{pair} · MEXC {marketLabel}</h2>
    <p className="mexc-market-source">資料來源：MEXC {marketLabel}公開 API · 日 K（UTC） · 最新日 K 可能尚未收盤</p>
    {!parts ? <PageState kind="empty" title="無法辨識 MEXC 交易對" />
      : access.status === 'pending' ? <PageState kind="loading" title="載入 MEXC K 線" />
      : access.status === 'signed-out' ? <PageState kind="empty" title={MARKET_LOGIN_MESSAGE}><StorageNotice variant="prompt" /></PageState>
      : <MarketCandles key={`${epoch}:${market}:${pair}`} market={market} pair={pair} quote={parts.quote} label={`${pair} MEXC ${marketLabel}日 K 線圖`} />}
  </section>;
}
