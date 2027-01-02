const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-ad1d0ab602be`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-B9G-4l7b.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-DioJu08k.js","assets/ChartPePane-BQzOetOD.js","assets/Common-DLKVamtN.css","assets/Common-aHnZYl9U.js","assets/ConsoleDialog-Bn9_uxk3.js","assets/ConsolePage-BYGY6-v4.js","assets/ConsolePage-BtDAfUgp.css","assets/DailyForeignFlow-BcPMq1lT.css","assets/DailyForeignFlow-CUJT2Kgf.js","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-C85gGew8.js","assets/EdgeYahooProvider-BWGccvIA.js","assets/EntrySimulator-Cz8Aexgu.css","assets/EntrySimulator-FO1PmDdv.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-C76xQvSA.js","assets/FinancialsPage-B1ricVn8.js","assets/FinancialsPage-DczYOLrE.css","assets/GrowthProvider-DnVWF7DP.js","assets/IconButton-C_IHpBAG.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-qZfGS2-Z.js","assets/InspectionReadout-BajqjS6D.js","assets/JapanRatesView-DR_HB1bU.js","assets/LegacyImportCard-B57SMgje.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-DcXuDJHh.js","assets/MarketDate-BVee0wEb.js","assets/MarketsPage-BrHwg0NG.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-OExEBXBO.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-WHEx08UC.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-Mym3NXWe.js","assets/OfficialAlerts-BB8kgVjd.js","assets/PageFooterNote-C6c88O0I.js","assets/PanelBoundary-Blh2_nyn.css","assets/PanelBoundary-CI2M4xEa.js","assets/PeRiverChart-CG8fIgT4.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-BfWMMa96.js","assets/RatesView-CCp0EDxo.js","assets/RelativeStrengthPanel-N1n4UKZy.js","assets/ReportGate-BV8NpUz9.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-DjKw_Dji.js","assets/SecRadar-CPH2ZE0b.js","assets/StockChartList-B1xB68-a.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChipsView-BVkMX9x5.js","assets/StockResearch-DwxIVA-N.js","assets/StorageAdminPanel-DJJSK_R2.js","assets/SymbolCatalog-BF2w3Z_L.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-BqLO5HpU.js","assets/TimeChart-DsmYp4UK.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-DTP7CMkR.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-DWEMeIks.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-BtBTG5BE.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-BWcVk0xD.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-C_ct4awW.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-zd_myzIZ.js","assets/chart-BHF6haYo.js","assets/chartStore-CV2cU39_.js","assets/chevron-down-D46myH_V.js","assets/dataSources-D9qctyni.js","assets/dismissOutside-DNuSin2d.js","assets/epsBasis-Cn4zPXWS.js","assets/figures-CbFizaAn.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-DrkJnkZG.js","assets/index-0SQmRTLg.js","assets/index-BIQzJz0a.css","assets/index-jh05VtuY.js","assets/indexCandleDay-CK_6BOL-.js","assets/indexMaParameters-CbjxTyfm.js","assets/industryNames-C9L1Q4bg.js","assets/info-w4xOXNPr.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-fVR4B46H.js","assets/legacyImport-FRzhRVTX.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-CYGJ_nqO.js","assets/loadFailureReason-wTARhnnt.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-BO0iISR1.js","assets/quoteStatus-DCscqGHI.js","assets/rates--YK-XdII.js","assets/rates-BzlMCCaJ.js","assets/rates-CBT2RCFM.css","assets/react-DPIr46qh.js","assets/restore-CxbiBYsR.js","assets/settingsApi-Oh5XTg-9.js","assets/sliders-horizontal-BQvbbNEO.js","assets/stockPeEvidence-B2OieLpw.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-BiV5Pbr_.js","assets/themesMapModel-4zmf-Su3.js","assets/themesView-CVlJjcLl.js","assets/trash-2-BPNAZqTx.js","assets/twChips-C839HBv0.js","assets/useChartHistoryLoad-DQi8sg4-.js","assets/useDialogFocus-B69bZHXS.js","assets/useInsiderBuys-DVgkiFx-.js","assets/useLiveExtendedQuote-BWhtRwuO.js","assets/useLiveQuote-3OuRLn8n.js","assets/useMonthlyRevenue-BOt-wu1G.js","assets/useOwnedCashLedgers-CZxqK3hP.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-ZpqwsXN_.js","assets/users-BTglIq4B.js","assets/webPush-DY992JaH.js","assets/workspace-BVuIR4fh.css","assets/workspace-Cgg4Z7tx.js","assets/worldPerformance-DlFv1rBf.js"];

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
