const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-e414a289c781`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-C7xyQcWq.js","assets/ChartEngine-CdZQw7Bn.css","assets/ChartPage-B3WT40AW.css","assets/ChartPage-C23eAsfp.js","assets/ChartPePane-CDSzm3Mo.js","assets/Common-BFJZpRXW.js","assets/Common-CFZVqAgr.css","assets/ConsoleDialog-CAvi057_.js","assets/ConsolePage-CWZWJkfP.js","assets/ConsolePage-KlErQxlL.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-D9z2eI8N.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/DrawableCandleChart-clIOZ1oV.js","assets/EdgeYahooProvider-D5UmykYC.js","assets/EntrySimulator-BzTIKeun.js","assets/EntrySimulator-C5BUwgt7.css","assets/ExtendedQuotes-DucbW7Jy.js","assets/FinancialHistory-DflO5y1s.js","assets/FinancialsPage-C66jQt8x.js","assets/FinancialsPage-sjoVymNZ.css","assets/IconButton-DvO4BGno.js","assets/IndicatorRegistry-B4JF7sTn.js","assets/JapanRatesView-DNsFCda4.js","assets/LiveQuotes-BAzv9eyI.js","assets/MarketDate-DaaMLor-.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-CDDlgIkP.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-CgxKh6B9.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-D4CFDhlj.js","assets/OfficialAlerts-cY8B-bvI.js","assets/PageFooterNote-BgiDdB0l.js","assets/PeRiverCard-0Qvwh_dI.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverChart-DQo4JDBK.js","assets/RatesView-MFfEtcxp.js","assets/RelativeStrengthPanel-kmC89x9Z.js","assets/ReportGate-Ctheo1-v.js","assets/ScreenerPage-DCUI1k3O.css","assets/ScreenerPage-DXJzu7Vz.js","assets/SecRadar-C0rOaQJ2.js","assets/SentimentPage-Ccy6brRm.js","assets/SentimentPage-DMj_DAbw.css","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-Dn9PSXA5.js","assets/StockResearch-dsZTFlnB.js","assets/SymbolCatalog-CGnnnd97.js","assets/ThemesPage-DQUn6uuH.css","assets/ThemesPage-DhYPEWsj.js","assets/TimeChart-5PRhCb6o.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CKbxGm2F.css","assets/WarrantsPage-DxlGA_3i.js","assets/WorldAssetsView-CVDdVc8G.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-D6VqySFg.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-C2U1tph1.js","assets/breakouts-Bpzme-kc.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-FJkaMY6X.js","assets/chart-CfD6Q502.js","assets/chevron-down-VfKSjjOc.js","assets/dataSources-DL2Z-516.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-BBerhfwV.css","assets/index-SLBGqSkg.js","assets/index-jh05VtuY.js","assets/indexCandleDay-ByeqfJVu.js","assets/indexMaParameters-_dfm3ILd.js","assets/industryNames-C9L1Q4bg.js","assets/info-IeeVRR20.js","assets/layers-Ca8CaxO4.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BHuIBT2z.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-DRZkgfmk.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-D8sVBuPI.js","assets/rates-BCBmt31F.css","assets/rates-NnSKNHJx.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/sliders-horizontal-vPJS8Jsv.js","assets/stockPeEvidence-DHcogOk4.js","assets/storage-ZyFBKPSy.js","assets/supabase-BrCosHje.js","assets/themesView-CVlJjcLl.js","assets/twChips-B86xwzIY.js","assets/useDialogFocus-CkJPZcU1.js","assets/useLiveQuote-EFcHiz-e.js","assets/useMonthlyRevenue-BIF_aq7W.js","assets/useOwnedCashLedgers-DzDFDBVx.js","assets/workspace-BRGH2i5e.css","assets/workspace-DqdgyaUw.js","assets/worldPerformance-DqTtdu4r.js"];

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
