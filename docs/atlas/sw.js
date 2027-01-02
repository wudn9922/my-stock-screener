const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-9cd36ffb9799`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-Bom58AIv.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-D5vTPWqk.js","assets/ChartPePane-BpO0XDV8.js","assets/Common-CsmsZL7k.js","assets/Common-DLKVamtN.css","assets/ConsoleDialog-BPK3sjXC.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-DYSqysap.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-C_PNEE6o.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-BqIKTPoG.js","assets/EdgeYahooProvider-DHhlib9H.js","assets/EntrySimulator-Cz8Aexgu.css","assets/EntrySimulator-KR5y6SoP.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BcIHCMeQ.js","assets/FinancialsPage-CAsrAEJn.css","assets/FinancialsPage-OFrP7WyB.js","assets/GrowthProvider-DLUDku1c.js","assets/IconButton-fEj1Zs7h.js","assets/Inbox-BNNYbSb2.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-D0h43KtQ.js","assets/JapanRatesView-C5QRArL_.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LegacyImportCard-xae676TV.js","assets/LiveQuotes-C7CpLdYE.js","assets/MarketDate-qI1C_4wa.js","assets/MarketsPage-DNWPmWt4.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-CYkYCry-.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-DSOWNf8N.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-DDgOPrRJ.js","assets/OfficialAlerts-BGC-MsPR.js","assets/PageFooterNote-Dji8-pWT.js","assets/PanelBoundary-Blh2_nyn.css","assets/PanelBoundary-BqmN5ZS4.js","assets/PeRiverChart-wy9g3uC5.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-O9zKtBZs.js","assets/RatesView-C9M2PUzB.js","assets/RelativeStrengthPanel-BPJm4VbY.js","assets/ReportGate-D4iHfc3p.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-Zxkk9KeR.js","assets/SecRadar-Clx_iUFQ.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-Coazu-HR.js","assets/StockChipsView-CSZ-8azC.js","assets/StockResearch-BjkcUeA_.js","assets/StorageAdminPanel-C7czbHcL.js","assets/SymbolCatalog-BiUOKd8x.js","assets/ThemesPage-BNMOAzt_.js","assets/ThemesPage-B_ArE-W1.css","assets/TimeChart-Cz2g21ak.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-DaaWnHlB.css","assets/WarrantsPage-zcOHbqia.js","assets/WorldAssetsView-Bfab4pOo.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-NICTGt4r.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-CEYlP6yu.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-BGejqGPT.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BNBEaDhD.js","assets/chart-BHF6haYo.js","assets/chartStore-iiZn10hh.js","assets/chevron-down-BWozEkm0.js","assets/dataSources-Dys9LVQ5.js","assets/dismissOutside-ZDAfUIKl.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-C3st9WG6.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-ByQatq0c.js","assets/index-BIQzJz0a.css","assets/index-D7_RZKAD.js","assets/index-jh05VtuY.js","assets/indexCandleDay-Ca5jcLYe.js","assets/indexMaParameters-CyTvicrF.js","assets/industryNames-C9L1Q4bg.js","assets/info-IrRN20tb.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BYSctMl9.js","assets/legacyImport-B0P5eVpr.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-BtZy7Dhw.js","assets/loadFailureReason-BeENzuCq.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-DkEoq-_d.js","assets/quoteStatus-DYnVdlTj.js","assets/rates-CBT2RCFM.css","assets/rates-CoZVjF-D.js","assets/rates-DOGBWi0Q.js","assets/react-DPIr46qh.js","assets/restore-BhSPDkYf.js","assets/settingsApi-DHEOhLbg.js","assets/sliders-horizontal-BWAFUwFa.js","assets/stockPeEvidence-uogsnkCa.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-1DbbT-hX.js","assets/themesMapModel-DtPeSG3P.js","assets/themesView-CVlJjcLl.js","assets/trash-2-C-K7KFZx.js","assets/twChips-BT7yvesC.js","assets/useChartHistoryLoad-DtGgBW4V.js","assets/useDialogFocus-7xl6gB0K.js","assets/useInsiderBuys-DdFrz4o_.js","assets/useLiveExtendedQuote-y6KUbC0F.js","assets/useLiveQuote-DVBfafNn.js","assets/useMonthlyRevenue-B5kJDsjV.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useOwnedCashLedgers-H7AUb0Jm.js","assets/useStockParameters-CyrwyCwR.js","assets/users-B2uAV2fq.js","assets/webPush-GOsVbaG8.js","assets/workspace-BDW0Pqs8.js","assets/workspace-BVuIR4fh.css","assets/worldPerformance-BUCoT2NV.js"];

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
