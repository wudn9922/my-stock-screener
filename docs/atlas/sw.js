const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-08eac0c34911`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-DgZwU3-9.js","assets/ChartPage-CYVx0uiK.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPePane-CXULErcT.js","assets/Common-CFZVqAgr.css","assets/Common-DjQzCJsC.js","assets/ConsoleDialog-Bo8Gcb3U.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-ISGDLZck.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CW1pSS0N.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-Dj-ItH1D.js","assets/EdgeYahooProvider-lbJ3tlD5.js","assets/EntrySimulator-CF8gS4Ia.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-DFNMH3b2.js","assets/FinancialsPage-BsGSQpWg.css","assets/FinancialsPage-CU2_GnEQ.js","assets/GrowthProvider-kL3w5h_i.js","assets/IconButton-DdqRpASo.js","assets/Inbox-BIjFz3I8.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-CUD5Shwv.js","assets/JapanRatesView-BSQnZ2Uv.js","assets/LegacyImportCard-C9yjfoRB.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DfGjBQdj.js","assets/MarketDate-Badvcyrj.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-OBLVOUuw.js","assets/MexcCandleProvider-7Z6QzRhZ.js","assets/MexcMarketChart-CYyALC7m.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-CYgEefC7.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-BrSR-7fG.js","assets/PageFooterNote-BMZwPz4h.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-D2xX1Wr-.js","assets/PeRiverChart-zIgxkg05.js","assets/RatesView-B4nyHk3L.js","assets/RelativeStrengthPanel-Tk3qbLI6.js","assets/ReportGate-CB1cSUP9.js","assets/ScreenerPage-hvf939Ym.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-JIAYDCkP.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-D6CX_r1P.js","assets/StockResearch-DK8dzqTa.js","assets/StorageAdminPanel-BBQFLBOm.js","assets/SymbolCatalog-BfMi8zJd.js","assets/ThemesPage-MWm8g4vq.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-CbtWG0si.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-JKPXDP3D.js","assets/WorldAssetsView-_IdW61Be.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-BMlBpVul.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-D5bXm8Yd.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/breakouts-w52W8zOB.js","assets/btcUsdtArchive-CtjUcehF.js","assets/chart-BG5hz0CS.js","assets/chartStore-B9wNsCp9.js","assets/chevron-down-DO3617HU.js","assets/dataSources-B78SRjY4.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CCIYOrrA.js","assets/index-BReFCEqD.css","assets/index-OqXv0kQP.js","assets/index-jh05VtuY.js","assets/indexCandleDay-DgxtfRxx.js","assets/indexMaParameters-CMb7JymF.js","assets/industryNames-C9L1Q4bg.js","assets/info-B2CqbHx3.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-FRA3eFli.js","assets/legacyImport-tz75qRP-.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-BghuqdOv.js","assets/loadFailureReason-f4t9Kla-.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-CiMVOWqP.js","assets/quoteStatus-DAQ1MEzB.js","assets/rates-CBT2RCFM.css","assets/rates-DPyu70Gh.js","assets/rates-Djls5I8l.js","assets/react-DPIr46qh.js","assets/settingsApi-B0zf9y6s.js","assets/sliders-horizontal-DwoG__Fw.js","assets/stockPeEvidence-CG6kQH9O.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-B5BMqtff.js","assets/themesMapModel-C9mTiYCn.js","assets/themesView-CVlJjcLl.js","assets/trash-2-B5nDpcrZ.js","assets/twChips-Bo-mvOJh.js","assets/useChartHistoryLoad-x-5oVS2p.js","assets/useDialogFocus-_UuSFTz9.js","assets/useLiveExtendedQuote-DpgHM5I9.js","assets/useLiveQuote-CsSUoD-Q.js","assets/useMonthlyRevenue-ByIeDe1n.js","assets/useOwnedCashLedgers-d0-f2Kz6.js","assets/useStockParameters-BRw6HUgy.js","assets/webPush-C24KSi_s.js","assets/workspace-9bQGutKF.css","assets/workspace-DfBgOZPS.js","assets/worldPerformance-BwgNHgJ8.js"];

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
