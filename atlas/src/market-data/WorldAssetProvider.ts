import { worldAssetsSchema, type WorldAsset } from '../report/research';
import { researchBars } from '../report/researchCandles';
import { aggregateBars, STATIC_SERIES_TIMEFRAMES } from './StaticSeriesProvider';
import { reportUrl } from '../report/loadReport';
import { filterBarsByRange, getMarketProfile, normalizeMarketRange, type Bar, type BarResult, type MarketDataProvider, type MarketRange, type Quote, type Timeframe } from './MarketDataProvider';
import { worldAssetFor } from './worldAssets';

type WorldFreshness = Pick<WorldAsset, 'asOf' | 'symbol' | 'status' | 'pendingClose' | 'stalledThrough' | 'marketLateAt'>;

export function worldAssetFreshness<T extends WorldFreshness>(asset: T, now = Date.now()) {
  // Binance labels a completed 24/7 session by the UTC date on which it opened.
  // An OK fetch (or today's fetchedAt) does not prove yesterday's bar was published.
  if (asset.symbol === 'CRYPTO-BTCUSDT' && asset.asOf && (asset.status === 'ok' || asset.status === 'stale')) {
    const dayMs = 86_400_000;
    const lastCompleted = Math.floor(now / dayMs) - 1;
    const published = Date.parse(asset.asOf + 'T00:00:00Z') / dayMs;
    const lag = lastCompleted - published;
    if (lag > 0) return `已落後 ${lag} 根 UTC 日 K，非即時報價`;
  }
  if (asset.status === 'stale' && asset.symbol === 'FX-USDCNY' && asset.stalledThrough &&
      asset.asOf && asset.stalledThrough > asset.asOf)
    return `來源日 K 疑似停滯（截至 ${asset.stalledThrough}） · 沿用有效報價`;
  if (asset.status === 'stale') return '沿用有效報價';
  // dueAt is the first due session, still inside the monitor's normal delay.
  if (asset.status === 'ok' && asset.pendingClose?.lateAt && now >= Date.parse(asset.pendingClose.lateAt))
    return '日線資料落後';
  if (asset.status === 'ok' && asset.symbol === 'FX-USDCNY' && asset.marketLateAt)
    return now >= Date.parse(asset.marketLateAt) ? '日線資料落後' : '';
  if (asset.asOf && now - Date.parse(asset.asOf) > 10 * 86_400_000) return '資料較舊';
  return '';
}

export function worldAssetNotice(asset: WorldFreshness, now = Date.now()) {
  const freshness = worldAssetFreshness(asset, now);
  if (asset.status === 'ok' && asset.pendingClose && asset.asOf && asset.pendingClose.date > asset.asOf)
    return [`來源尚未提供 ${asset.pendingClose.date} 收盤價`, freshness].filter(Boolean).join(' · ');
  return freshness;
}

export function worldQuoteStamp(symbol: string, session: Quote['researchSession'], now = Date.now()) {
  // Older cached quotes lack manifest provenance: never infer a date from retrieval/bar timestamps.
  if (!session?.asOf) return '資料日不詳';
  const notice = worldAssetNotice({ ...session, symbol }, now);
  return ['資料日 ' + session.asOf + (symbol === 'CRYPTO-BTCUSDT' ? ' UTC' : ''), notice || '日線快照'].join(' · ');
}

function quoteSource(asset: WorldAsset) {
  const freshness = worldAssetFreshness(asset);
  return freshness ? `${asset.source}（${freshness}）` : asset.source;
}

function sourceRetrievedAt(asset: WorldAsset): number | undefined {
  // The daily candle uses a noon UTC calendar anchor, not an acquisition timestamp.
  const stamp = asset.fetchedAt;
  if (!stamp || !/(?:Z|[+-]\d{2}:\d{2})$/i.test(stamp)) return undefined;
  const parsed = Date.parse(stamp);
  return Number.isFinite(parsed) && parsed > 0 ? parsed / 1000 : undefined;
}

export function validateWorldAsset(asset: WorldAsset, sourceSymbol: string) {
  if (asset.symbol !== sourceSymbol) throw new Error('商品代號不符，暫不顯示行情。');
  if (sourceSymbol === 'CRYPTO-BTCUSDT' && (asset.providerSymbol !== 'BTCUSDT' || asset.baseCurrency !== 'BTC' ||
      asset.quoteCurrency !== 'USDT' || asset.instrumentType !== 'crypto-spot'))
    throw new Error('BTC/USDT 來源商品或報價幣別不符，暫不顯示行情。');
}

/** Read-only published research OHLC. Never substitute a stock/Yahoo quote for a missing asset. */
export class WorldAssetProvider implements MarketDataProvider {
  readonly id = 'world-assets';
  readonly cacheVersion = 'world-assets-v1';
  readonly supportedTimeframes = STATIC_SERIES_TIMEFRAMES;
  readonly capabilities = { corporateEvents: 'unavailable' } as const;
  constructor(private readonly base = new URL('.', reportUrl()).href, private readonly fetcher: typeof fetch = (input, init) => fetch(input, init)) {}

