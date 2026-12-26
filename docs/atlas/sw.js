const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-1ed166b9e47c`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-IUcDNWih.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-yiTYaDco.js","assets/ChartPePane-CGVnpQ_p.js","assets/Common-CFZVqAgr.css","assets/Common-Dh_eM4_y.js","assets/ConsoleDialog-FsuogXjE.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-D6UehdUv.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-HfULViCq.js","assets/DrawableCandleChart-CPblKrWi.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-Kso_GwkA.js","assets/EntrySimulator-DQqbinjd.css","assets/EntrySimulator-mL2hcmmP.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-DLk1g_E1.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-kooTOVRq.js","assets/GrowthProvider-C1JfaTJp.js","assets/IconButton-BYB43xtd.js","assets/Inbox-BxMuvc8b.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-Cx4sMTWz.js","assets/JapanRatesView-BGXr5WEq.js","assets/LegacyImportCard-BAuACyAk.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-Bx2CCDxe.js","assets/MarketDate-BF_00mZp.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-e3xKGQbb.js","assets/MexcCandleProvider-CVyrRk21.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-DZHmtiSh.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-DeryoDDo.js","assets/OfficialAlerts-BL2te5P7.js","assets/PageFooterNote-BhFEIHOT.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-BUvgTYFz.js","assets/PeRiverChart-CkdkPlDQ.js","assets/RatesView-BsMykXAf.js","assets/RelativeStrengthPanel-r5Kqk74b.js","assets/ReportGate-Db7PLqSs.js","assets/ScreenerPage-C6jI7FDs.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-B0Ahi2Ev.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-DH5uDfvr.js","assets/StockResearch-DgXLUhZd.js","assets/StorageAdminPanel-BkA5V0Dm.js","assets/SymbolCatalog-CUxhIhsy.js","assets/ThemesPage-lwF3uscy.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-B4OOPRHZ.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-DXTj6ZbC.js","assets/WorldAssetsView-BOhKphEp.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-pfR4POEj.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-DaqY84Wl.js","assets/breakouts-DghnODmF.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-pW_AU411.js","assets/chart-BG5hz0CS.js","assets/chartStore-Ah5oRkN-.js","assets/chevron-down-BcqKx68Y.js","assets/dataSources-Dx2BYli8.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BIdKrzKq.js","assets/index-BReFCEqD.css","assets/index-jh05VtuY.js","assets/indexCandleDay-DGPPLVtM.js","assets/indexMaParameters-C8WADVQV.js","assets/industryNames-C9L1Q4bg.js","assets/info-KSRSrmJQ.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BkaYHByt.js","assets/legacyImport-BQzkHw85.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-D3cVZwdU.js","assets/loadFailureReason-CVNMkjdf.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-ju75DeXm.js","assets/quoteStatus-BJ9DeDSn.js","assets/rates-B_-YGjLP.js","assets/rates-CBT2RCFM.css","assets/rates-Jko-XH3Q.js","assets/react-DPIr46qh.js","assets/settingsApi-BIOZcdp5.js","assets/sliders-horizontal-X-sHFwTg.js","assets/stockPeEvidence-BCD4LlLj.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-DYAOVW_2.js","assets/themesMapModel-urKnO-GD.js","assets/themesView-CVlJjcLl.js","assets/trash-2-qLcjWdMZ.js","assets/twChips-BWXrTHNw.js","assets/useChartHistoryLoad-DE0cGwk_.js","assets/useDialogFocus-BC7_NR-W.js","assets/useLiveExtendedQuote-Cswoc0ml.js","assets/useLiveQuote-BwHHckGq.js","assets/useMonthlyRevenue-DP6Q9hTd.js","assets/useOwnedCashLedgers-xAHVfkkQ.js","assets/useStockParameters-DmKWPNuh.js","assets/webPush-CayQC0g3.js","assets/workspace-Dm286kvi.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-NGd-1oft.js"];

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
