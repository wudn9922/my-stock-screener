const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-7a32e3d23709`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BEKoo-Rg.js","assets/ChartEngine-CrWz7Lf2.css","assets/ChartPage-C_9uwm98.js","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPePane-Cb3lH5rb.js","assets/Common-C_O_9FvV.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-Bl2k4Pmv.js","assets/ConsolePage-CD128X3X.js","assets/ConsolePage-DwV-mOgt.css","assets/DailyForeignFlow-BZAVcxF0.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DrawableCandleChart-ClsvvBOe.css","assets/DrawableCandleChart-DKPmr_s3.js","assets/EntrySimulator-CNL_4xoB.css","assets/EntrySimulator-DwyuKG5X.js","assets/FinancialsPage-D2QIThrK.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-Bk-S8YTr.js","assets/LiveQuotes-CiEM1ZQ9.js","assets/MarketCalendar-KRXYE27Q.js","assets/MarketClosures-Cl4u0-hD.js","assets/MarketTiming-Dje__h5m.js","assets/MarketsPage-BST3fgTu.css","assets/MarketsPage-jg8yejPx.js","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-Bg42seLy.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BOOFdskl.js","assets/OfficialAlerts-CcMmEK7z.js","assets/PageFooterNote-BC58w1KV.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-CxdBGf1p.js","assets/PeRiverChart-CoS0XjTa.js","assets/RatesView-Ca3eVWgK.js","assets/RelativeStrengthPanel-CakXWz_a.js","assets/ReportGate-CIy8uPPb.js","assets/ScreenerPage-BpZgFXDr.js","assets/ScreenerPage-CIMQe3az.css","assets/SecRadar-CVSfndSq.js","assets/StaticSeriesProvider-BDy5YTMF.js","assets/StockChartList-Dmd3tW1L.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-WI-rDKX0.js","assets/ThemesPage-CrSh5QYG.css","assets/ThemesPage-D4QIb_CQ.js","assets/TimeChart-BNf67rvU.css","assets/TimeChart-Dt1U5lvd.js","assets/VolumePanel-DHQon47i.js","assets/WarrantsPage-B7uS-akD.js","assets/WarrantsPage-CLyxZDYg.css","assets/WorldAssetsView-CYlogikq.js","assets/WorldPage-BPL6ysm7.js","assets/WorldPage-DYr2PJoi.css","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-C9Kjpz7I.js","assets/breakouts-D02RrGcS.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CHe8ifpf.js","assets/chart-GTtYNbSF.js","assets/chevron-down-De-1C53d.js","assets/dataSources-DtpG2lBv.js","assets/index-DjKjW5k6.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-C5J6XqP6.js","assets/indexMaParameters-B6_20hvl.js","assets/industryNames-C9L1Q4bg.js","assets/layers-B9wH6G5O.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-DMqXKuiN.js","assets/loadFailureReason-DicLkMX-.js","assets/qualityLabels-Dt6WumcW.js","assets/quoteStatus-CEehL-hH.js","assets/rates-CSQxt-s6.css","assets/rates-D6XNWJfp.js","assets/react-DPIr46qh.js","assets/sliders-horizontal-pviVr7bL.js","assets/storage-DECjFD06.js","assets/store-BzKDPTjV.js","assets/supabase-BrCosHje.js","assets/twChips-e6GmkX0C.js","assets/useDialogFocus-Bdi1lx9u.js","assets/workspace-BCu_NhKG.js","assets/workspace-CIvdokPF.css","assets/worldPerformance-DuEZBQ5H.js"];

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
