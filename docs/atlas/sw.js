const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-41fa4dd0b2e3`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-V6rWVZdk.js","assets/ChartPage-BHtiuhHb.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPePane-Cf4Fubl5.js","assets/Common-BvH-K0bL.js","assets/Common-CFZVqAgr.css","assets/ConsoleDialog-B4PFVjRT.js","assets/ConsolePage-BTYiPQ1X.js","assets/ConsolePage-C752W-0R.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-C55ZIiS5.js","assets/DrawableCandleChart-BdDAaTO1.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-pGMflzbE.js","assets/EntrySimulator-C2HisFKH.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-CVxz5E6h.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-DFDkvvu9.js","assets/GrowthProvider-q9lLUTgB.js","assets/IconButton-MrlgyF7S.js","assets/Inbox-B_jXFymf.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-L-HRz_Hi.js","assets/JapanRatesView-5czdrKz7.js","assets/LegacyImportCard-D88cD0bb.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DQggFORJ.js","assets/MarketDate-Ce5SwUPb.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-BhnsmqUI.js","assets/MexcCandleProvider-DHjDqF6z.js","assets/MexcMarketChart-CVw5qfNl.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-V3bRPtv0.js","assets/OfficialAlerts-BQR1Op2N.js","assets/PageFooterNote-BvLwxjHD.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-Vzbi_fCc.js","assets/PeRiverChart-e0huJCZk.js","assets/RatesView-j1DIdeP1.js","assets/RelativeStrengthPanel-OQBijVYW.js","assets/ReportGate-DKcovr9p.js","assets/ScreenerPage-DLsxOrL2.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-CxzH49ZI.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-D4DBcbke.js","assets/StockResearch-CBSQ7dpW.js","assets/StorageAdminPanel-Df40ji_5.js","assets/SymbolCatalog-BaG91yoN.js","assets/ThemesPage-7mwp1RYQ.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-CMes7zl9.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-BsznnRmS.js","assets/WarrantsPage-Cdg4zBwH.css","assets/WorldAssetsView--rqX0MWy.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-C341qSFg.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-Db9B1F0Y.js","assets/breakouts-CbNIVgW8.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CoNXcMlf.js","assets/chart-BG5hz0CS.js","assets/chartStore-BmW-HJ1x.js","assets/chevron-down-CAI2cEFc.js","assets/dataSources-CcrxQLM1.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BReFCEqD.css","assets/index-BxwANnkC.js","assets/index-jh05VtuY.js","assets/indexCandleDay-BfFLv5Qj.js","assets/indexMaParameters-B83ud9z-.js","assets/industryNames-C9L1Q4bg.js","assets/info-BftkgnJr.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BguIAW10.js","assets/legacyImport-Cd5WV6BK.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-B-S_9gzf.js","assets/listPicker-BVT4wLnj.css","assets/loadFailureReason--cZ4sRt4.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-eDrgk0nV.js","assets/quoteStatus-DSNKqOOo.js","assets/rates-CBT2RCFM.css","assets/rates-CE7I7gwv.js","assets/rates-CG14y2ja.js","assets/react-DPIr46qh.js","assets/settingsApi-V47lg--Y.js","assets/sliders-horizontal-CxOhkoRn.js","assets/stockPeEvidence-Bmw_zQK5.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-D4KWvhaD.js","assets/themesMapModel-DI83beEl.js","assets/themesView-CVlJjcLl.js","assets/trash-2-B5v-9mHC.js","assets/twChips-BEBIEv-n.js","assets/useChartHistoryLoad-BeVcBnxB.js","assets/useDialogFocus-CUiPiald.js","assets/useLiveExtendedQuote-W1O7YC6O.js","assets/useLiveQuote-CRd-JdFa.js","assets/useMonthlyRevenue-CY55Hz-P.js","assets/useOwnedCashLedgers-BXGUL3B1.js","assets/useStockParameters-DurJ3fxP.js","assets/webPush-CGsqLhzv.js","assets/workspace-Cl4aC_EG.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-CF8N9_4M.js"];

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
