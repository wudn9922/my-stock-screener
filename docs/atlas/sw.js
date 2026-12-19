const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-70d598e8ce98`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-C737Ny__.js","assets/ChartEngine-CdZQw7Bn.css","assets/ChartPage-A9uPXmfn.js","assets/ChartPage-B3WT40AW.css","assets/ChartPePane-B5g19pGo.js","assets/Common-C2wLCilD.js","assets/Common-CFZVqAgr.css","assets/ConsoleDialog-CPKKKROw.js","assets/ConsolePage-Dj-WB97A.js","assets/ConsolePage-KlErQxlL.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-DmyOnEE_.js","assets/DrawableCandleChart-CKZq22ul.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-D9myGPje.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-DlkgrFYF.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/ExtendedQuotes-CX5OqnHQ.js","assets/FinancialHistory-BD6NmiCJ.js","assets/FinancialsPage-_iEoVvzW.js","assets/FinancialsPage-sjoVymNZ.css","assets/GrowthProvider-8DVynYy7.js","assets/IconButton-EqyzYHJY.js","assets/Inbox-Cq00V1IH.js","assets/Inbox-Dl0ldz2L.css","assets/IndicatorRegistry--zXvqVuQ.js","assets/JapanRatesView-BtXX1a2f.js","assets/LegacyImportCard-DJj3Rw-9.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-Be9HS61E.js","assets/MarketDate-DY_NNXgN.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-BB5XT3Qz.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-UcHR9Axw.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-GebMOH7h.js","assets/OfficialAlerts-B6zKMWlA.js","assets/PageFooterNote-BIELBbB-.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-DkuvEqt1.js","assets/PeRiverChart-BuJObQk9.js","assets/RatesView-DrEUwuWw.js","assets/RelativeStrengthPanel-D72kCRIt.js","assets/ReportGate-CP5XUqjS.js","assets/ScreenerPage-B8vHw0ZN.js","assets/ScreenerPage-DCUI1k3O.css","assets/SecRadar-Cvvdqqtb.js","assets/SentimentPage-DMj_DAbw.css","assets/SentimentPage-o5B6n5Y7.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-Dz8v5TjR.js","assets/StockResearch-B86gjgzV.js","assets/StorageAdminPanel-e6rSFDCf.js","assets/SymbolCatalog-D83WnP5_.js","assets/ThemesPage-DLtWhdfw.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-CAyoxinp.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-BS5bOD0i.js","assets/WarrantsPage-CKbxGm2F.css","assets/WorldAssetsView-ZgT0p2df.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-BIeavhP3.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-C0RNwWiR.js","assets/breakouts-CP2rrCOr.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CGE5YHGi.js","assets/chart-CfD6Q502.js","assets/chartStore-_peqJqD7.js","assets/chevron-down-B3KcL27-.js","assets/dataSources-DpGkObjC.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-B2z3FIbP.css","assets/index-CD48KBX4.js","assets/index-jh05VtuY.js","assets/indexCandleDay-mHRimIsD.js","assets/indexMaParameters-CB1n-7yf.js","assets/industryNames-C9L1Q4bg.js","assets/info-BNK4FebS.js","assets/layers-CeYpVQRE.js","assets/legacyImport-awY-823X.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BhGmAXk3.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-jnpRtRFz.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-cKQVqA8Y.js","assets/rates-B7zJj9pC.js","assets/rates-BCBmt31F.css","assets/rates-D6DALzRM.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/settingsApi-wnGSit22.js","assets/sliders-horizontal-BoHtQbjf.js","assets/stockPeEvidence-ongcrcgT.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-BuSZFIOV.js","assets/supabase-BrCosHje.js","assets/sync-B8_7gJhn.js","assets/themesMapModel-BPQzXXlk.js","assets/themesView-CVlJjcLl.js","assets/twChips-BY3K0nMA.js","assets/useDialogFocus-DjLpbvnO.js","assets/useLiveQuote-B1GeKo-M.js","assets/useMonthlyRevenue-KDwid9VO.js","assets/useOwnedCashLedgers-6mNfZGnF.js","assets/useStockParameters-BHKPF9Lg.js","assets/webPush-q-UIkN0A.js","assets/workspace-BRGH2i5e.css","assets/workspace-DDYVshDG.js","assets/worldPerformance-BUGdSYAo.js"];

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
