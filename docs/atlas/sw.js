const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-4ff22ab55b80`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-BYdA_jNB.js","assets/ChartPage-BtUTPrSt.js","assets/ChartPage-DqY5umL3.css","assets/ChartPePane-DExWJyr-.js","assets/Common-DLKVamtN.css","assets/Common-lnnmUAza.js","assets/ConsoleDialog-UxXc0vrP.js","assets/ConsolePage-Bp_1uGHq.js","assets/ConsolePage-BtDAfUgp.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-Da1boeG2.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-D6XzPlds.js","assets/EdgeYahooProvider-BZ5udXZq.js","assets/EntrySimulator-Cz8Aexgu.css","assets/EntrySimulator-kqvuV7WM.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-iJWOwH_5.js","assets/FinancialsPage-BFhnWDSi.js","assets/FinancialsPage-DczYOLrE.css","assets/GrowthProvider-C2l2ilPg.js","assets/IconButton-CNTYObwd.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-DYdWrgyf.js","assets/InspectionReadout-T_iFnZHJ.js","assets/JapanRatesView-B096vcyx.js","assets/LegacyImportCard-lSRMEmXj.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-CUrIKMCQ.js","assets/MarketDate-D3GD9X0c.js","assets/MarketsPage-BK9Lz3Uu.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-2AcyJWac.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-DuYU0KVD.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-DvNfZedg.js","assets/OfficialAlerts-BePnuOkv.js","assets/PageFooterNote-CTCxCBWd.js","assets/PanelBoundary-1MxIe_kd.js","assets/PanelBoundary-Blh2_nyn.css","assets/PeRiverChart-C7lB-PWX.js","assets/RankingsPage-B6EQ_7qQ.js","assets/RankingsPage-BMAoXSUn.css","assets/RatesView-CJ5vuMKK.js","assets/RelativeStrengthPanel-CltgoKC2.js","assets/ReportGate-DkP1kCDa.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-Dj88b_X6.js","assets/SecRadar-DOgo7gfX.js","assets/StockChartList-BFihMQgG.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChipsView-CvJYWVXP.js","assets/StockResearch-B291xtHX.js","assets/StorageAdminPanel-Byo-uyC4.js","assets/SymbolCatalog-Dx6zUXjL.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-D9RW3pcx.js","assets/TimeChart-ovghMpp-.css","assets/TimeChart-wq0MNCuQ.js","assets/WarrantsPage-CvFURx-8.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-4El3DwnP.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-C_hk66Ww.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-B3anFbQ_.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-DygnMI3P.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-_d52FwSd.js","assets/chart-BHF6haYo.js","assets/chartStore-D_xR9NRi.js","assets/chevron-down-KEZDoqSH.js","assets/dataSources-DLj9pBuQ.js","assets/dismissOutside-BiEwwZzw.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-BgfK1w6a.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-BIQzJz0a.css","assets/index-DOvhARGQ.js","assets/index-jh05VtuY.js","assets/indexCandleDay-C34Hhe24.js","assets/indexMaParameters-Dsh3lBDY.js","assets/industryNames-C9L1Q4bg.js","assets/info-CP1dbHJN.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-XSjPs8J8.js","assets/legacyImport-Mx8QCe5L.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-DSlYcMUw.js","assets/loadFailureReason-Dx7c8b3Q.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-m0qUFS6E.js","assets/quoteStatus-Dr0nfxec.js","assets/rates-CBT2RCFM.css","assets/rates-DXYe6gTI.js","assets/rates-qpLRKpEG.js","assets/react-DPIr46qh.js","assets/restore-BA87rcpD.js","assets/settingsApi-B9J8KFi3.js","assets/sliders-horizontal-CySkG_O4.js","assets/stockPeEvidence-CQcyh7DJ.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-zhdaFUPZ.js","assets/themesMapModel-D0OCCZOg.js","assets/themesView-CVlJjcLl.js","assets/trash-2-B8DBLWpc.js","assets/twChips-CwPnHk2_.js","assets/useChartHistoryLoad-eSI2RuFy.js","assets/useDialogFocus-Da0aophM.js","assets/useInsiderBuys-CG945rSR.js","assets/useLiveExtendedQuote-BzJXCOzV.js","assets/useLiveQuote-xFoIw4yH.js","assets/useMonthlyRevenue-7aXIlvkV.js","assets/useOwnedCashLedgers-B6VAXR3L.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-DYcJclzq.js","assets/users-C5PWGVZl.js","assets/webPush-DJtpteK6.js","assets/workspace-BVuIR4fh.css","assets/workspace-DmHlv61_.js","assets/worldPerformance-BDekmHXd.js"];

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
