const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-857eb2d01411`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-B-3Nmbgg.js","assets/ChartEngine-CdZQw7Bn.css","assets/ChartPage-B3WT40AW.css","assets/ChartPage-Cq5-71hn.js","assets/ChartPePane-DzX4t-jU.js","assets/Common-CFZVqAgr.css","assets/Common-ihpjPC5m.js","assets/ConsoleDialog--D9_b8Z9.js","assets/ConsolePage-CUXYLQJT.js","assets/ConsolePage-KlErQxlL.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-Cu8ChUev.js","assets/DrawableCandleChart-C6DteSLv.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-CFh6T_Qh.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-Dg-ZvL4r.js","assets/ExtendedQuotes-BXU_fUp8.js","assets/FinancialHistory-JyCbvxD5.js","assets/FinancialsPage-CKOByBEl.js","assets/FinancialsPage-sjoVymNZ.css","assets/IconButton-DpctwLJX.js","assets/IndicatorRegistry-B8hKWvuG.js","assets/JapanRatesView-lmQ-jsnq.js","assets/LiveQuotes-C3AFhy90.js","assets/MarketDate-v3hf8Ir7.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-DOY8BgXo.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-Ct4-5a8k.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-BN-WZdTZ.js","assets/OfficialAlerts-I2V1mZ70.js","assets/PageFooterNote-CHdStsdN.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-Dd57coN2.js","assets/PeRiverChart-RpGkDCka.js","assets/RatesView-Bp8t510N.js","assets/RelativeStrengthPanel-C--8u8O3.js","assets/ReportGate-Bdc9BDBJ.js","assets/ScreenerPage-C9JkLgKA.js","assets/ScreenerPage-DCUI1k3O.css","assets/SecRadar-BA_tKfWp.js","assets/SentimentPage-DMj_DAbw.css","assets/SentimentPage-Dd3Z84nc.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CUOmCdu4.js","assets/StockResearch-CJvuKb0M.js","assets/SymbolCatalog-BXQkt0BS.js","assets/ThemesPage-B3i0Kcv8.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-CXrwpv04.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CKbxGm2F.css","assets/WarrantsPage-LWQH3mMu.js","assets/WorldAssetsView-B3Oa7b1f.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-DAGcR26s.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-Bd2SUC9F.js","assets/breakouts-Da0_C5kn.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-6a_bT2El.js","assets/chart-CfD6Q502.js","assets/chevron-down-CXOIPgY4.js","assets/dataSources-buX3pRRV.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-BBerhfwV.css","assets/index-BGkqcGS-.js","assets/index-jh05VtuY.js","assets/indexCandleDay-BAEMILl8.js","assets/indexMaParameters-Cfdbharw.js","assets/industryNames-C9L1Q4bg.js","assets/info-3wpmgji_.js","assets/layers-VunP-WYW.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BoRer3CA.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-Bweq-iII.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-DmudX9Mz.js","assets/rates-BCBmt31F.css","assets/rates-CPocgQZZ.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/sliders-horizontal-DmBUIfzx.js","assets/stockPeEvidence-B7LOyZtj.js","assets/storage-ZyFBKPSy.js","assets/supabase-BrCosHje.js","assets/themesView-CVlJjcLl.js","assets/twChips-pS6loSv8.js","assets/useDialogFocus-iSOFiyKL.js","assets/useLiveQuote-Bg1rPhIH.js","assets/useMonthlyRevenue-DdK7FehX.js","assets/useOwnedCashLedgers-BX8etz1G.js","assets/workspace-BRGH2i5e.css","assets/workspace-xlfkUmVy.js","assets/worldPerformance-BZQzidrh.js"];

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
