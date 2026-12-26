const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-86b696ff9a6b`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-IZWvNe2v.js","assets/ChartPage-DFIxl406.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPePane-QzCHLWDk.js","assets/Common-Bgvj2-Ol.js","assets/Common-CFZVqAgr.css","assets/ConsoleDialog-C5LjPKG_.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-DX486D-y.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-DXs1Svs7.js","assets/DrawableCandleChart-BTJaIGhk.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-D8TAs1w8.js","assets/EntrySimulator-BruIsER4.js","assets/EntrySimulator-DQqbinjd.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BvUhrlrK.js","assets/FinancialsPage-9m8Syg_B.css","assets/FinancialsPage-DjZ5nIdb.js","assets/GrowthProvider-CKTOPOEU.js","assets/IconButton-CZ0UHJwa.js","assets/Inbox-BvTq8hEo.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-2j4oasEY.js","assets/JapanRatesView-q3a_lQUF.js","assets/LegacyImportCard-EDegj-Qv.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DTwBSK1x.js","assets/MarketDate-DCYowwDV.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-BXARSSx5.js","assets/MexcCandleProvider-CXcJLesr.js","assets/MexcMarketChart-BSdru_OV.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-C3Yd0N2Z.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-DS2-IxFM.js","assets/PageFooterNote-BNBpiRKl.js","assets/PanelBoundary-9cgsuexk.js","assets/PanelBoundary-BM5WrAgD.css","assets/PeRiverChart-CbRIyDWe.js","assets/RatesView-g6cAogUM.js","assets/RelativeStrengthPanel-CM1VVxAR.js","assets/ReportGate-C8GBuJhy.js","assets/ScreenerPage-Dk0sNJDt.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-DH5KCdIx.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-_ExKOB-8.js","assets/StockResearch-gKOCxRns.js","assets/StorageAdminPanel-Cc9fL0fR.js","assets/SymbolCatalog-CcJtbWtR.js","assets/ThemesPage-DkZb_sEo.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-BkWLEKcK.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-DTu1jXht.js","assets/WorldAssetsView-Bg3XiTK2.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-CGC8wGfA.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CFmWwV-e.js","assets/breakouts-DWtY_aIV.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-To9lNDUg.js","assets/chart-BG5hz0CS.js","assets/chartStore-TxPBFAdW.js","assets/chevron-down-1wUqjtc0.js","assets/dataSources-Bypq9F62.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-2dYKltlr.js","assets/index-BReFCEqD.css","assets/index-jh05VtuY.js","assets/indexCandleDay-DtAP3Sil.js","assets/indexMaParameters-ClhMYCeX.js","assets/industryNames-C9L1Q4bg.js","assets/info-8b81Z1u4.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-2hAf-Y6p.js","assets/legacyImport-DRXEbWHw.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-H75OhtXF.js","assets/loadFailureReason-CWlTBDyW.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-CGyNLQxd.js","assets/quoteStatus-3AZEpCAq.js","assets/rates-CBT2RCFM.css","assets/rates-DuvfbfCc.js","assets/rates-i6glNuVb.js","assets/react-DPIr46qh.js","assets/settingsApi-wZM0C6ng.js","assets/sliders-horizontal-X3RuSU8W.js","assets/stockPeEvidence-DULw6iSV.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-BtcIZ745.js","assets/themesMapModel-DzOh2DNK.js","assets/themesView-CVlJjcLl.js","assets/trash-2-u2wCNqUm.js","assets/twChips-DfyWQd2U.js","assets/useChartHistoryLoad-BJ1LFSeP.js","assets/useDialogFocus-IUy83XgF.js","assets/useLiveExtendedQuote-D2PM47sO.js","assets/useLiveQuote-Cv5JkXoK.js","assets/useMonthlyRevenue-Ot4S9O5o.js","assets/useOwnedCashLedgers-CtWmbD3m.js","assets/useStockParameters-flKCuL4f.js","assets/webPush-DGqisEoC.js","assets/workspace-KtHSxjqy.css","assets/workspace-sRs_9V0z.js","assets/worldPerformance-5ibzumXj.js"];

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
