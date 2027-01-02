const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-6c58dd2394a5`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-CbKWeNwa.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-DBbsXwkD.js","assets/ChartPePane-CGn1q6WL.js","assets/Common-DLKVamtN.css","assets/Common-xTWDQJbk.js","assets/ConsoleDialog-DLi3TaX2.js","assets/ConsolePage-BF1-dlkZ.js","assets/ConsolePage-BtDAfUgp.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-rrSuJO3U.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-BzP243It.js","assets/EdgeYahooProvider-DLPJX6ei.js","assets/EntrySimulator-Cz8Aexgu.css","assets/EntrySimulator-Di1hed8e.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-BGyUigQ_.js","assets/FinancialsPage-BFe2PUrC.js","assets/FinancialsPage-DczYOLrE.css","assets/GrowthProvider-CJIWlgxR.js","assets/IconButton-CA5H-hv8.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-DZqUzGy2.js","assets/InspectionReadout-Db1Xfk8X.js","assets/JapanRatesView-D-0jBYMW.js","assets/LegacyImportCard-BNIIkuqD.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DRRwhS0C.js","assets/MarketDate-DG6IxtfX.js","assets/MarketsPage-Xqtdh95U.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-CvRKoGY8.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-Dx2iMH6E.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-IdMxKGek.js","assets/OfficialAlerts-D7vNUmTJ.js","assets/PageFooterNote-BNoxm5Zm.js","assets/PanelBoundary-B8O_SO4z.js","assets/PanelBoundary-Blh2_nyn.css","assets/PeRiverChart-DL0wVMfW.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-Cccu-Ufo.js","assets/RatesView-BAAIa1m1.js","assets/RelativeStrengthPanel-CNGjtPri.js","assets/ReportGate-BcXk8NO4.js","assets/ScreenerPage-BlPx24lK.js","assets/ScreenerPage-CcifhGoo.css","assets/SecRadar-Cc2DPB5Z.js","assets/StockChartList--nOcciIQ.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChipsView-CXvFd2Ig.js","assets/StockResearch-DHKYUgHt.js","assets/StorageAdminPanel-DucAuqgw.js","assets/SymbolCatalog-DTilYMc6.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-DabnL1H_.js","assets/TimeChart-BsSrpPrU.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-BDicAhEc.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-D1ktL8BE.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-CQEO71WG.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-G9d41mJb.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-BS2-ku8V.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-DewXeznU.js","assets/chart-BHF6haYo.js","assets/chartStore-D7Wbcj3B.js","assets/chevron-down-DD5ZCT1T.js","assets/dataSources-D1qGf9vh.js","assets/dismissOutside-BlB2Z-vc.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-D7LHGXI6.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-Ais1MNsS.js","assets/index-BIQzJz0a.css","assets/index-jh05VtuY.js","assets/indexCandleDay-CvjdfkFW.js","assets/indexMaParameters-B6xF1Ti7.js","assets/industryNames-C9L1Q4bg.js","assets/info-DXMgZeWw.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-DSd0II-S.js","assets/legacyImport-DKF-hj4F.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BRGWSyqr.js","assets/listPicker-BVT4wLnj.css","assets/loadFailureReason-DiZJNJbL.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-BcM2OJNX.js","assets/quoteStatus-kYtnGHzp.js","assets/rates-CBT2RCFM.css","assets/rates-DWoUr6-G.js","assets/rates-YgIZjyfb.js","assets/react-DPIr46qh.js","assets/restore-uJcGZ_Nq.js","assets/settingsApi-jILa7CTV.js","assets/sliders-horizontal-D7wkLqtS.js","assets/stockPeEvidence-o8N36O3X.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-BVngxDMt.js","assets/themesMapModel-DVhhhqDh.js","assets/themesView-CVlJjcLl.js","assets/trash-2-CMBDwfcN.js","assets/twChips-6x0Ljq-3.js","assets/useChartHistoryLoad-bUbgwdzh.js","assets/useDialogFocus-DgAcoJj_.js","assets/useInsiderBuys-Dn8RyBGl.js","assets/useLiveExtendedQuote-CRzNmUtc.js","assets/useLiveQuote-BYhJuZGc.js","assets/useMonthlyRevenue-WQd1CL1w.js","assets/useOwnedCashLedgers-D7z-1NK4.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-Ja1UAqpI.js","assets/users-DJSKYopV.js","assets/webPush-Nl2nU3Zz.js","assets/workspace-BVuIR4fh.css","assets/workspace-C0dLt83w.js","assets/worldPerformance-8YeDPh6w.js"];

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
