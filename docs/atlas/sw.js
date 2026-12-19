const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-df0a96d5c130`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-CdZQw7Bn.css","assets/ChartEngine-DBHwKg4t.js","assets/ChartPage-B3WT40AW.css","assets/ChartPage-BdwW_RdT.js","assets/ChartPePane-D2FQgxLA.js","assets/Common-CFZVqAgr.css","assets/Common-Ds_ByOmq.js","assets/ConsoleDialog-B2BaPdOP.js","assets/ConsolePage-2qxG0ll2.js","assets/ConsolePage-KlErQxlL.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-DZX6kxqn.js","assets/DrawableCandleChart-B1PzTY-v.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-C4S_gwRW.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-DaS5QeTi.js","assets/ExtendedQuotes-BsY_Of1g.js","assets/FinancialHistory-DEw70FTY.js","assets/FinancialsPage-D-xVWFsh.js","assets/FinancialsPage-sjoVymNZ.css","assets/IconButton-BZHQEAAZ.js","assets/IndicatorRegistry-DxEcUrXt.js","assets/JapanRatesView-C_61pxCy.js","assets/LiveQuotes-BBtcw_E_.js","assets/MarketDate-VX2YlzKg.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-CZh36r7Z.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-Bey9FZFw.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-siWHykXe.js","assets/OfficialAlerts-BMKbCBQF.js","assets/PageFooterNote-BAa6duev.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-pK3Grk-A.js","assets/PeRiverChart-BmgQs8rs.js","assets/RatesView-El4YjYJB.js","assets/RelativeStrengthPanel-mIJ79j5j.js","assets/ReportGate-BxrOeRsh.js","assets/ScreenerPage-BxCqkof9.js","assets/ScreenerPage-DCUI1k3O.css","assets/SecRadar-QFQubTAw.js","assets/SentimentPage-CJBY8lKr.js","assets/SentimentPage-DMj_DAbw.css","assets/StockChartList-2Ui_jJck.js","assets/StockChartList-Bg7_xgOu.css","assets/StockResearch-De735HUe.js","assets/SymbolCatalog-B5ZVspva.js","assets/ThemesPage-CSD8xhTs.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-CFSBcrQp.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CKbxGm2F.css","assets/WarrantsPage-D-cK6yie.js","assets/WorldAssetsView-L5TUrmcS.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-DyvLeMFs.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-CIpftBZ0.js","assets/breakouts-DDjPfH-w.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-cwW6WA1m.js","assets/chart-CfD6Q502.js","assets/chevron-down-BHriRZiT.js","assets/dataSources-BBETygJ7.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-BBerhfwV.css","assets/index-XriWI0EV.js","assets/index-jh05VtuY.js","assets/indexCandleDay-Bn5aKVqA.js","assets/indexMaParameters-CheNyuTs.js","assets/industryNames-C9L1Q4bg.js","assets/info-BgVJt391.js","assets/layers-CT1cJYfE.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-C_FyACt5.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-ChedCHPe.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-C9NJReru.js","assets/rates-BCBmt31F.css","assets/rates-YnVfo3ZE.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/sliders-horizontal-oxyUuFBK.js","assets/stockPeEvidence-CKb9wI6m.js","assets/storage-ZyFBKPSy.js","assets/supabase-BrCosHje.js","assets/themesView-CVlJjcLl.js","assets/twChips-BynN753R.js","assets/useDialogFocus-Dxlgh-Vk.js","assets/useLiveQuote-CjeQKM-f.js","assets/useMonthlyRevenue-lVrM9k-W.js","assets/useOwnedCashLedgers-BISXs7Ck.js","assets/workspace-BRGH2i5e.css","assets/workspace-BTXk_3Ic.js","assets/worldPerformance-CAsBLxs9.js"];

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
