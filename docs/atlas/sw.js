const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-4fccd3710538`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-ZRznq9g8.js","assets/ChartPage-C1lDoSZI.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPePane-D6Z16_TV.js","assets/Common-CFZVqAgr.css","assets/Common-CXaWzyHF.js","assets/ConsoleDialog-Ba8nCdcO.js","assets/ConsolePage-BHzVsHH7.js","assets/ConsolePage-C752W-0R.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CWj_yhaw.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-DcYPz94B.js","assets/EdgeYahooProvider-BrZ-o5fa.js","assets/EntrySimulator-DQqbinjd.css","assets/EntrySimulator-rsPDynOR.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-CNe0yewX.js","assets/FinancialsPage-BsGSQpWg.css","assets/FinancialsPage-CXSv4N1G.js","assets/GrowthProvider-Ceo5HnzB.js","assets/IconButton-F_kABANH.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-CXn0LSJR.js","assets/InspectionReadout-DEfuJT_2.js","assets/JapanRatesView-DMPkZWGO.js","assets/LegacyImportCard-BwsXQs67.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-C8Gqm5Ny.js","assets/MarketDate-Ds-IQyhW.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-DZRoiyFG.js","assets/MexcCandleProvider-BKcidZ8O.js","assets/MexcMarketChart-D3cPBDQk.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-BkB8l3ps.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-N3T4TmoW.js","assets/PageFooterNote-al4WQOjV.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-_BD0TP8g.js","assets/PeRiverChart-D-3WeR6j.js","assets/RatesView-C5lVFRUm.js","assets/RelativeStrengthPanel-B1kbsW_T.js","assets/ReportGate-lPhH74JW.js","assets/ScreenerPage-BRZkB_SZ.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-BQhIcWek.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CttS3tX7.js","assets/StockResearch-C3LpVhc9.js","assets/StorageAdminPanel-DdC7TDvI.js","assets/SymbolCatalog-DUkmkAo1.js","assets/ThemesPage-B2YhgO9a.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-B5ieqi3a.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-DXOevMDi.js","assets/WorldAssetsView-BL4eECcM.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-l0koxGKh.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-YIcEgR8W.js","assets/breakouts-DbEXrQbS.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DlHr53h1.js","assets/chart-BG5hz0CS.js","assets/chartStore-nOomgQfD.js","assets/chevron-down-BbSLBmVY.js","assets/dataSources-ifDDaEcC.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CCIYOrrA.js","assets/index-BReFCEqD.css","assets/index-Cbm6L0eV.js","assets/index-jh05VtuY.js","assets/indexCandleDay-D8XvnxiC.js","assets/indexMaParameters-CJdvMPsT.js","assets/industryNames-C9L1Q4bg.js","assets/info-DZQ6iYAs.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-Cu_DGkct.js","assets/legacyImport-D8bCvkCq.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-CHZpI-7t.js","assets/loadFailureReason-nKgJ19ov.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-DA8bATVh.js","assets/quoteStatus-GuapXPSK.js","assets/rates-BqaQD3fq.js","assets/rates-CBT2RCFM.css","assets/rates-CISUIJke.js","assets/react-DPIr46qh.js","assets/settingsApi-BVEtYIsg.js","assets/sliders-horizontal-DAjBRpTC.js","assets/stockPeEvidence-BV1yLXi6.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-wLuawKkJ.js","assets/themesMapModel-CqVD-sLk.js","assets/themesView-CVlJjcLl.js","assets/trash-2-DlBNwuWW.js","assets/twChips-Cl-FfRql.js","assets/useChartHistoryLoad-BQd4YZ7d.js","assets/useDialogFocus-D726O6rH.js","assets/useLiveExtendedQuote-Bfbq0Z_V.js","assets/useLiveQuote-C9aHZh8D.js","assets/useMonthlyRevenue-DY3lHblB.js","assets/useOwnedCashLedgers-l4bOcGtc.js","assets/useStockParameters-DIgjbTio.js","assets/webPush-2Z7KTXCZ.js","assets/workspace-9bQGutKF.css","assets/workspace-Mdb38Zwq.js","assets/worldPerformance-CrnztuRN.js"];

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
