const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-f408c675f413`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-_5YwozB-.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-CG0aek5q.js","assets/ChartPePane-oJtSZNad.js","assets/Common-BWLAmNBO.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-DD6IeWUZ.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-DWX-imxN.js","assets/DailyForeignFlow-BBBc4Sl9.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DrawableCandleChart-B2Qfmw73.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/EdgeYahooProvider-Cn7FjVAZ.js","assets/EntrySimulator-C8nsUzRw.js","assets/EntrySimulator-Cz8Aexgu.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BDfY07lo.js","assets/FinancialsPage-D8AUmMZ4.js","assets/FinancialsPage-DczYOLrE.css","assets/GrowthProvider-Ao7TpX-y.js","assets/IconButton-CWTq2ERm.js","assets/Inbox-BtPg2-Gu.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-DP60fVQ2.js","assets/JapanRatesView-ClVhHSjr.js","assets/LegacyImportCard-DwWC6Hvs.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-MU30_AF0.js","assets/MarketDate-C4grGuCh.js","assets/MarketsPage-DJ0h5q9Q.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-D3XQpVPC.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-Dx74Mlgd.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-DLevlKXv.js","assets/OfficialAlerts-nKa9g9B3.js","assets/PageFooterNote-ko21Wg3m.js","assets/PanelBoundary-Blh2_nyn.css","assets/PanelBoundary-oEcgbbH5.js","assets/PeRiverChart-BmfAGgF2.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-tL2jI62D.js","assets/RatesView-anQnGaQm.js","assets/RelativeStrengthPanel-LlGgpQUd.js","assets/ReportGate-BciBjYgl.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-EUDq87qe.js","assets/SecRadar-B2Np4v5I.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-ZMmgPZ5C.js","assets/StockChipsView-Dq_bLYPY.js","assets/StockResearch-D-ZxK2f7.js","assets/StorageAdminPanel-CiKlv1Pw.js","assets/SymbolCatalog-fWzO9lVW.js","assets/ThemesPage-BSKZUd20.js","assets/ThemesPage-B_ArE-W1.css","assets/TimeChart-BMonl5fe.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Bq__QWvJ.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-DeXVPoM-.js","assets/WorldPage-5cFwPu0V.js","assets/WorldPage-5o9kCr7Z.css","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-DZs_FnbR.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-CsqJE7Su.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-CPTswRZt.js","assets/chart-BHF6haYo.js","assets/chartStore-Czq6lRuW.js","assets/chevron-down-BQjOwMKc.js","assets/dataSources-2sFXadOD.js","assets/dismissOutside-B9DJF-XZ.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-Bykn_aMY.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-BIQzJz0a.css","assets/index-Bab_cxLa.js","assets/index-jh05VtuY.js","assets/indexCandleDay-WE2514xR.js","assets/indexMaParameters-CWYtZ9KQ.js","assets/industryNames-C9L1Q4bg.js","assets/info-6PzOdEeO.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BxyOLX9i.js","assets/legacyImport-CusBIMGn.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-C_QJF1KX.js","assets/loadFailureReason-CD5wSfLM.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-2Rt_GGNJ.js","assets/quoteStatus-DJbm7f35.js","assets/rates-BNpnIIBx.js","assets/rates-CBT2RCFM.css","assets/rates-_b9m2YNQ.js","assets/react-DPIr46qh.js","assets/restore-B5uQUtpu.js","assets/settingsApi-Sz9Rq7qp.js","assets/sliders-horizontal-CiyLFqP3.js","assets/stockPeEvidence-VSjdoJxQ.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-C9YMwksD.js","assets/themesMapModel-C5yD0wra.js","assets/themesView-CVlJjcLl.js","assets/trash-2-Bo-45kbd.js","assets/twChips-CTJKpnWF.js","assets/useChartHistoryLoad-Brw4wfNz.js","assets/useDialogFocus-C8JUyOrS.js","assets/useInsiderBuys-DabpsMxP.js","assets/useLiveExtendedQuote-eWkvTtaZ.js","assets/useLiveQuote-BELUm5_W.js","assets/useMonthlyRevenue-CU5JQTyr.js","assets/useOwnedCashLedgers-BLxWHZWS.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-5mWOODzz.js","assets/users-Bi20Z_-t.js","assets/webPush-BH-t7O7Y.js","assets/workspace-BVuIR4fh.css","assets/workspace-BuiOXzBc.js","assets/worldPerformance-Dm9gd_CY.js"];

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
