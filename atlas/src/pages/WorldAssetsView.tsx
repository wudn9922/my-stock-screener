import { HelpDisclosure } from '../ui/HelpDisclosure';
import { usePageActive } from '../app/pageActivity';
import { chartList } from '../app/listContext';
import { useEffect, useState } from "react";
import {
  fetchResearch, worldAssetsSchema, type WorldAssets,
  type WorldAsset,
} from "../report/research";
import type { Bar, Timeframe } from "../market-data/MarketDataProvider";
import { DrawableCandleChart } from "../ui/DrawableCandleChart";
import { useNearViewport } from "../ui/MiniChart";
import { Provenance, Status } from "../ui/research/Common";
import type { PageProps } from './pageProps';
import { WORLD_ASSETS } from '../market-data/worldAssets';
import { WorldAssetProvider, worldAssetNotice } from '../market-data/WorldAssetProvider';
import { formatDateTime, formatPrice, formatPercent, toneClass } from '../ui/format';
import { completedCryptoDayAt, fxDirectionLabel } from '../ui/marketPresentation';
import { fetchBtcSpotTicker } from '../market-data/binanceTicker';
import { TimeChart, RATES_COLORS } from '../ui/rates/TimeChart';
import { assetSnapshotDates, currentTaiwanFxReference } from './worldAssetDates';
const keys = {
  commodities: ["wti", "brent", "gas", "gold", "silver", "copper"],
  fx: ["usdtwd", "usdjpy", "eurusd", "usdcny", "usdkrw"],
};
// Change only civil dates in display strings; keep offsets, minus signs and source data intact.
const displayDates = (text: string) => text.replace(/(\d{4})-(\d{2})-(\d{2})/g, '$1/$2/$3');
const assetProvider = new WorldAssetProvider();
// The tab and gallery unmount the list. Retain only validated public row readouts,
// never chart history, and still revalidate on every visit.
let recentManifest: WorldAssets | undefined;
const recentRows = new Map<string, { asset: WorldAsset; latest: number; previous?: number }>();

function useWorldCandles(symbol: string, snapshot: WorldAsset | undefined, enabled = true) {
  const [loaded, setLoaded] = useState<{ asset: WorldAsset; bars: Bar[] }>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    void assetProvider.load(symbol, controller.signal, snapshot ?? null).then(result => {
      if (!controller.signal.aborted) {
        setLoaded(result);
        setError(undefined);
      }
    }, reason => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "K 線載入失敗");
    });
    return () => controller.abort();
  }, [enabled, symbol, snapshot]);
  return { loaded, error };
}

function AssetChart({ asset: snapshot, id, retainedBars, openChart }: { asset: WorldAsset; id: string; retainedBars?: Bar[] } & Pick<PageProps, 'openChart'>) {
  const [timeframe, setTimeframe] = useState<Timeframe>('1D');
  const definition = WORLD_ASSETS.find(item => item.id === id)!;
  const { ref, near } = useNearViewport<HTMLElement>("300px");
  const { loaded, error } = useWorldCandles(definition.symbol, snapshot, near && !retainedBars && !!snapshot.candlePath);
  const verified = snapshot.candlePath ? loaded : undefined;
  const asset = verified?.asset ?? snapshot;
  const cryptoClose = id === 'btcusdt' ? completedCryptoDayAt(asset.asOf) : null;
  const quoteNotice = (id === 'btcusdt' || asset.pendingClose || asset.stalledThrough || asset.marketLateAt) && worldAssetNotice(asset);
  return (
    <article ref={ref} className="card world-candle-card">
      <h3>{asset.name ?? id}</h3>
      <button type="button" className="ghost-button" onClick={() => openChart({ symbol: definition.symbol, name: asset.name, tf: timeframe })}>開啟完整圖表 · 均線／畫線</button>
      <p className="source-note">
        {asset.instrumentType === "futures"
          ? `期貨 · ${asset.contract ?? asset.providerSymbol ?? ""}（來源合約標籤）`
          : asset.instrumentType === "crypto-spot"
            ? `現貨 · ${asset.providerSymbol ?? ""} · ${asset.quoteDirection} · 成交量 ${asset.volumeUnit ?? asset.baseCurrency}`
            : (asset.quoteDirection ?? "尚未取得OHLC報價")}{" "}
        · {fxDirectionLabel(id) ?? asset.unit ?? ""}
        {id === 'btcusdt' ? (cryptoClose !== null ? ` · 最近日 K 收盤 ${formatDateTime(cryptoClose)}（台北）` : ' · 日 K 時間尚未確認')
          : ` · 資料日 ${displayDates(asset.asOf ?? '尚未確認')}`}{retainedBars ? " · 保存資料" : ""}{quoteNotice && ` · ${displayDates(quoteNotice)}`}{error && verified ? " · 更新失敗，沿用上次日線" : ""}
      </p>
      {near ? (
        <DrawableCandleChart
          key={asset.symbol ?? id}
          identity={`world:${asset.symbol ?? id}`}
          bars={retainedBars ?? verified?.bars ?? []}
          source={asset.name ?? id}
          unit={asset.unit ?? ""}
          precision={definition.precision}
          calendar={asset.instrumentType === 'crypto-spot' ? 'continuous-utc' : 'regular'}
          showIndicators
          onTimeframeChange={setTimeframe}
          loading={!retainedBars && !loaded && !error && !!asset.candlePath}
          error={
            (verified ? undefined : error) ??
            (!asset.candlePath ? "尚未取得真正的開高低收資料。" : undefined)
          }
        />
      ) : (
        <div className="candle-host skeleton" />
      )}
      {!!asset.excludedInvalidOHLC && (
        <p className="source-note">
          本次來源資料有 {asset.excludedInvalidOHLC}{" "}
          筆開高低收不一致，已排除並保留缺口。
        </p>
      )}
      <Provenance data={asset} formatDates={displayDates} />
    </article>
  );
}

