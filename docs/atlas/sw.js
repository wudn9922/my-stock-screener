const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-5aaaacc4dfeb`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-COIJgfit.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-Cf3kMvrf.js","assets/ChartPePane-g0l9A_PC.js","assets/Common-BCE6gcfW.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-ClcG_5Uj.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-DR_jeId9.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-Ce5yC7R6.js","assets/DrawableCandleChart-BADEk8uM.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/EdgeYahooProvider-B3aVLKSQ.js","assets/EntrySimulator-Cz8Aexgu.css","assets/EntrySimulator-fj89pHop.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BamJKTKN.js","assets/FinancialsPage-CAsrAEJn.css","assets/FinancialsPage-D3SK63gQ.js","assets/GrowthProvider-B4d_FnVQ.js","assets/IconButton-B4Cp51rl.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-D_f9srKz.js","assets/InspectionReadout-DhgkmWld.js","assets/JapanRatesView-BicKDTua.js","assets/LegacyImportCard-B8a4VxwE.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-C5gp2Opp.js","assets/MarketDate-dfE3jh1k.js","assets/MarketsPage-CKSwnFP3.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-CotvNwF-.js","assets/MexcMarketChart-B80sS5A_.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-kY1ZAWjZ.js","assets/OfficialAlerts-CysNb5fS.js","assets/PageFooterNote-D_8kNCg9.js","assets/PanelBoundary-Blh2_nyn.css","assets/PanelBoundary-c4SbpwAU.js","assets/PeRiverChart-ZbZIbcaM.js","assets/RankingsPage-B0SSyXna.js","assets/RankingsPage-BMAoXSUn.css","assets/RatesView-BLPgb5zY.js","assets/RelativeStrengthPanel-BDLmX4eY.js","assets/ReportGate-C43Q8pXS.js","assets/ScreenerPage-BVFgIaGN.js","assets/ScreenerPage-CcifhGoo.css","assets/SecRadar-D_qT8JJR.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-CmfNggNz.js","assets/StockChipsView-B-g9SYYg.js","assets/StockResearch-LPRLsrxR.js","assets/StorageAdminPanel-DdbFrm9w.js","assets/SymbolCatalog-WnHVjwcb.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-BqDBoxTq.js","assets/TimeChart-CBoCOBlB.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-DaaWnHlB.css","assets/WarrantsPage-rciVCp06.js","assets/WorldAssetsView-ChnWZ0ov.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-Bwre7f8n.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CsRBCksJ.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-Crb4DbXT.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-Id4hlGu7.js","assets/chart-BHF6haYo.js","assets/chartStore-DwHKd6Vm.js","assets/chevron-down-B9yUMn0d.js","assets/dataSources-Beo2bDVT.js","assets/dismissOutside-5ef3tH1A.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-L1fs3nNn.css","assets/figures-eMp4cM_i.js","assets/financialMetrics-ByQatq0c.js","assets/index-BIQzJz0a.css","assets/index-Cs98cBoN.js","assets/index-jh05VtuY.js","assets/indexCandleDay-CslTrNBd.js","assets/indexMaParameters-ECDAlXqU.js","assets/industryNames-C9L1Q4bg.js","assets/info-Dny6j9Du.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-zbPmNPVS.js","assets/legacyImport-EKq2r7Nv.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-uJ1eht9a.js","assets/loadFailureReason-3_6GCSUq.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-CGaVKW_g.js","assets/quoteStatus-DL5o8Jpu.js","assets/rates-CBT2RCFM.css","assets/rates-D4RGA1_z.js","assets/rates-DgZ2nX8v.js","assets/react-DPIr46qh.js","assets/restore-u0X1Z1GY.js","assets/settingsApi-rb0IZEZS.js","assets/sliders-horizontal-Ba76oiQL.js","assets/stockPeEvidence-CfhgFDo5.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-D2RMmE2D.js","assets/themesMapModel-vl_-T5RT.js","assets/themesView-CVlJjcLl.js","assets/trash-2-DN-QipEI.js","assets/twChips-B1qLSIEo.js","assets/useChartHistoryLoad-D250Pput.js","assets/useDialogFocus-CfyES8b-.js","assets/useInsiderBuys-wa3eDM8W.js","assets/useLiveExtendedQuote-DYzuEzYW.js","assets/useLiveQuote-BLnt5hs8.js","assets/useMonthlyRevenue-BCiaySfG.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useOwnedCashLedgers-DzcBRQcl.js","assets/useStockParameters-BI9_0271.js","assets/users-B6-Dz16j.js","assets/webPush-BdN1OVNV.js","assets/workspace-BLy9Bi0s.js","assets/workspace-BVuIR4fh.css","assets/worldPerformance-y0fW1RdF.js"];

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
