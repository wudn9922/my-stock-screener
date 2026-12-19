const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-3e51dbbfc789`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CdZQw7Bn.css","assets/ChartEngine-CxAV0t7M.js","assets/ChartPage-9X69xbun.js","assets/ChartPage-B3WT40AW.css","assets/ChartPePane-BqXcFqkN.js","assets/Common-CFZVqAgr.css","assets/Common-Cxkbs630.js","assets/ConsoleDialog-BApl_fJV.js","assets/ConsolePage-DxCG7H_A.js","assets/ConsolePage-KlErQxlL.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CIHvdpDB.js","assets/DrawableCandleChart-4de7sCAT.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-Bm2fRt1p.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-p8bD29Ez.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/ExtendedQuotes-BwbjGtEp.js","assets/FinancialHistory-InH7BvJ-.js","assets/FinancialsPage-DzdGOznt.js","assets/FinancialsPage-sjoVymNZ.css","assets/GrowthProvider-CEeZK3g6.js","assets/IconButton-D68j8qw6.js","assets/Inbox-Dfy_0Xx2.js","assets/Inbox-Dl0ldz2L.css","assets/IndicatorRegistry-CizYDXFl.js","assets/JapanRatesView-Df7yVbVU.js","assets/LegacyImportCard-DoDnRsZe.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-sukzXWec.js","assets/MarketDate-C8ML8RJS.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-BTUrw5-_.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-DAfyN8J1.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BC_MAaw9.js","assets/OfficialAlerts-DOfiKVSz.js","assets/PageFooterNote-CiPf6Iqq.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-CDqxebHn.js","assets/PeRiverChart-CAugXmgO.js","assets/RatesView-C7tIYMOa.js","assets/RelativeStrengthPanel-yRPNO9Wu.js","assets/ReportGate-1Kevqf-0.js","assets/ScreenerPage-BAYGqhWP.js","assets/ScreenerPage-DCUI1k3O.css","assets/SecRadar-Lv0VS8id.js","assets/SentimentPage-CG9I1jte.js","assets/SentimentPage-DMj_DAbw.css","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-_K-Smn-6.js","assets/StockResearch-DVK3NJ7d.js","assets/StorageAdminPanel-28-TImtG.js","assets/SymbolCatalog-C6OpIDGZ.js","assets/ThemesPage-CEJh3XJ_.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-BmTHyYC4.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CKbxGm2F.css","assets/WarrantsPage-RYhha4iY.js","assets/WorldAssetsView-qCiSqSl1.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-LHGKuYhu.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-DUZlMswc.js","assets/breakouts-5_zdowF1.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CAccQoxO.js","assets/chart-CfD6Q502.js","assets/chartStore-CMvP9d2Z.js","assets/chevron-down-m87cL77k.js","assets/dataSources-CtuOx3No.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-B2z3FIbP.css","assets/index-CFrZv_mw.js","assets/index-jh05VtuY.js","assets/indexCandleDay-BSL0IMWF.js","assets/indexMaParameters-CG5aQ5Ru.js","assets/industryNames-C9L1Q4bg.js","assets/info-C938SEPH.js","assets/layers-S0khHK36.js","assets/legacyImport-06ZQeEQK.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-D_-xX_eY.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-B5kyq-bt.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-0XGFTYQE.js","assets/rates-BCBmt31F.css","assets/rates-BQUqRoh3.js","assets/rates-BxmWNLNQ.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/settingsApi-NZZQ8hpq.js","assets/sliders-horizontal-n3CRtFcT.js","assets/stockPeEvidence-lK88ZUoz.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-BuSZFIOV.js","assets/supabase-BrCosHje.js","assets/sync--MfVF-V2.js","assets/themesMapModel-BPQzXXlk.js","assets/themesView-CVlJjcLl.js","assets/twChips-DUPSVXo8.js","assets/useDialogFocus-DufPpcLD.js","assets/useLiveQuote-mHYQfEEa.js","assets/useMonthlyRevenue-D3LIM26W.js","assets/useOwnedCashLedgers-DrdUa0ok.js","assets/useStockParameters-CqDyEld1.js","assets/webPush-C4DxEZJ6.js","assets/workspace-BRGH2i5e.css","assets/workspace-F8-ryXYJ.js","assets/worldPerformance-D-Y9Fj24.js"];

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