function BitcoinTicker({ active }: { active: boolean }) {
  const [snapshot, setSnapshot] = useState<Awaited<ReturnType<typeof fetchBtcSpotTicker>> | undefined>();
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void fetchBtcSpotTicker(controller.signal).catch(() => null).then(value => {
      if (!controller.signal.aborted) setSnapshot(value);
    });
    return () => controller.abort();
  }, [active]);
  return <p role="status" className="source-note btc-spot-snapshot">
    {snapshot ? <>Binance 24 小時快照 · <strong>{formatPrice(snapshot.price, 2)} USDT</strong>
      {' · 近 24 小時 '}{formatPercent(snapshot.change)} · 截至 {formatDateTime(snapshot.stamp)}（台北）</>
      : snapshot === null ? 'Binance 24 小時快照目前無法確認；下方為最近完成的日 K。' : '讀取 Binance 24 小時快照…'}
  </p>;
}

function BitcoinChart({ asset, openChart }: { asset?: WorldAsset } & Pick<PageProps, 'openChart'>) {
  const [retained, setRetained] = useState<{ asset: WorldAsset; bars: Bar[] }>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (asset !== undefined) return;
    let live = true;
    void import('../report/btcUsdtArchive').then(module => module.loadBtcUsdtArchive()).then(
      result => { if (live) setRetained(result); },
      reason => { if (live) setError(reason instanceof Error ? reason.message : 'BTC/USDT 保存行情暫時無法載入。'); },
    );
    return () => { live = false; };
  }, [asset]);
  if (asset !== undefined) {
    if (asset.candlePath && (asset.symbol !== 'CRYPTO-BTCUSDT' || asset.providerSymbol !== 'BTCUSDT' ||
        asset.baseCurrency !== 'BTC' || asset.quoteCurrency !== 'USDT' || asset.instrumentType !== 'crypto-spot'))
      return <article className="card world-candle-card"><h3>BTC/USDT</h3><Status error="BTC/USDT 來源商品或報價幣別不符，暫不顯示行情。" /></article>;
    return <AssetChart asset={{ ...asset, name: asset.name ?? 'BTC/USDT' }} id="btcusdt" openChart={openChart} />;
  }
  if (retained) return <AssetChart asset={retained.asset} id="btcusdt" retainedBars={retained.bars} openChart={openChart} />;
  return <article className="card world-candle-card"><h3>BTC/USDT</h3><Status error={error} /></article>;
}
function AssetRow({ id, asset, openChart }: { id: string; asset?: WorldAsset } & Pick<PageProps, 'openChart'>) {
  const definition = WORLD_ASSETS.find(item => item.id === id)!;
  const { loaded, error } = useWorldCandles(definition.symbol, asset);
  const [prior] = useState(() => recentRows.get(definition.symbol));
  useEffect(() => {
    if (loaded) recentRows.set(definition.symbol, {
      asset: loaded.asset, latest: loaded.bars.at(-1)!.close, previous: loaded.bars.at(-2)?.close,
    });
  }, [definition.symbol, loaded]);
  const cached = asset?.candlePath && asset.symbol === definition.sourceSymbol && !error ? prior : undefined;
  const quote = loaded?.asset ?? cached?.asset;
  const freshness = quote && worldAssetNotice(quote);
  const cryptoClose = id === 'btcusdt' ? completedCryptoDayAt(quote?.asOf) : null;
  const previous = loaded ? loaded.bars.at(-2)?.close : cached?.previous;
  const latest = loaded ? loaded.bars.at(-1)?.close : cached?.latest;
  const reference = id === 'usdtwd' && quote && !error ? currentTaiwanFxReference(quote) : undefined;
  const precision = definition.precision;
  const base = reference ? latest : previous;
  const price = reference?.price ?? latest;
  const change = base !== undefined && price !== undefined ? (price / base - 1) * 100 : null;
  return <button type="button" className="asset-list-row world-asset-row" onClick={() => openChart({ symbol: definition.symbol, name: quote?.name ?? asset?.name ?? definition.name, tf: '1D' })}>
    <span><b className="world-asset-name">{quote?.name ?? asset?.name ?? definition.name}</b><small>{fxDirectionLabel(id) ?? `${definition.ticker} · ${definition.unit.replace('／', '/')}`}</small></span>
    <span className={toneClass(change)}><b>{formatPrice(price, precision)}</b><small>{formatPercent(change)}</small></span>
    <small>{cryptoClose !== null ? `最近完成日 K ${formatDateTime(cryptoClose)}（台北）`
      : reference ? `參考報價 ${formatDateTime(reference.observedAt)}（台北） · 已完成日 K ${displayDates(quote?.asOf ?? '尚未確認')}`
      : quote?.asOf ? `資料日 ${displayDates(quote.asOf)}` : (error ? '暫無有效報價' : '載入中…')}
      {error ? ` · K 線無法核對${quote ? '，沿用上次報價' : ''}` : freshness && ` · ${displayDates(freshness)}`}</small>
  </button>;
}
type YuanReference = WorldAsset['cnyReference'];
const yuanPlot = 'world-usdcny-reference';
function YuanRow({ rate }: { rate: YuanReference }) {
  const last = rate?.history?.at(-1);
  const prior = rate?.history?.at(-2);
  const change = last && prior ? (last[1] / prior[1] - 1) * 100 : null;
  return <button type="button" className="asset-list-row world-asset-row" aria-controls={yuanPlot}
    onClick={() => { const plot = document.getElementById(yuanPlot); plot?.focus({ preventScroll: true }); plot?.scrollIntoView({ block: 'start' }); }}>
    <span><b className="world-asset-name">USD/CNY</b><small>1 美元兌人民幣 · ECB 每日參考價</small></span>
    <span className={toneClass(change)}><b>{formatPrice(last?.[1], 4)}</b><small>{formatPercent(change)}</small></span>
    <small>{last ? `參考價資料日 ${displayDates(last[0])}` : '暫無 ECB 參考價'}{last && rate?.status !== 'ok' && ' · 沿用上次參考價'}</small>
  </button>;
}

