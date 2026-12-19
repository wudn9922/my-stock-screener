const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-726d0e44aba6`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-Bfv8tXRO.js","assets/ChartEngine-CdZQw7Bn.css","assets/ChartPage-B3WT40AW.css","assets/ChartPage-BDSx7YV2.js","assets/ChartPePane-CHIYmA11.js","assets/Common-CFZVqAgr.css","assets/Common-DVLLJqIn.js","assets/ConsoleDialog-DSsMl6LY.js","assets/ConsolePage-BAvb8bzJ.css","assets/ConsolePage-hFSFAwKm.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CF1H6dD2.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/DrawableCandleChart-_Tgmxm-j.js","assets/EdgeYahooProvider-Ce6-6Ihl.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-jxC78Yb1.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-qLKscZUI.js","assets/FinancialsPage-CnsweRYo.js","assets/FinancialsPage-sjoVymNZ.css","assets/GrowthProvider-BKvNHTQj.js","assets/IconButton-CzwO2XuM.js","assets/Inbox-Dl0ldz2L.css","assets/Inbox-W-4SzWnL.js","assets/IndicatorRegistry-D7P2NbW6.js","assets/JapanRatesView-BDEoNR34.js","assets/LegacyImportCard-BqYo-38y.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-CmM_uo7t.js","assets/MarketDate-CQWWVYjF.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-4jJwxAUQ.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-Bl0IT3NL.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BON1MizP.js","assets/OfficialAlerts-COiA1mdo.js","assets/PageFooterNote-B1hHSvPV.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-C_idMe46.js","assets/PeRiverChart-B0jqDHw2.js","assets/RatesView-DEl1LQCY.js","assets/RelativeStrengthPanel-BsTFMIrO.js","assets/ReportGate-C6SLr5A9.js","assets/ScreenerPage-By6CIITl.js","assets/ScreenerPage-DCUI1k3O.css","assets/SecRadar-DtmEGFQO.js","assets/SentimentPage-BYB-AWS6.js","assets/SentimentPage-DMj_DAbw.css","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-DoOV3oFV.js","assets/StockResearch-B9Rliku6.js","assets/StorageAdminPanel-DEkS4R8_.js","assets/SymbolCatalog-DMAwUDZH.js","assets/ThemesPage-BnVVk8FY.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-BtZwjaFj.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CKbxGm2F.css","assets/WarrantsPage-CjPtITFv.js","assets/WorldAssetsView-D7YFH0L3.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-CZZymDkF.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-DGkHLseB.js","assets/breakouts-CHFZlqQg.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-x-lnkUxv.js","assets/chart-CfD6Q502.js","assets/chartStore-xYwYIb3w.js","assets/chevron-down-gjZ3YFAD.js","assets/dataSources-K7N22EBE.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-B2z3FIbP.css","assets/index-CE-qpu_K.js","assets/index-jh05VtuY.js","assets/indexCandleDay-fK_KlgJh.js","assets/indexMaParameters-B7GZsr1H.js","assets/industryNames-C9L1Q4bg.js","assets/info-BDNXQ-NJ.js","assets/layers-Qor3CsE5.js","assets/legacyImport-DFXW9CvH.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-C6B9UePv.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-G10cmFSv.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-DcptGicO.js","assets/rates-BCBmt31F.css","assets/rates-BpYOM4Ff.js","assets/rates-DBDOagpT.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/settingsApi-sfoztwRL.js","assets/sliders-horizontal-CsP9q3vM.js","assets/stockPeEvidence-CSRlucIh.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-BG-9tgbP.js","assets/themesMapModel-BPQzXXlk.js","assets/themesView-CVlJjcLl.js","assets/twChips-DcJ4zd91.js","assets/useDialogFocus-DLft0fuv.js","assets/useLiveExtendedQuote-p7sGhSQl.js","assets/useLiveQuote-CS_qiJdY.js","assets/useMonthlyRevenue-CdSEnxm0.js","assets/useOwnedCashLedgers-jAu5SJ8F.js","assets/useStockParameters-wDXHiYZ_.js","assets/webPush-jdmAV1b0.js","assets/workspace-CjKEbudh.css","assets/workspace-DzLfwzV3.js","assets/worldPerformance-CNevmnfV.js"];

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
