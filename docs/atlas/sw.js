const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-86fa777e67c2`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-D3sZmA4M.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-Dl9R6tuu.js","assets/ChartPePane-BaQw4Ffd.js","assets/Common-CFZVqAgr.css","assets/Common-lAaHcxa3.js","assets/ConsoleDialog-C7wwl68I.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-CQ3BAQ2d.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-Bm-DJVZH.js","assets/DrawableCandleChart-DIcRPsSz.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-BiEI9ZqT.js","assets/EntrySimulator-DQqbinjd.css","assets/EntrySimulator-yV1-WXut.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-Cajbn7SZ.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-toKUw4JM.js","assets/GrowthProvider-CIncmM9X.js","assets/IconButton-D3qQMlNn.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-DM7PP0Dt.js","assets/InspectionReadout-DRyIBHR9.js","assets/JapanRatesView-6RPYlnPo.js","assets/LegacyImportCard-7B4vxFd0.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-CS-Fc9o5.js","assets/MarketDate-piTbKA7F.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-CGlOiej8.js","assets/MexcCandleProvider-CtG2WdjA.js","assets/MexcMarketChart-ClXmduy0.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-CCY43ev4.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-yTsENvM2.js","assets/PageFooterNote-CxUIc63J.js","assets/PanelBoundary-B91mTEOK.js","assets/PanelBoundary-BM5WrAgD.css","assets/PeRiverChart-W1w1VsEP.js","assets/RatesView-jrVClba4.js","assets/RelativeStrengthPanel-qkeXHJao.js","assets/ReportGate-Bwf71BzN.js","assets/ScreenerPage-CIIF5Ujj.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-C3MuZGvY.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-nrhEA7WN.js","assets/StockResearch-DZ3ew8nB.js","assets/StorageAdminPanel-Cflf7Mzn.js","assets/SymbolCatalog-CTQQ__Vj.js","assets/ThemesPage-DnskPFSE.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-BqK7jFMB.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-DBxsUxOH.js","assets/WorldAssetsView-DVQJQ1AY.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-BZHxbQIN.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-DNbmrRdn.js","assets/breakouts-CdvUWNaK.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BWqrzLob.js","assets/chart-BG5hz0CS.js","assets/chartStore-DZ-ZrZWQ.js","assets/chevron-down-B5y1JHyO.js","assets/dataSources-Lh4u--Cg.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BReFCEqD.css","assets/index-CGqaebfw.js","assets/index-jh05VtuY.js","assets/indexCandleDay-BthMeHFh.js","assets/indexMaParameters-zd0Gzesj.js","assets/industryNames-C9L1Q4bg.js","assets/info-DLYNdQlj.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-vio7K6Xm.js","assets/legacyImport-__BElmhT.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-r6-cpaw4.js","assets/loadFailureReason-BFsIW8WL.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-B9D7pYQy.js","assets/quoteStatus-BS4Fpy40.js","assets/rates-CBT2RCFM.css","assets/rates-D-1Nevx6.js","assets/rates-F33WLNF7.js","assets/react-DPIr46qh.js","assets/settingsApi-BkaJTEZ3.js","assets/sliders-horizontal-sKDtaDID.js","assets/stockPeEvidence-LP64o8f8.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-DXCBl_rv.js","assets/themesMapModel-DxvX1c6y.js","assets/themesView-CVlJjcLl.js","assets/trash-2-BWCcsavL.js","assets/twChips-Bt309FFS.js","assets/useChartHistoryLoad-B0HbnbOe.js","assets/useDialogFocus-CYqEeTwX.js","assets/useLiveExtendedQuote-DWzHn-ne.js","assets/useLiveQuote-YJqgiKxa.js","assets/useMonthlyRevenue-DI_7uHL9.js","assets/useOwnedCashLedgers-DV4-bXSj.js","assets/useStockParameters-WHVZz8Bg.js","assets/webPush-BreOyebD.js","assets/workspace-DS5BTHbX.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-DKsSHcPr.js"];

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