function UsdCnyReference({ rate }: { rate: YuanReference }) {
  const last = rate?.history?.at(-1);
  return <article className="card world-reference-card" id={yuanPlot} tabIndex={-1} aria-label="美元／人民幣 ECB 參考匯率">
    <h3>USD/CNY 每日參考價</h3>
    {last && <p className="world-reference-value"><strong>{formatPrice(last[1], 4)}</strong>
      <small>1 美元兌人民幣 · 參考匯率資料日 {displayDates(last[0])}</small></p>}
    <p className="source-note">歐洲央行（ECB）每日公布，由兩組歐元匯率換算；非市場收盤價。</p>
    {rate?.status !== 'ok' && <p className="source-note" role="status">{displayDates(rate?.missingReason ?? '暫無 ECB 參考匯率。')}</p>}
    {rate?.history && rate.history.length > 1 && <TimeChart
      ariaLabel="ECB 美元／人民幣參考匯率折線"
      className="world-reference-plot"
      lines={[{ id: 'ecb-usdcny', color: RATES_COLORS[0],
        points: rate.history.map(([time, value]) => ({ time, value })) }]}
      format={value => formatPrice(value, 4)}
    />}
    {rate && <Provenance data={rate} formatDates={displayDates} />}
  </article>;
}

export default function WorldAssetsView({
  view,
  openChart,
}: {
  view: "commodities" | "fx";
} & Pick<PageProps, 'openChart'>) {
  const [gallery, setGallery] = useState(false);
  const active = usePageActive();
  const [attempt, setAttempt] = useState(0);
  const [data, setData] = useState(() => recentManifest);
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (!active) return;
    let request: AbortController | undefined;
    function refresh() {
      request?.abort();
      if (document.hidden) return;
      const controller = new AbortController();
      request = controller;
      void fetchResearch("world-assets", worldAssetsSchema, controller.signal).then(snapshot => {
        if (!controller.signal.aborted) {
          recentManifest = snapshot;
          setData(snapshot);
          setError(undefined);
        }
      }, () => {
        if (!controller.signal.aborted) setError("公開快照讀取失敗");
      });
    }
    refresh();
    document.addEventListener('visibilitychange', refresh);
    return () => {
      request?.abort();
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [active, attempt]);
  const refreshButton = <button type="button" className="ghost-button" onClick={() => setAttempt(n => n + 1)}>重新讀取快照</button>;
  if (!data) return <><Status error={error} />{error && refreshButton}</>;
  const dates = assetSnapshotDates(keys[view].filter(id => id !== 'usdcny').map(id => data.series[id]));
  return (
    <>
      <div className="asset-view-controls" role="group" aria-label={view === 'fx' ? '匯率顯示方式' : '商品顯示方式'}>
        <button type="button" className="ghost-button" aria-pressed={!gallery} onClick={() => setGallery(false)}>清單</button>
        <button type="button" className="ghost-button" aria-pressed={gallery} onClick={() => setGallery(true)}>連續看全部圖表（{keys[view].length + (view === 'commodities' ? 1 : 0)}）</button>
        {refreshButton}
      </div>
      <p className="source-note">{dates && <>已完成日 K 資料日 {displayDates(dates)} · </>}快照更新 {formatDateTime(data.generatedAt)}（台北）。</p>
      {error && <Status error={`${error}，沿用上次讀取的快照。`} />}
      <HelpDisclosure label="報價與商品說明">
        {view === "commodities"
          ? "原物料期貨日 K；來源按近月合約銜接，展期日期與價差調整規則未完整揭露，非現貨價格。"
          : "匯率日K為延遲參考報價；非銀行牌告或 Fed 統計匯率，美元／人民幣另以 ECB 每日參考價折線顯示，不是市場收盤價。"}
      </HelpDisclosure>
      {!gallery ? <section className="card asset-list" aria-label={view === 'fx' ? '匯率清單' : '原物料清單'}>
        {keys[view].map(id => id === 'usdcny' ? <YuanRow key={id} rate={data.series[id]?.cnyReference} /> : <AssetRow key={id} id={id} asset={data.series[id]} openChart={options => openChart({ ...options,
          list: chartList(view === 'fx' ? '匯率' : '原物料', keys[view].filter(key => key !== 'usdcny').map(key => WORLD_ASSETS.find(item => item.id === key)!)) })} />)}
      </section> : <div>
        {keys[view].map((id) =>
          id === 'usdcny' ? <UsdCnyReference key={id} rate={data.series[id]?.cnyReference} /> : data.series[id] ? (
            <AssetChart key={id} id={id} asset={data.series[id]} openChart={openChart} />
          ) : (
            <p key={id} role="status">
              {id} 暫無 K 線資料
            </p>
          ),
        )}
      </div>}
      {view === 'fx' && !gallery && <UsdCnyReference rate={data.series.usdcny?.cnyReference} />}
      {view === 'commodities' && <section className="world-crypto" aria-label="加密現貨">
        <h2>加密現貨 · 24 小時交易</h2>
        <p className="source-note">BTC/USDT 為 Binance 現貨。24 小時快照與下方的已完成日 K 分開顯示。</p>
        <BitcoinTicker key={attempt} active={active} />
        {!gallery && data.series.btcusdt ? <div className="card asset-list">
          <AssetRow id="btcusdt" asset={data.series.btcusdt} openChart={openChart} />
        </div> : <BitcoinChart asset={data.series.btcusdt} openChart={openChart} />}
      </section>}
    </>
  );
}
