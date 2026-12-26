const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-d484ee4d7e13`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-C6xjwzqb.js","assets/ChartPage-C7ncB4xC.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPePane-DHYDrMyo.js","assets/Common-CFZVqAgr.css","assets/Common-CNib2vso.js","assets/ConsoleDialog-DRDzni_d.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-XuTfRmfg.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-D8LDiONs.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-xBVnSQg5.js","assets/EdgeYahooProvider-Buh9oVPQ.js","assets/EntrySimulator-BNQgfsxE.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BRR1M2j0.js","assets/FinancialsPage-BcCy9htj.js","assets/FinancialsPage-BsGSQpWg.css","assets/GrowthProvider-CJtfU5uX.js","assets/IconButton-C_-Sxu3h.js","assets/Inbox-Bv3iff7v.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-KS3xw-Fz.js","assets/JapanRatesView-BaZ70JFG.js","assets/LegacyImportCard-C_RsCw1C.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-De8jgQZM.js","assets/MarketDate-BzgotVu9.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-qxnxwrZX.js","assets/MexcCandleProvider-DndX0wjU.js","assets/MexcMarketChart-B6HZlPAP.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-BddqHnp_.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-CYKNKS7B.js","assets/PageFooterNote-D5nYuNbC.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-DlSSalIt.js","assets/PeRiverChart-Dkw9gN5r.js","assets/RatesView-BLNfyLjr.js","assets/RelativeStrengthPanel-BShQT3QR.js","assets/ReportGate-DdKp-xHB.js","assets/ScreenerPage-WKqDu7Hu.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-yzrtr6h6.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-pXFLP3Fn.js","assets/StockResearch-CKjgjN-K.js","assets/StorageAdminPanel-DIrHcMwl.js","assets/SymbolCatalog-G_VigiQf.js","assets/ThemesPage-4qe9oE3a.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-DHZ4Uk9K.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-DxMMEaTj.js","assets/WorldAssetsView-D2qqWAt6.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-KgFX5VAg.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CrdMHqsY.js","assets/breakouts-BC0YUn9f.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-I2YR8Nyf.js","assets/chart-BG5hz0CS.js","assets/chartStore-DqX_vZry.js","assets/chevron-down-B3rcnXsn.js","assets/dataSources-B998ZNur.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BReFCEqD.css","assets/index-CCtadJT1.js","assets/index-jh05VtuY.js","assets/indexCandleDay-C86KWuKG.js","assets/indexMaParameters-DEaI6Owq.js","assets/industryNames-C9L1Q4bg.js","assets/info-f1xtyEA0.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-DtdHFud8.js","assets/legacyImport-CQp0Jl0N.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-CG3YSXVG.js","assets/loadFailureReason-DlTZXiB4.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-BCueNdG0.js","assets/quoteStatus-1GyHPDa2.js","assets/rates-B4e4Vm8l.js","assets/rates-CBT2RCFM.css","assets/rates-DBx0bELe.js","assets/react-DPIr46qh.js","assets/settingsApi-uafjLVxk.js","assets/sliders-horizontal-DzYbmB_8.js","assets/stockPeEvidence-CPRFyjBu.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-D2r_EAof.js","assets/themesMapModel-CasEgp1l.js","assets/themesView-CVlJjcLl.js","assets/trash-2-B2JmRW1x.js","assets/twChips-xQctUzBN.js","assets/useChartHistoryLoad-BTgCTCjL.js","assets/useDialogFocus-beiU8cp9.js","assets/useLiveExtendedQuote-DZUDL3X3.js","assets/useLiveQuote-CbLSEZjI.js","assets/useMonthlyRevenue-Do3QovF0.js","assets/useOwnedCashLedgers-LgdLAO-z.js","assets/useStockParameters-CtevCnyh.js","assets/webPush-BBuIZ_bx.js","assets/workspace-9bQGutKF.css","assets/workspace-DI7Mv7F6.js","assets/worldPerformance-DOiST1Ys.js"];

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
