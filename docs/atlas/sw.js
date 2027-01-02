const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-88bd19d84213`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-CuMkna0N.js","assets/ChartPage-CimFZAGe.js","assets/ChartPage-DqY5umL3.css","assets/ChartPePane-Bq_VH9RV.js","assets/Common-BxwjVKMa.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-CPg1EThF.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-DjYiooKx.js","assets/DailyForeignFlow-B2YnQpIG.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DrawableCandleChart-BJoWDMnv.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/EdgeYahooProvider-BoclmcaQ.js","assets/EntrySimulator-CNf4NQrq.js","assets/EntrySimulator-Cz8Aexgu.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BxpGwPUB.js","assets/FinancialsPage-DczYOLrE.css","assets/FinancialsPage-DpHYgJZU.js","assets/GrowthProvider-R16PQ9Rn.js","assets/IconButton-C1NVgPRs.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-Dhxg_7Wp.js","assets/InspectionReadout-C7Rz_MQr.js","assets/JapanRatesView-ejdo3pXa.js","assets/LegacyImportCard-CyHMI9t3.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-tvQJXBQ6.js","assets/MarketDate-Zr0JElCV.js","assets/MarketsPage-DV9_RHM7.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-yi6WvzD3.js","assets/MexcMarketChart-BcRZXvs4.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-7YG3iTcF.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-dVDzcGqD.js","assets/PageFooterNote-D79gsmod.js","assets/PanelBoundary-AloAtOjY.js","assets/PanelBoundary-Blh2_nyn.css","assets/PeRiverChart-Dqe_gVd_.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-wt24viRv.js","assets/RatesView-CFBUATfC.js","assets/RelativeStrengthPanel-DybCH1v1.js","assets/ReportGate-eKMKtwkq.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-D_N2VCBK.js","assets/SecRadar-FYd0z8bE.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-D61OxN4L.js","assets/StockChipsView-DEh1-1E1.js","assets/StockResearch-CNidN9Ta.js","assets/StorageAdminPanel-UIgoS4eb.js","assets/SymbolCatalog-BCpr1fkE.js","assets/ThemesPage--T6rWOmm.js","assets/ThemesPage-B_ArE-W1.css","assets/TimeChart-gyLRtv70.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-BCCStgNn.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-Cf_AaOeN.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-Cs5mmE3A.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-BsWX-vbu.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-DsAUqy-k.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DoZgilXu.js","assets/chart-BHF6haYo.js","assets/chartStore-Bpl5LMiN.js","assets/chevron-down-FRlI445s.js","assets/dataSources-DCHLBddx.js","assets/dismissOutside-XVhD00DO.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-C_0JtNf5.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-BIQzJz0a.css","assets/index-CqSY1McJ.js","assets/index-jh05VtuY.js","assets/indexCandleDay-CarNirCX.js","assets/indexMaParameters-4p8tRtQR.js","assets/industryNames-C9L1Q4bg.js","assets/info-WXMkjQVe.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-OGUSZXhC.js","assets/legacyImport-DJtISPdk.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-DJvCDhBO.js","assets/loadFailureReason-DcP1CeQO.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-lW3ey5Yz.js","assets/quoteStatus-zdMW5m81.js","assets/rates-B1L2VONt.js","assets/rates-CBT2RCFM.css","assets/rates-D9U_MLhK.js","assets/react-DPIr46qh.js","assets/restore-DJPG9MCN.js","assets/settingsApi-BmP0MsFE.js","assets/sliders-horizontal-DSIZ46ol.js","assets/stockPeEvidence-BDwZP8ff.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-Dyw6P92q.js","assets/themesMapModel-DL42nRjG.js","assets/themesView-CVlJjcLl.js","assets/trash-2-Ot1Irptq.js","assets/twChips-Dbt0FVCh.js","assets/useChartHistoryLoad-ByCF-z8t.js","assets/useDialogFocus-FCH0_WPu.js","assets/useInsiderBuys-DL7QKeLh.js","assets/useLiveExtendedQuote-BLhJarP0.js","assets/useLiveQuote-BrrJG4gE.js","assets/useMonthlyRevenue-CyHFVsgR.js","assets/useOwnedCashLedgers-BiudDAOA.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-BLuj35J-.js","assets/users-DBOMwejg.js","assets/webPush-B0eNygu3.js","assets/workspace-BVuIR4fh.css","assets/workspace-CK9Jn76H.js","assets/worldPerformance-CDBD4Hix.js"];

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
