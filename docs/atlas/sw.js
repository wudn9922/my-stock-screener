const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-8f1c78bc4dbe`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CdZQw7Bn.css","assets/ChartEngine-DLTIoe4s.js","assets/ChartPage--s7SAutJ.js","assets/ChartPage-B3WT40AW.css","assets/ChartPePane-DnWvTxhK.js","assets/Common-CFZVqAgr.css","assets/Common-CQqnfF96.js","assets/ConsoleDialog-UCG6xRrY.js","assets/ConsolePage-BAvb8bzJ.css","assets/ConsolePage-CZkPtJFq.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-DyvhFj8y.js","assets/DrawableCandleChart-6XZMzqpC.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-CrL4AdPL.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-Dzy3aCce.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-CKjbbprq.js","assets/FinancialsPage-DHxRWYpH.js","assets/FinancialsPage-sjoVymNZ.css","assets/GrowthProvider-CXT83YRl.js","assets/IconButton-D_DW7k3J.js","assets/Inbox-CTgxV2Se.js","assets/Inbox-Dl0ldz2L.css","assets/IndicatorRegistry-wIZCa1uZ.js","assets/JapanRatesView-MSW4sMcD.js","assets/LegacyImportCard-Dr720G9d.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DjQ_VQrM.js","assets/MarketDate--ClTffkO.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-DjxcqRPk.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-D3IjjLxD.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-n_p9R74s.js","assets/OfficialAlerts-DVZOFKwE.js","assets/PageFooterNote-feFrSu70.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-xKNLNnS-.js","assets/PeRiverChart-DuvImMUt.js","assets/RatesView-KkSG1sNY.js","assets/RelativeStrengthPanel-CNpCBDp-.js","assets/ReportGate-DZ9c-tG9.js","assets/ScreenerPage-DCUI1k3O.css","assets/ScreenerPage-DsS8XLoO.js","assets/SecRadar-uK_9Q0jn.js","assets/SentimentPage-BD9fjmHK.js","assets/SentimentPage-DMj_DAbw.css","assets/StockChartList-BWwSwexe.js","assets/StockChartList-Bg7_xgOu.css","assets/StockResearch-DImZNCt4.js","assets/StorageAdminPanel-Dzpuhke4.js","assets/SymbolCatalog-DvL7A_Xy.js","assets/ThemesPage-BzfN0lTC.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-DtaoVwTu.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-8wrCxJHP.js","assets/WarrantsPage-CKbxGm2F.css","assets/WorldAssetsView-Dc4sA-WI.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-qNS-tEo0.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-CjzuVcHF.js","assets/breakouts-Aez6KPs8.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-Bg0OPVHx.js","assets/chart-CfD6Q502.js","assets/chartStore-BBly1HfF.js","assets/chevron-down-B_tCotIc.js","assets/dataSources-TMUTyWqb.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-B2z3FIbP.css","assets/index-CmMWt5sQ.js","assets/index-jh05VtuY.js","assets/indexCandleDay-_7vSoWvY.js","assets/indexMaParameters-CGitQ5A7.js","assets/industryNames-C9L1Q4bg.js","assets/info-BP9fIX1J.js","assets/layers-DT_Oq_Qe.js","assets/legacyImport-Cu29GRrj.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CebZ4lve.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-51Q9vYWi.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-D5gk-Cq0.js","assets/rates-BCBmt31F.css","assets/rates-BgeyxJ3o.js","assets/rates-D1eapEZE.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/settingsApi-CgL7UsHU.js","assets/sliders-horizontal-CAz7mmFd.js","assets/stockPeEvidence-v76CTbFB.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-BuSZFIOV.js","assets/supabase-BrCosHje.js","assets/sync-CuAmQZ0Z.js","assets/themesMapModel-BPQzXXlk.js","assets/themesView-CVlJjcLl.js","assets/twChips-CN-3b7L-.js","assets/useDialogFocus-BflsDTFU.js","assets/useLiveExtendedQuote-MD3TsoX_.js","assets/useLiveQuote-BAQvUkQi.js","assets/useMonthlyRevenue-B2kXX4L_.js","assets/useOwnedCashLedgers-CvHvXrtu.js","assets/useStockParameters-Dah3_AUK.js","assets/webPush-CcYNMp4p.js","assets/workspace-CTur5iLw.js","assets/workspace-CjKEbudh.css","assets/worldPerformance-n_qMUSlg.js"];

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
