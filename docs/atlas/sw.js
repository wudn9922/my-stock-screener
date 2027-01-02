const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-6550262d9f16`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-Bqh6pdSH.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-CrYmxRtz.js","assets/ChartPePane-B0yC0uHA.js","assets/Common-B_djZ0mx.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-BZl5jZbm.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-CiLs09Za.js","assets/DailyForeignFlow--deaqZ0d.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-CKGKtLWQ.js","assets/EdgeYahooProvider-DQLPJzgv.js","assets/EntrySimulator-CxhGHNJ-.js","assets/EntrySimulator-Cz8Aexgu.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-C8pmUL6S.js","assets/FinancialsPage-DHReA1f7.js","assets/FinancialsPage-DczYOLrE.css","assets/GrowthProvider-i2hrHqmQ.js","assets/IconButton-Ct_tnaWO.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-Dj4hqZHP.js","assets/InspectionReadout-CY_PNYFV.js","assets/JapanRatesView-DIdVTVNX.js","assets/LegacyImportCard-C5VJ6PhZ.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-Cjfo0vE1.js","assets/MarketDate-D-ymDB65.js","assets/MarketsPage-CVNxzoVc.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-DHoAYd9O.js","assets/MexcMarketChart-CHi6pztX.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-C7jX3uy7.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-BpkGTeMV.js","assets/PageFooterNote-BHsqCpEI.js","assets/PanelBoundary-BkWhmqKO.js","assets/PanelBoundary-Blh2_nyn.css","assets/PeRiverChart-DmrItgY7.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-C4y8oeFu.js","assets/RatesView-CMd7IXq_.js","assets/RelativeStrengthPanel-BoRD3sQn.js","assets/ReportGate-ic7CqkjY.js","assets/ScreenerPage-BvANoFOK.js","assets/ScreenerPage-CcifhGoo.css","assets/SecRadar-CXxAywVd.js","assets/StockChartList-B3gHHDn-.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChipsView-BT1WCnCp.js","assets/StockResearch-BJUFjw5f.js","assets/StorageAdminPanel-DcrK5VCy.js","assets/SymbolCatalog-BBdAwagC.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-DsiYF-0E.js","assets/TimeChart-DV8LQHhW.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CN0nTAtb.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-DyjjxiNY.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-DOmI0DSL.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-BtG43ktq.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-W3mpnah5.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-HYJD78Ad.js","assets/chart-BHF6haYo.js","assets/chartStore-GeqOOeO1.js","assets/chevron-down-FqAZvR1H.js","assets/dataSources-syU_ukoA.js","assets/dismissOutside-BUO3vUL4.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-Dos7eRcO.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-BIQzJz0a.css","assets/index-D-Ehq9au.js","assets/index-jh05VtuY.js","assets/indexCandleDay-CAOTAU9x.js","assets/indexMaParameters-5G__G0D7.js","assets/industryNames-C9L1Q4bg.js","assets/info-u5m74cBt.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-DOnWS0Hi.js","assets/legacyImport-Ej9l89rc.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-Bs8CQ_wA.js","assets/loadFailureReason-DWSRNNtY.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-CcDoGTzF.js","assets/quoteStatus-DJWemI2h.js","assets/rates-BxyAAEaS.js","assets/rates-CBT2RCFM.css","assets/rates-D4N3odX7.js","assets/react-DPIr46qh.js","assets/restore-C5Dul-YO.js","assets/settingsApi-DnKiBgDZ.js","assets/sliders-horizontal-CqLeYMs8.js","assets/stockPeEvidence-CJrpyeRz.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-sTRePakx.js","assets/themesMapModel-CyYk5naf.js","assets/themesView-CVlJjcLl.js","assets/trash-2-BWq4ma-F.js","assets/twChips-Ch5AkuIE.js","assets/useChartHistoryLoad-D2dfcoaZ.js","assets/useDialogFocus-BbmBsP1c.js","assets/useInsiderBuys-CMD9FZJm.js","assets/useLiveExtendedQuote-BNYxR7ug.js","assets/useLiveQuote-BLf-voL5.js","assets/useMonthlyRevenue-BXVTFTT0.js","assets/useOwnedCashLedgers-0yWIkubM.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-DTix_1kc.js","assets/users-CjkA9pLi.js","assets/webPush-DPZjsaSd.js","assets/workspace-BVuIR4fh.css","assets/workspace-oZIliuvn.js","assets/worldPerformance-COz45Hy7.js"];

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
