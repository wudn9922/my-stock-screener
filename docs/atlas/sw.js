const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-a5ac627e978b`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-tTlGxMwD.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-DvnRA4DP.js","assets/ChartPePane-BAZzLwHh.js","assets/Common-8Np1LFcq.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-aYSE570l.js","assets/ConsolePage-372guVyK.js","assets/ConsolePage-BtDAfUgp.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-BmgaVvEQ.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-CvxmcQvd.js","assets/EdgeYahooProvider-C2S6ZH2i.js","assets/EntrySimulator-BG_yDT9M.js","assets/EntrySimulator-Cz8Aexgu.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-DpVHWT8u.js","assets/FinancialsPage-BhIRMYEQ.js","assets/FinancialsPage-DczYOLrE.css","assets/GrowthProvider-CmPE6OC6.js","assets/IconButton-vGxuDp8U.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-cpaFkpu8.js","assets/InspectionReadout-COqrXRQ_.js","assets/JapanRatesView-DoEh9XLB.js","assets/LegacyImportCard-B7OIHUjU.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DnQJA0EO.js","assets/MarketDate-CUkcIEjB.js","assets/MarketsPage-DWLPMAmd.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-TwyCNtlo.js","assets/MexcMarketChart-1iYNl-4f.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-BzuyC1wK.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-QKiehaas.js","assets/PageFooterNote-DtYZvIKI.js","assets/PanelBoundary-Blh2_nyn.css","assets/PanelBoundary-SG89tFl8.js","assets/PeRiverChart-CKTOjeam.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-CUgU-WZx.js","assets/RatesView-Dc7k4iRx.js","assets/RelativeStrengthPanel-CG4fA0L5.js","assets/ReportGate-_Zgn8e8H.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-DCE4o1Yp.js","assets/SecRadar-CT7JFQH-.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CBw572za.js","assets/StockChipsView-CT8xV-yd.js","assets/StockResearch-D6d-093u.js","assets/StorageAdminPanel-Cm7euUV6.js","assets/SymbolCatalog-CuX2j1Pr.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-DRFYMtUk.js","assets/TimeChart-_-hcneuR.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-C-u2N_OH.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-DmT8O2lB.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-BPl23-43.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-D1cmWjtI.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-CvCzzyFI.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-OmzY_aZC.js","assets/chart-BHF6haYo.js","assets/chartStore-CVwVxOBv.js","assets/chevron-down-DcdNKEit.js","assets/dataSources-D9VmNKvB.js","assets/dismissOutside-DC2LcYQL.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-DQRbsrda.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-4WHMko5Z.js","assets/index-BIQzJz0a.css","assets/index-jh05VtuY.js","assets/indexCandleDay-O7IbTcBD.js","assets/indexMaParameters-oBkfBzOd.js","assets/industryNames-C9L1Q4bg.js","assets/info-ofSvgTaA.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-C0sbZXgJ.js","assets/legacyImport-Bejc14Zd.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-C4UnkUP8.js","assets/loadFailureReason-tSc4nfti.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-C-yTFIfU.js","assets/quoteStatus-CtSbMlA4.js","assets/rates-B9FIjDaB.js","assets/rates-Bbb2Tyfm.js","assets/rates-CBT2RCFM.css","assets/react-DPIr46qh.js","assets/restore-DqqhxMuI.js","assets/settingsApi-CnM-ez9s.js","assets/sliders-horizontal-DP3MZkF9.js","assets/stockPeEvidence-CJpIl6_-.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-DGSLVA8k.js","assets/themesMapModel-BWCPJefX.js","assets/themesView-CVlJjcLl.js","assets/trash-2-INZ6k4xM.js","assets/twChips-B1XsPggx.js","assets/useChartHistoryLoad-B1Fb2vHl.js","assets/useDialogFocus-C2hGLqnJ.js","assets/useInsiderBuys-B0KxOt9T.js","assets/useLiveExtendedQuote-DxpwIjLM.js","assets/useLiveQuote-CqhLCsYU.js","assets/useMonthlyRevenue-C-RqwiJS.js","assets/useOwnedCashLedgers-B4QZaEqa.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-Bn-yGW0N.js","assets/users-Chgo9YrC.js","assets/webPush-Dmgt8AHC.js","assets/workspace-BVuIR4fh.css","assets/workspace-uBH3Li4j.js","assets/worldPerformance-4SbV662x.js"];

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
