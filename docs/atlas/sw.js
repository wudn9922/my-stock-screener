const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-d816de27d7df`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-Dj0j3jGz.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-UV9tMKuF.js","assets/ChartPePane-D98jXCuC.js","assets/Common-C8FXL18v.js","assets/Common-CFZVqAgr.css","assets/ConsoleDialog-CokZ2csM.js","assets/ConsolePage-BXtnLJBS.js","assets/ConsolePage-C752W-0R.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-jyoTOo-E.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/DrawableCandleChart-De1QrA_B.js","assets/EdgeYahooProvider-Bw95Oa0c.js","assets/EntrySimulator-CCgsQB9v.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BpbxqOcS.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-BpUnEXmj.js","assets/GrowthProvider-DFZ1tdd1.js","assets/IconButton-DDJ21_lp.js","assets/Inbox-BCHuKVzx.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-Dpi2bvlC.js","assets/JapanRatesView-CGZkCBW4.js","assets/LegacyImportCard-DsyuOyKa.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-ZQY1hST_.js","assets/MarketDate-DoHloJzn.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-CslymIh9.js","assets/MexcCandleProvider-CAWf1xQm.js","assets/MexcMarketChart-B4s9KdLP.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-DCzMCUhj.js","assets/OfficialAlerts-K3Li3ENU.js","assets/PageFooterNote-wL47NdtU.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-C2xDLY6s.js","assets/PeRiverChart-u1ZLDOwQ.js","assets/RatesView-FQrmrXu3.js","assets/RelativeStrengthPanel-CgYbWhjw.js","assets/ReportGate-BuM6zD4k.js","assets/ScreenerPage-B_SyOZEI.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-DhTgQOI_.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CD7JJmDk.js","assets/StockResearch-0pqyffBB.js","assets/StorageAdminPanel-Jni6oPZN.js","assets/SymbolCatalog-BMPzDl32.js","assets/ThemesPage-BBd84qGi.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-BBP4dq5Q.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-DN0X6XLp.js","assets/WorldAssetsView-BFYn9zkA.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-DyGCBVL6.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-BJpe0Jhl.js","assets/breakouts-C1iXS3Fk.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-RLOgm6-B.js","assets/chart-BG5hz0CS.js","assets/chartStore-D2Ce4BLn.js","assets/chevron-down-Dmg4HEFe.js","assets/dataSources-BIOq8o65.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BReFCEqD.css","assets/index-bMlSL6vV.js","assets/index-jh05VtuY.js","assets/indexCandleDay-T77FanzG.js","assets/indexMaParameters-rT0LIL3h.js","assets/industryNames-C9L1Q4bg.js","assets/info-DMdpRX5M.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BSi9I3Pd.js","assets/legacyImport-C06f9Wlp.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-DR49i_Vo.js","assets/loadFailureReason-xr5-kkUY.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-BLKxaxl3.js","assets/quoteStatus-DZwldMkM.js","assets/rates-Be9RMY1G.js","assets/rates-C0JoEE4c.js","assets/rates-CBT2RCFM.css","assets/react-DPIr46qh.js","assets/settingsApi-C7IbhqWn.js","assets/sliders-horizontal-ZHW1KoWT.js","assets/stockPeEvidence-BKcVo_mg.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-BdSXbVNt.js","assets/themesMapModel-HzPx8tXO.js","assets/themesView-CVlJjcLl.js","assets/trash-2-j5F3t5Of.js","assets/twChips-C0yPgXro.js","assets/useChartHistoryLoad-hcGWfzBT.js","assets/useDialogFocus-BnKZaX4u.js","assets/useLiveExtendedQuote-CsjOfVqi.js","assets/useLiveQuote-DsNmqNtF.js","assets/useMonthlyRevenue-CLVasYmP.js","assets/useOwnedCashLedgers-BAxpsbC3.js","assets/useStockParameters-D2PWsdUh.js","assets/webPush-B39bA5Uq.js","assets/workspace-Bf_9kdDR.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-CrV0efPl.js"];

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
