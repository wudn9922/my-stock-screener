const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-3670fb038f13`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-CEOVAejG.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-alH8qdYV.js","assets/ChartPePane-DDC78O6b.js","assets/Common-CFZVqAgr.css","assets/Common-SsxnMdoj.js","assets/ConsoleDialog-Ci7cbVAz.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-DoTGlA3c.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CH4EGJX8.js","assets/DrawableCandleChart-D3rFjYOa.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-Cy8VtjQK.js","assets/EntrySimulator-DQqbinjd.css","assets/EntrySimulator-qs5xzDLW.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-lvJHguO_.js","assets/FinancialsPage-BsGSQpWg.css","assets/FinancialsPage-Cjbe0OD8.js","assets/GrowthProvider-BOi_W6Qm.js","assets/IconButton-DIxazYSI.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-CvzDlQ76.js","assets/InspectionReadout-ClNIJcQv.js","assets/JapanRatesView-L0cexrjL.js","assets/LegacyImportCard-DtlsDugB.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-Cx97zPua.js","assets/MarketDate-BjPM6IU8.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-2Rq31iOH.js","assets/MarketsPage-7R6G12Ke.css","assets/MexcCandleProvider-EQ7xnuzt.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-ve-VukrB.js","assets/MiniChart-CIYDFZDR.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-CjKRCSDp.js","assets/PageFooterNote-DTnGa18T.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-CbSR2ccT.js","assets/PeRiverChart-CE-a9Ii9.js","assets/RatesView-DAieD46u.js","assets/RelativeStrengthPanel-C8My1lC-.js","assets/ReportGate-CV5kUk3U.js","assets/ScreenerPage-DKQ0e82G.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-BsOj7hcM.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-DHxziLH6.js","assets/StockResearch-CaHAskrn.js","assets/StorageAdminPanel-CqnaoeR0.js","assets/SymbolCatalog-cY69Oeex.js","assets/ThemesPage-olp88Bja.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-DXsNYZET.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-fPtZkiIj.js","assets/WorldAssetsView-DTQ9D7Af.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-_jTA4FjO.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CjzNDDZL.js","assets/breakouts-BQXwKmY1.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-Bq2FHBMH.js","assets/chart-BG5hz0CS.js","assets/chartStore-DuVmaniy.js","assets/chevron-down-BnKNiksL.js","assets/dataSources-C5tPcLUd.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BE2Opk5G.js","assets/index-BReFCEqD.css","assets/index-jh05VtuY.js","assets/indexCandleDay-CMOSD4dB.js","assets/indexMaParameters-ZLg8VuX1.js","assets/industryNames-C9L1Q4bg.js","assets/info-XBYy5o76.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-CfONqZLx.js","assets/legacyImport-DciI0f2x.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-CRKFXeRO.js","assets/loadFailureReason-4o3MquQr.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-Bf2PPVEj.js","assets/quoteStatus-CgHxrXDa.js","assets/rates-CBT2RCFM.css","assets/rates-ChLcAUVS.js","assets/rates-xm57OLMq.js","assets/react-DPIr46qh.js","assets/settingsApi-BJK8BTIv.js","assets/sliders-horizontal-CVkmS70y.js","assets/stockPeEvidence-DVkI_kiD.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-tGOf6qyg.js","assets/themesMapModel-DX2DciFU.js","assets/themesView-CVlJjcLl.js","assets/trash-2-BP75Krr7.js","assets/twChips-nAhmQjpP.js","assets/useChartHistoryLoad-CbZanJC4.js","assets/useDialogFocus-tY8QGTe0.js","assets/useLiveExtendedQuote-QEyxJ6wV.js","assets/useLiveQuote-s6NMqXZL.js","assets/useMonthlyRevenue-CgbNUxyq.js","assets/useOwnedCashLedgers-BPYYZoJO.js","assets/useStockParameters-DpiqU7b2.js","assets/webPush-DZRgM5lM.js","assets/workspace-9bQGutKF.css","assets/workspace-B1VuyT89.js","assets/worldPerformance-Dgz__dh5.js"];

function isInScope(url) {
  return url.origin === scopeRoot.origin && url.pathname.startsWith(scopePath);
}

function isApiPath(pathname) {
  return pathname.startsWith('/api/') || pathname.startsWith(`${scopePath}api/`);
}

function isCacheableAsset(url) {
  if (!isInScope(url) || isApiPath(url.pathname)) return false;
  return (
    url.pathname.startsWith(assetsPath) ||
    url.pathname === new URL('startup.js', scopeRoot).pathname ||
    url.pathname === manifestURL.pathname ||
    iconURLs.some((iconURL) => url.pathname === iconURL.pathname)
  );
}

function extractBuildAssets(html) {
  const assets = new Map();
  for (const match of html.matchAll(/(?:src|href)\s*=\s*["']([^"']+)["']/gi)) {
    try {
      const url = new URL(match[1], scopeRoot);
      if (isCacheableAsset(url)) assets.set(url.href, url);
    } catch {
      // Ignore malformed or unsupported references in the generated HTML.
    }
  }
  return [...assets.values()];
}

async function fetchAndCache(cache, url) {
  const response = await fetch(new Request(url.href, { method: 'GET', credentials: 'same-origin' }));
  const responseURL = new URL(response.url || url.href);
  if (!response.ok || !isInScope(responseURL) || isApiPath(responseURL.pathname)) {
    throw new Error(`Could not cache scoped app resource: ${url.href}`);
  }
  await cache.put(url.href, response.clone());
  return response;
}

self.addEventListener('install', (event) => {
  if (SCREENER_MEMORY_ONLY) { event.waitUntil(self.skipWaiting()); return; }
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE);
      const response = await fetchAndCache(cache, scopeRoot);
      const html = await response.clone().text();
      const resources = new Map(
        [manifestURL, ...iconURLs, ...extractBuildAssets(html), ...BUILD_ASSETS.map(path => new URL(path, scopeRoot))]
          .filter(isCacheableAsset)
          .map((url) => [url.href, url]),
      );
      await Promise.all(
        [...resources.values()].map((url) => fetchAndCache(cache, url)),
      );
    })(),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const name of await caches.keys())
        if (name.startsWith(CACHE_PREFIX) && (SCREENER_MEMORY_ONLY || name !== CACHE)) await caches.delete(name);
      await self.clients.claim();
    })(),
  );
});

self.addEventListener('fetch', (event) => {
  if (SCREENER_MEMORY_ONLY) return;
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || !isInScope(url) || isApiPath(url.pathname)) return;

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(async () => {
        const cache = await caches.open(CACHE);
        return (await cache.match(scopeRoot.href)) ?? new Response('Offline', { status: 503 });
      }),
    );
    return;
  }

  if (isCacheableAsset(url))
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE);
        const hit = await cache.match(request, { ignoreVary: true });
        if (hit) return hit;
        const response = await fetch(request);
        const responseURL = new URL(response.url || request.url);
        if (response.ok && isInScope(responseURL) && !isApiPath(responseURL.pathname))
          await cache.put(request, response.clone());
        return response;
      })(),
    );
});
