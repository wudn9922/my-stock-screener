const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-120da21ff4d3`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-BlBhIBQJ.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-W39WF4WE.js","assets/ChartPePane-CO1I4MXX.js","assets/Common-CFZVqAgr.css","assets/Common-stHtH2VB.js","assets/ConsoleDialog-Bi1Hki4a.js","assets/ConsolePage-BX30KBfn.js","assets/ConsolePage-C752W-0R.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-By_7zOX3.js","assets/DrawableCandleChart-CE6d0CjE.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-8KrPeBcN.js","assets/EntrySimulator-BiqvFw04.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-DNOvS5MK.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-CGPrAfw_.js","assets/GrowthProvider-CODB_ZPo.js","assets/IconButton-Di6cbm9c.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-DkXB8vYz.js","assets/InspectionReadout-CZH7jaB3.js","assets/JapanRatesView-CWbwn9mx.js","assets/LegacyImportCard-COabGQFT.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-BzlpOWbT.js","assets/MarketDate-B8d_S_kw.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-D8pn586E.js","assets/MexcCandleProvider-CejDgkQ1.js","assets/MexcMarketChart-Bbewt9ZC.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-3qeNtH2f.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-B_wmEKVV.js","assets/PageFooterNote-Ctxfneey.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-D2-WWG_R.js","assets/PeRiverChart-Bw8JZEaF.js","assets/RatesView-Bkxoqfxk.js","assets/RelativeStrengthPanel-CziLIZiB.js","assets/ReportGate-CakPM-Eb.js","assets/ScreenerPage-mDA8yqNR.css","assets/ScreenerPage-uSgO7tMd.js","assets/SecRadar-CHiDcUUB.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-W84peuKY.js","assets/StockResearch-BoWg0y0W.js","assets/StorageAdminPanel-BYi_4XkD.js","assets/SymbolCatalog-B1UaTnO3.js","assets/ThemesPage-bYNO7WiF.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-DcmYd2B6.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-NYVbOWsG.js","assets/WorldAssetsView-BVjH6ttj.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-YIuMoWaq.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-BiJRRLDQ.js","assets/breakouts-BXPo3X2-.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BkV6au4m.js","assets/chart-BG5hz0CS.js","assets/chartStore-DdD88dD3.js","assets/chevron-down-DYz2IVBM.js","assets/dataSources-CyNTZKJr.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BReFCEqD.css","assets/index-Cbkc55Q6.js","assets/index-jh05VtuY.js","assets/indexCandleDay-DIW-yR7D.js","assets/indexMaParameters-BlkpKQZO.js","assets/industryNames-C9L1Q4bg.js","assets/info-RDkiuMcq.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-ZciMjoV2.js","assets/legacyImport-DjnvRFSd.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-Btq_IDxR.js","assets/loadFailureReason-C-Kxb12Y.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-DEcD-CSW.js","assets/quoteStatus-CMVwDQRo.js","assets/rates-CBT2RCFM.css","assets/rates-Zl-BtekZ.js","assets/rates-hx7KV0np.js","assets/react-DPIr46qh.js","assets/settingsApi-8SAksn2Y.js","assets/sliders-horizontal-DMkQi21v.js","assets/stockPeEvidence-Cee-IDL9.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-DBRJOjE-.js","assets/themesMapModel-QduZ_O4C.js","assets/themesView-CVlJjcLl.js","assets/trash-2-Dk7qCcBN.js","assets/twChips-D6uxaMRC.js","assets/useChartHistoryLoad-BRMlapPt.js","assets/useDialogFocus-CXC375t0.js","assets/useLiveExtendedQuote-BMRslntY.js","assets/useLiveQuote-BDieh6F8.js","assets/useMonthlyRevenue-EpF6vPXU.js","assets/useOwnedCashLedgers-2tFPDjT3.js","assets/useStockParameters-DjNYfNK5.js","assets/webPush-C_aDAoGD.js","assets/workspace-C-iX_y3R.js","assets/workspace-KtHSxjqy.css","assets/worldPerformance-CcFiok1c.js"];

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
