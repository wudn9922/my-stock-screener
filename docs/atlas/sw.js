const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-96593fce1455`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BEFN_eri.js","assets/ChartEngine-CrWz7Lf2.css","assets/ChartPage-CdDOMl7y.js","assets/ChartPage-Cvxdr5FQ.css","assets/ChartPePane-D2jABMyA.js","assets/Common-BpzPcPwZ.js","assets/Common-ghF4RX17.css","assets/ConsoleDialog-ByrOBC77.js","assets/ConsolePage-DVp00Hfm.js","assets/ConsolePage-DwV-mOgt.css","assets/DailyForeignFlow-C46yvPze.js","assets/DailyForeignFlow-n79WbaQb.css","assets/DrawableCandleChart-9G810FOv.js","assets/DrawableCandleChart-ClsvvBOe.css","assets/EntrySimulator-BLaaJhhN.js","assets/EntrySimulator-CNL_4xoB.css","assets/FinancialsPage-DZ4deqP8.js","assets/FinancialsPage-MrVY28Ln.css","assets/IndicatorRegistry-ivH4Yuqn.js","assets/JapanRatesView-DLJ4r4f4.js","assets/LiveQuotes-sqMhm_pg.js","assets/MarketCalendar-ChD6PACr.js","assets/MarketClosures-BJ34XNAK.js","assets/MarketTiming-DRe0fJVp.js","assets/MarketsPage-BST3fgTu.css","assets/MarketsPage-CGFhC7ld.js","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-uqu1xk-o.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-DcAjZgE2.js","assets/OfficialAlerts-Cb9yA1t1.js","assets/PageFooterNote-DBL1IoL6.js","assets/PeRiverCard-CQuBlGuS.css","assets/PeRiverCard-Cb20cv6a.js","assets/PeRiverChart-S17ZUnhS.js","assets/RatesView-D3tghx1H.js","assets/RelativeStrengthPanel-BwfAJqV3.js","assets/ReportGate-CGPyGfK_.js","assets/ScreenerPage-CIMQe3az.css","assets/ScreenerPage-Cos7wKzL.js","assets/SecRadar-CzYcU_88.js","assets/StaticSeriesProvider-Bqc6V8Pc.js","assets/StockChartList-DsNA5_r-.js","assets/StockChartList-r1kNL99J.css","assets/StockResearch-B24oDqqN.js","assets/ThemesPage-CR16rLAC.js","assets/ThemesPage-CrSh5QYG.css","assets/TimeChart-BNf67rvU.css","assets/TimeChart-BYo7RXRA.js","assets/VolumePanel-C4-aTJOD.js","assets/WarrantsPage-CLyxZDYg.css","assets/WarrantsPage-Dqs4Nznv.js","assets/WorldAssetsView-COq4YoCN.js","assets/WorldPage-BfpQOU2y.js","assets/WorldPage-DYr2PJoi.css","assets/analysisComparisons-_qnARJxD.js","assets/analysisComparisons-ohoCdf2H.css","assets/arrow-up-C7rhbqqU.js","assets/breakouts-ClH6vqLw.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DEzucl41.js","assets/chart-GTtYNbSF.js","assets/chevron-down-ClEuzYlo.js","assets/dataSources-Q0vxSxur.js","assets/index-Cg6mssu5.js","assets/index-deH25JUs.css","assets/index-jh05VtuY.js","assets/indexCandleDay-Cx8mBZye.js","assets/indexMaParameters-Dgj93hSw.js","assets/industryNames-C9L1Q4bg.js","assets/layers-Y6WeQTPy.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-CY6ftdhn.css","assets/listPicker-DQjsrC66.js","assets/loadFailureReason-JN_qrY_m.js","assets/qualityLabels-CqSCi-xw.js","assets/quoteStatus-Dclre-O-.js","assets/rates-CSQxt-s6.css","assets/rates-DR2ihw5W.js","assets/react-DPIr46qh.js","assets/sliders-horizontal-UamOp11l.js","assets/storage-DECjFD06.js","assets/store-DqfagIo-.js","assets/supabase-BrCosHje.js","assets/twChips-C1d490-8.js","assets/useDialogFocus-D2nEgeYG.js","assets/workspace-CIvdokPF.css","assets/workspace-bGk-fU3g.js","assets/worldPerformance-BIo6hciV.js"];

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
