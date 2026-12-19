const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-48a23f5d29de`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/ChartEngine-BdNN4_b1.js","assets/ChartEngine-CdZQw7Bn.css","assets/ChartPage-B3WT40AW.css","assets/ChartPage-C8mh6TgH.js","assets/ChartPePane-DhUPadAS.js","assets/Common-CFZVqAgr.css","assets/Common-DCOPPotd.js","assets/ConsoleDialog-LJigOEwg.js","assets/ConsolePage-BAvb8bzJ.css","assets/ConsolePage-Dz0zW1P8.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CnEKfCmc.js","assets/DrawableCandleChart-DM2LAE4N.css","assets/DrawableCandleChart-DwyTuAU9.js","assets/EdgeYahooProvider-DBBrYzAH.js","assets/EntrySimulator-C5BUwgt7.css","assets/EntrySimulator-CvslWYtJ.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-DEU3Agfo.js","assets/FinancialsPage-Di8VF0v2.js","assets/FinancialsPage-sjoVymNZ.css","assets/GrowthProvider-CTcIyjLY.js","assets/IconButton-Bow7LxfE.js","assets/Inbox-BazJU_rB.js","assets/Inbox-Dl0ldz2L.css","assets/IndicatorRegistry-CJdFoDlf.js","assets/JapanRatesView-DVR7zIXs.js","assets/LegacyImportCard-CIrd50aO.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-nhfpIBf9.js","assets/MarketDate-Bb-ibHlN.js","assets/MarketTimeLabels-B87s_3v_.js","assets/MarketsPage-CCYvaSwE.js","assets/MarketsPage-_niclCIK.css","assets/MexcMarketChart-BO1-oQT5.css","assets/MexcMarketChart-COhVherc.js","assets/MiniChart-4yIdjprr.css","assets/MiniChart-B5KHk_pK.js","assets/OfficialAlerts-Dbm0xcvE.js","assets/PageFooterNote-B7Ab_fif.js","assets/PeRiverCard-BDFs_w7O.css","assets/PeRiverCard-BkjDj0ky.js","assets/PeRiverChart-BiLIjlU_.js","assets/RatesView-DHG-FX-S.js","assets/RelativeStrengthPanel-CDjX9eeS.js","assets/ReportGate-CcMm119x.js","assets/ScreenerPage-DCUI1k3O.css","assets/ScreenerPage-Du5owX9W.js","assets/SecRadar-C_z46gVU.js","assets/SentimentPage-B6_JhR-1.js","assets/SentimentPage-DMj_DAbw.css","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-rqEBfGvT.js","assets/StockResearch-ZnBg0Fdt.js","assets/StorageAdminPanel-4pFtU3B0.js","assets/SymbolCatalog-DcSgjxq-.js","assets/ThemesPage-CLArJNaT.js","assets/ThemesPage-DQUn6uuH.css","assets/TimeChart-DtwkSwnE.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-CKbxGm2F.css","assets/WarrantsPage-CKpN7JNb.js","assets/WorldAssetsView-CLAUtdNU.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-Bt3zDGm6.js","assets/analysisComparisons-BaGgcJtc.css","assets/analysisComparisons-C-T5UXhQ.js","assets/arrow-up-DwZFv37o.js","assets/breakouts-G-l8GZ_z.css","assets/breakouts-Q4AB99aI.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BU_js2bn.js","assets/chart-CfD6Q502.js","assets/chartStore-BfKmKeIk.js","assets/chevron-down-ki-CATxb.js","assets/dataSources-Dh0M2vGM.js","assets/epsBasis-BcwOn-U5.js","assets/financialMetrics-BkwFaPDj.js","assets/index-B2z3FIbP.css","assets/index-BBg4XmRD.js","assets/index-jh05VtuY.js","assets/indexCandleDay-DyBTdHyT.js","assets/indexMaParameters-BFIm-lU4.js","assets/industryNames-C9L1Q4bg.js","assets/info-DJ27EfGQ.js","assets/layers-C5-1NY2F.js","assets/legacyImport-Cgp8IpM1.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-D7ykx_0Y.js","assets/listPicker-Lj23INtP.css","assets/loadFailureReason-B2yYwH9T.js","assets/marketPresentation-BQDJoeO0.js","assets/quoteStatus-CQHfX5Q7.js","assets/rates-BCBmt31F.css","assets/rates-CwAKAJLm.js","assets/rates-D8p3Uxr2.js","assets/react-DPIr46qh.js","assets/sentiment.sample-GYOuCKyF.js","assets/settingsApi-L0_vrrNc.js","assets/sliders-horizontal-DlVzxQPI.js","assets/stockPeEvidence-D2m3fhiK.js","assets/stockTimeframeParameters-VuzIdoFj.js","assets/storage-CmnOMfXp.js","assets/supabase-BrCosHje.js","assets/sync-CNdkoKJQ.js","assets/themesMapModel-BPQzXXlk.js","assets/themesView-CVlJjcLl.js","assets/twChips-DkmZ2Rn7.js","assets/useDialogFocus-D9Dk-rSO.js","assets/useLiveExtendedQuote-DxMBT0mc.js","assets/useLiveQuote-BVbeIJ07.js","assets/useMonthlyRevenue-DYFu7sin.js","assets/useOwnedCashLedgers-Bq9KCDCM.js","assets/useStockParameters-C1e39tuU.js","assets/webPush-BHF1Aotl.js","assets/workspace-Beofb9Jf.js","assets/workspace-CjKEbudh.css","assets/worldPerformance-DnfaPdOh.js"];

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