  async load(symbol: string, signal?: AbortSignal, snapshot?: WorldAsset | null): Promise<{ asset: WorldAsset; bars: Bar[] }> {
    signal?.throwIfAborted();
    const definition = worldAssetFor(symbol);
    if (!definition) throw new Error('不支援的商品。');
    const root = this.base.endsWith('/') ? this.base : `${this.base}/`;
    let asset = snapshot;
    // undefined: standalone chart must fetch the manifest. null: the caller already
    // checked its displayed manifest and this symbol is absent from that edition.
    if (asset === undefined) {
      const response = await this.fetcher(`${root}research/world-assets.json`, { signal, cache: 'no-cache' });
      if (!response.ok) throw new Error('商品清單暫時無法取得。');
      asset = worldAssetsSchema.parse(await response.json()).series[definition.id];
    }
    if (!asset && definition.id === 'btcusdt') {
      const { loadBtcUsdtArchive } = await import('../report/btcUsdtArchive');
      const retained = await loadBtcUsdtArchive();
      signal?.throwIfAborted();
      return retained;
    }
    if (!asset?.candlePath) throw new Error('尚未取得真正的開高低收資料。');
    validateWorldAsset(asset, definition.sourceSymbol);
    const candles = await this.fetcher(`${root}research/${asset.candlePath}`, { signal, cache: 'no-cache' });
    if (!candles.ok) throw new Error(`K線資料暫時無法取得（HTTP ${candles.status}）。`);
    const payload = await candles.json();
    const bars = researchBars(payload, definition.sourceSymbol);
    const last = bars.at(-1);
    if (!last || payload.bars.at(-1)?.[0] !== asset.asOf ||
        new Date(last.time * 1000).toISOString().slice(0, 10) !== asset.asOf || last.close !== asset.latest)
      throw new Error('K線與報價快照正在更新，請重新載入。');
    // Legacy chart bookmarks request market OHLC, not the primary ECB line. A
    // zero-volume single price carries no evidence of the day's trading range.
    if (definition.id === 'usdcny') {
      const confirmedRange = bars.filter(bar => bar.high !== bar.low || bar.volume > 0);
      if (confirmedRange.at(-1) !== last)
        throw new Error('美元／人民幣只有單一價格，沒有可核實的市場日 K；請至全球匯率查看 ECB 每日參考價折線。');
      return { asset, bars: confirmedRange };
    }
    return { asset, bars };
  }

  async getBars(symbol: string, timeframe: Timeframe, range?: MarketRange, signal?: AbortSignal): Promise<BarResult> {
    const requested = normalizeMarketRange(range);
    if (!(this.supportedTimeframes as readonly string[]).includes(timeframe)) throw new Error('此商品只提供日 K、週 K、月 K。');
    const { asset, bars: daily } = await this.load(symbol, signal);
    const bars = filterBarsByRange(timeframe === '1D' ? daily : aggregateBars(daily, timeframe as '1W' | '1M', getMarketProfile(symbol)), requested);
    if (!bars.length) throw new Error('此區間沒有商品 K 線資料。');
    const quote = daily.length > 1 ? this.quote(symbol, daily, asset) : undefined;
    return { bars, quote, source: quoteSource(asset), session: 'regular', delayed: true, adjusted: false,
      priceBasis: 'unknown', dataState: 'delayed', sourceStale: !!worldAssetFreshness(asset),
      asOf: sourceRetrievedAt(asset), latestBarAt: bars.at(-1)!.time };
  }

  private quote(symbol: string, bars: Bar[], asset: WorldAsset): Quote {
    const last = bars.at(-1)!;
    const previous = bars.at(-2)?.close;
    // With only one source row there is no daily change; do not invent a previous close.
    if (previous === undefined) throw new Error('缺少前一日報價，暫無法計算漲跌。');
    return { symbol: worldAssetFor(symbol)!.symbol, price: last.close, change: last.close - previous, changePercent: (last.close / previous - 1) * 100,
      researchSession: { asOf: asset.asOf, status: asset.status,
        ...(asset.pendingClose && { pendingClose: asset.pendingClose }),
        ...(asset.stalledThrough && { stalledThrough: asset.stalledThrough }),
        ...(asset.marketLateAt && { marketLateAt: asset.marketLateAt }) },
      asOf: last.time, retrievedAt: sourceRetrievedAt(asset), source: quoteSource(asset), dataState: 'delayed' };
  }
  async getQuote(symbol: string, signal?: AbortSignal) {
    const loaded = await this.load(symbol, signal);
    return this.quote(symbol, loaded.bars, loaded.asset);
  }
  refreshBars(symbol: string, timeframe: Timeframe, signal?: AbortSignal) { return this.getBars(symbol, timeframe, undefined, signal); }
  async getCorporateEvents() { return { status: 'unavailable' as const, events: [] as [], source: '商品不適用個股公司事件' }; }
  async getSymbolTimeframes() { return this.supportedTimeframes; }
}
