const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-09808667329b`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Ba10MVtx.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-ByCo3tCA.js","assets/ChartPage-DR-0hCEG.css","assets/ChartPage-hzt9j3gR.js","assets/ChartPePane-BQw9tH1b.js","assets/Common-CFZVqAgr.css","assets/Common-pEDQlyEd.js","assets/ConsoleDialog-CWMCcCXK.js","assets/ConsolePage-C752W-0R.css","assets/ConsolePage-DrlnmHr1.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-C8ypkZzS.js","assets/DrawableCandleChart-D9xUerey.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/EdgeYahooProvider-NOvmux_j.js","assets/EntrySimulator-DQqbinjd.css","assets/EntrySimulator-YTjO4MD6.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-Dv0G61PH.js","assets/FinancialsPage-BsGSQpWg.css","assets/FinancialsPage-DGwHff-u.js","assets/GrowthProvider-ksoq7MtS.js","assets/IconButton-BPeIdxeA.js","assets/Inbox-BAV2LxMI.js","assets/Inbox-C7Uktu7f.css","assets/InspectionReadout-tfqVtgZv.js","assets/JapanRatesView-DJcrXe-a.js","assets/LegacyImportCard-DSL-CRQq.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-BIER7IXz.js","assets/MarketDate-CCUzjpu6.js","assets/MarketTimeLabels-Dz19pHv0.js","assets/MarketsPage-7R6G12Ke.css","assets/MarketsPage-DoFasvEG.js","assets/MexcCandleProvider-jpYl0SJH.js","assets/MexcMarketChart-D3U5pd1v.js","assets/MexcMarketChart-D5GBtEys.css","assets/MiniChart-B_aHJuse.js","assets/MiniChart-ChR-4NQO.css","assets/OfficialAlerts-D_ohve8y.js","assets/PageFooterNote-D61FjL5K.js","assets/PanelBoundary-BM5WrAgD.css","assets/PanelBoundary-BmFGRZWm.js","assets/PeRiverChart-Bs2LFECA.js","assets/RatesView-C80DqwUu.js","assets/RelativeStrengthPanel-DldeFG2m.js","assets/ReportGate-C5ONQDS3.js","assets/ScreenerPage-CdyH66Hm.js","assets/ScreenerPage-mDA8yqNR.css","assets/SecRadar-BLyJb6_a.js","assets/StockChartList-B1S5RNjI.js","assets/StockChartList-Bg7_xgOu.css","assets/StockResearch-B3Yu7j8t.js","assets/StorageAdminPanel-JBLP_joP.js","assets/SymbolCatalog-BGa-laTS.js","assets/ThemesPage-BthM-DL7.js","assets/ThemesPage-slCLvTtQ.css","assets/TimeChart-8Vfu6okd.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-Cdg4zBwH.css","assets/WarrantsPage-jFJeglXj.js","assets/WorldAssetsView-CbCALhxL.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-CbPGAQ9I.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-JevdiwWC.js","assets/breakouts-Bl1fligI.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DTVMjvS4.js","assets/chart-BG5hz0CS.js","assets/chartStore-D6pCh6Pv.js","assets/chevron-down--iJqajTc.js","assets/dataSources-BtRRi_8U.js","assets/epsBasis-Jf7P6GYY.js","assets/financialMetrics-CHqPlvBe.js","assets/index-BFFNRns0.js","assets/index-BReFCEqD.css","assets/index-jh05VtuY.js","assets/indexCandleDay-CApZvxvo.js","assets/indexMaParameters-CXTP9pu4.js","assets/industryNames-C9L1Q4bg.js","assets/info-BzPKUje1.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-BuL51Lcn.js","assets/legacyImport-xfzoW6bG.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-DHkoVktM.js","assets/loadFailureReason-D9ekzfZT.js","assets/marketPresentation-BQDJoeO0.js","assets/peRiver-DNNsmXGK.js","assets/quoteStatus-BANkxYbK.js","assets/rates-B-6yNkhK.js","assets/rates-CBT2RCFM.css","assets/rates-Cv7nTeRS.js","assets/react-DPIr46qh.js","assets/settingsApi-wBCBrROO.js","assets/sliders-horizontal-yBN_dbiK.js","assets/stockPeEvidence-DOvcfWHV.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-CuARVuu7.js","assets/themesMapModel-Drx4DyLC.js","assets/themesView-CVlJjcLl.js","assets/trash-2-CPOJ9RbM.js","assets/twChips-BzrJKZUK.js","assets/useChartHistoryLoad-8dDbPmB3.js","assets/useDialogFocus-C6BL4I1R.js","assets/useLiveExtendedQuote-CLlF566T.js","assets/useLiveQuote-Brp4IFBQ.js","assets/useMonthlyRevenue-BOTETNuZ.js","assets/useOwnedCashLedgers-nVcqVgjc.js","assets/useStockParameters-DFQaCWTi.js","assets/webPush-SVn7hb0i.js","assets/workspace-9bQGutKF.css","assets/workspace-CuI2qiZq.js","assets/worldPerformance-B4hkby4l.js"];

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
