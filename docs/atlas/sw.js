const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-4f8adcc2ea7e`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-CDjmMAy-.js","assets/ChartPage-CyQbqQBU.js","assets/ChartPage-DqY5umL3.css","assets/ChartPePane-DAKvm3Rs.js","assets/Common-Br6y8073.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-1E_keWzW.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-CSCwO9zP.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-gLJeEzz8.js","assets/DrawableCandleChart-BM_hjaYG.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/EdgeYahooProvider-B_Qen5Rc.js","assets/EntrySimulator-CIkK8u6_.js","assets/EntrySimulator-Cz8Aexgu.css","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-T9Mc-3s1.js","assets/FinancialsPage-DczYOLrE.css","assets/FinancialsPage-UXcvTj_h.js","assets/GrowthProvider-DLfSw9hH.js","assets/IconButton-CiI6yGcf.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-D2RdpPxc.js","assets/InspectionReadout-C4xX1HHh.js","assets/JapanRatesView-B948g3ar.js","assets/LegacyImportCard-D-BFh6bc.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-D1Vqtbap.js","assets/MarketDate-BSe4hCO7.js","assets/MarketsPage-iJR6e02x.css","assets/MarketsPage-wj-D0PKz.js","assets/MexcCandleProvider-CcIQNVFK.js","assets/MexcMarketChart-BF1ceFxu.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-DTN8oPMd.js","assets/OfficialAlerts-CNE4hzJH.js","assets/PageFooterNote-BpEpm78C.js","assets/PanelBoundary-Blh2_nyn.css","assets/PanelBoundary-Y87MpdLb.js","assets/PeRiverChart-CeceMSO1.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-xr-ioH91.js","assets/RatesView-BlmmRs9t.js","assets/RelativeStrengthPanel-CiHKupS9.js","assets/ReportGate-CeNQ5dEg.js","assets/ScreenerPage-CJ-X43Ei.js","assets/ScreenerPage-CcifhGoo.css","assets/SecRadar-Dw5mCtLz.js","assets/StockChartList-B9KZ8PvT.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChipsView-DubTk5mc.js","assets/StockResearch-DQiO9LPc.js","assets/StorageAdminPanel-Bj1sBus2.js","assets/SymbolCatalog-y1ZvfQLb.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-RkF3H2hJ.js","assets/TimeChart-Dcaif7mQ.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-DaaWnHlB.css","assets/WarrantsPage-coolwCpK.js","assets/WorldAssetsView-DrvUqy2r.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-CSkByU2T.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CBaw0bMD.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-DyCGHFQc.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DZlrSBQL.js","assets/chart-BHF6haYo.js","assets/chartStore-BjoVox9a.js","assets/chevron-down-DZd4zp-H.js","assets/dataSources-Dk4RlcmY.js","assets/dismissOutside-BdotDkb2.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-CdoRs2Gb.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-BIQzJz0a.css","assets/index-DRQGJKEa.js","assets/index-jh05VtuY.js","assets/indexCandleDay-zH-pNtuz.js","assets/indexMaParameters-DxyVp4kV.js","assets/industryNames-C9L1Q4bg.js","assets/info-RDI5Oo2Z.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-Bx3AkuUR.js","assets/legacyImport-DVSWCdRr.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-CHHPhoeo.js","assets/loadFailureReason-B3p7pVXS.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-hcuX6y0o.js","assets/quoteStatus-_8s84ZXD.js","assets/rates-BVjxM1AE.js","assets/rates-CBT2RCFM.css","assets/rates-ChIUY5pz.js","assets/react-DPIr46qh.js","assets/restore-8BXj97W8.js","assets/settingsApi-CkzLorAW.js","assets/sliders-horizontal-B7_eeaMv.js","assets/stockPeEvidence-WtuR2omW.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-CB_jA9YG.js","assets/themesMapModel-DaemCfuP.js","assets/themesView-CVlJjcLl.js","assets/trash-2-Bpy2OtKL.js","assets/twChips-BPu1fnhn.js","assets/useChartHistoryLoad-B1cKShH8.js","assets/useDialogFocus-C5FNSIrM.js","assets/useInsiderBuys-C6Zba8zw.js","assets/useLiveExtendedQuote-Cn599Awn.js","assets/useLiveQuote-c5f3quvY.js","assets/useMonthlyRevenue-CywybjvF.js","assets/useOwnedCashLedgers-D1l6VfUL.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-BHab5avv.js","assets/users-D21-huHN.js","assets/webPush-CwL9xRDU.js","assets/workspace-BG1YZpG_.js","assets/workspace-BVuIR4fh.css","assets/worldPerformance-BtO8cd_A.js"];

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
