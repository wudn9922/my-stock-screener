const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-fb0105dd4a2e`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-CupI5SuZ.js","assets/ChartPage-BHRTqK73.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPePane-CnQPBrgU.js","assets/Common-CFZVqAgr.css","assets/Common-HbHIjcr6.js","assets/ConsoleDialog-2F1OTTy4.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-DZCqlhuZ.js","assets/DailyForeignFlow-BWtRlXJB.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DrawableCandleChart-DAvZ--ks.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-DegoCoRJ.js","assets/EntrySimulator-CJePEk79.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-CV3v3nUH.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-LlstH5do.js","assets/GrowthProvider-lhDV_MF9.js","assets/IconButton-Bs-ODEpn.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-DKP7klVO.js","assets/InspectionReadout-VTsbewJp.js","assets/JapanRatesView-CAEHRyEw.js","assets/LegacyImportCard-DbPwDCC8.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DzmMDUdY.js","assets/MarketDate-BbZ7vKH7.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-BCX4syT7.js","assets/MexcCandleProvider-BsarcYDy.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-Dz999QAa.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-D0NN6dvn.js","assets/OfficialAlerts-Dug20ouJ.js","assets/PageFooterNote-Cef3jwqG.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-CN0MOqBz.js","assets/PeRiverChart-CmfAbzTd.js","assets/RatesView-B-zbcGNo.js","assets/RelativeStrengthPanel-DyPPf3-Y.js","assets/ReportGate-weiedLjf.js","assets/ScreenerPage-Q58oglzY.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-DB9vRaPq.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CxNG_kXE.js","assets/StockResearch-3t6YSRIR.js","assets/StorageAdminPanel-BJzuOfDW.js","assets/SymbolCatalog-D8HlVuOd.js","assets/ThemesPage-Bgp-V9-6.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-CLf8Fpsa.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-BJ4Trt8r.js","assets/WarrantsPage-Cdg4zBwH.css","assets/WorldAssetsView-CNQxnN-I.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-7gurtnEf.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CU4KyR47.js","assets/breakouts-C4Tk1IMo.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-FnYmn8og.js","assets/chart-BG5hz0CS.js","assets/chartStore-CqDRYqxs.js","assets/chevron-down-DUMEVSSY.js","assets/dataSources-CsLsu3dF.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BQIpRES7.js","assets/index-BReFCEqD.css","assets/index-jh05VtuY.js","assets/indexCandleDay-DCXnyPNc.js","assets/indexMaParameters-Bd2YwcIe.js","assets/industryNames-C9L1Q4bg.js","assets/info-Cj_sd0-l.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BzuTySGy.js","assets/legacyImport-viw425Xk.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-C_nCV61e.js","assets/loadFailureReason--OGQQfrJ.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-hL465Ev0.js","assets/quoteStatus-BMSH_Urd.js","assets/rates-Bgo1JZRV.js","assets/rates-BupqgjAL.js","assets/rates-CBT2RCFM.css","assets/react-DPIr46qh.js","assets/settingsApi-CoPnFU40.js","assets/sliders-horizontal-BFC6IwDc.js","assets/stockPeEvidence-Bb2xiOQi.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-frvYK336.js","assets/themesMapModel-glI_NqNW.js","assets/themesView-CVlJjcLl.js","assets/trash-2-Bd3_1Ayr.js","assets/twChips-B3f1oPpS.js","assets/useChartHistoryLoad-B9rB1n3H.js","assets/useDialogFocus-BzNLidiZ.js","assets/useLiveExtendedQuote-DCvzsdPg.js","assets/useLiveQuote-D5BV4Obb.js","assets/useMonthlyRevenue-3KSXfcev.js","assets/useOwnedCashLedgers-DzWFR8SJ.js","assets/useStockParameters-DH6bQemK.js","assets/webPush-DjoN5pys.js","assets/workspace-CUJkrYqr.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-BCjMHQc4.js"];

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
