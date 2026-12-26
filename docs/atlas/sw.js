const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-c7c366fb4284`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-Cp8xZCdC.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-Dkqpjjlx.js","assets/ChartPePane-Dks58qHP.js","assets/Common-CFZVqAgr.css","assets/Common-CsCNosAO.js","assets/ConsoleDialog-dbyaSvqW.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-CpzuLruO.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-DQCu6YKi.js","assets/DrawableCandleChart-BAs1eq7X.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-DTCBrZ_s.js","assets/EntrySimulator-DQqbinjd.css","assets/EntrySimulator-zfCE-XVy.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-C6_V7aqB.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-D25GZHFm.js","assets/GrowthProvider-BVJJSPML.js","assets/IconButton-CpthyOwI.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-DEjJwUTN.js","assets/InspectionReadout-B-mVFb12.js","assets/JapanRatesView-CJVg8GeJ.js","assets/LegacyImportCard-CnbpkENG.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-hKojknvO.js","assets/MarketDate-DaGG9YAQ.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-BwKzRMZB.js","assets/MexcCandleProvider-D2cZTZPJ.js","assets/MexcMarketChart-BLmeQZwd.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-C5fTRAGY.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-DBC7Gmrd.js","assets/PageFooterNote-DsZ0rf0H.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-Dfn8YO_W.js","assets/PeRiverChart-CfpZ0fVV.js","assets/RatesView-CWEurICs.js","assets/RelativeStrengthPanel-DcDv9Khi.js","assets/ReportGate-BLiPgf1g.js","assets/ScreenerPage-DofCcVYh.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-CJObZlO4.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CaUk75Aj.js","assets/StockResearch-2keM-HiZ.js","assets/StorageAdminPanel-22rWXdy5.js","assets/SymbolCatalog-C_Zgj_Jg.js","assets/ThemesPage-CXOqKl6w.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-B-qTQ9C6.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-skbeOgYQ.js","assets/WorldAssetsView-q-aRp8a5.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-CbCP_99V.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CcJB26FK.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-RjHnvq0h.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-D-Mmw8HK.js","assets/chart-BG5hz0CS.js","assets/chartStore-Cep3FS1R.js","assets/chevron-down-FdQws-T3.js","assets/dataSources-CIcbp9Mo.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BReFCEqD.css","assets/index-e6RK8zKM.js","assets/index-jh05VtuY.js","assets/indexCandleDay-DKf5z0U6.js","assets/indexMaParameters-BHorwQAM.js","assets/industryNames-C9L1Q4bg.js","assets/info-DJFwHSkt.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-DRo769Bm.js","assets/legacyImport-Ws43QEl3.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-DupMXdYr.js","assets/loadFailureReason-DtggC931.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-CzUAACYW.js","assets/quoteStatus-Cae-nFbn.js","assets/rates-CBT2RCFM.css","assets/rates-DKnoasSK.js","assets/rates-OFiRDluf.js","assets/react-DPIr46qh.js","assets/settingsApi-BUJ_1yI5.js","assets/sliders-horizontal-Ba3R88mU.js","assets/stockPeEvidence-C53f2KMk.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-B_YCuU4s.js","assets/themesMapModel-Cl-f39rP.js","assets/themesView-CVlJjcLl.js","assets/trash-2-DXkxVATW.js","assets/twChips-DnKIcX9O.js","assets/useChartHistoryLoad-BA0HzFgk.js","assets/useDialogFocus-BAMFNqSS.js","assets/useLiveExtendedQuote-C-vMTZ83.js","assets/useLiveQuote-Cx9RXoJm.js","assets/useMonthlyRevenue-CsDNciAr.js","assets/useOwnedCashLedgers-CInNypSp.js","assets/useStockParameters-175d_X-i.js","assets/webPush-Bbsb2FCF.js","assets/workspace-DcYxAM7M.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-CpQy1dFY.js"];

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
