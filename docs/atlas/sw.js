const scopeURL = new URL(self.registration.scope);
const scopePath = scopeURL.pathname.endsWith('/')
  ? scopeURL.pathname
  : `${scopeURL.pathname}/`;
const scopeRoot = new URL(scopePath, scopeURL.origin);
const CACHE_PREFIX = `atlas-shell-${encodeURIComponent(self.registration.scope)}-`;
const CACHE = `${CACHE_PREFIX}atlas-shell-v1-078aaffeedb8`;
const SCREENER_MEMORY_ONLY = scopePath.startsWith('/my-stock-screener/');
const manifestURL = new URL('manifest.webmanifest', scopeRoot);
const iconURLs = ['icon.svg', 'icon-192.png', 'icon-512.png'].map(
  (path) => new URL(path, scopeRoot),
);
const assetsPath = new URL('assets/', scopeRoot).pathname;
// Replaced with public JS/CSS chunk names by the existing versioned-build plugin.
const BUILD_ASSETS = ["assets/AverageTrueRange-Cwah627B.js","assets/ChartEngine-ANgICk5s.css","assets/ChartEngine-DZII_zwS.js","assets/ChartPage--Slh0wH6.css","assets/ChartPage-CoBty0I3.js","assets/ChartPePane-CzJVy5Uu.js","assets/Common-DLKVamtN.css","assets/Common-bOcvcVD7.js","assets/ConsoleDialog-DLTNEL3i.js","assets/ConsolePage-BtDAfUgp.css","assets/ConsolePage-D8XZrzdw.js","assets/DailyForeignFlow-BCkx6PeR.js","assets/DailyForeignFlow-BcPMq1lT.css","assets/DrawableCandleChart-BdB1LoGq.css","assets/DrawableCandleChart-D8tJZoZH.js","assets/EdgeYahooProvider-ObhoPG_l.js","assets/EntrySimulator-Cz8Aexgu.css","assets/EntrySimulator-gVolq5XB.js","assets/ExponentialMovingAverage-DXDU340a.js","assets/FinancialHistory-D65X-4PY.js","assets/FinancialsPage-CAsrAEJn.css","assets/FinancialsPage-Cs659Ra7.js","assets/GrowthProvider-Bd-VTldP.js","assets/IconButton-uSy89ZQs.js","assets/Inbox-C7Uktu7f.css","assets/Inbox-CETcZ-4a.js","assets/InspectionReadout-B4kOeOF-.js","assets/JapanRatesView-DDEUYmBT.js","assets/LegacyImportCard-B_n7sLeE.js","assets/LegacyImportCard-vdfJLxU8.css","assets/LiveQuotes-BAMJ7BUq.js","assets/MarketDate-Okx0Y33W.js","assets/MarketsPage-bmRM0G8K.js","assets/MarketsPage-iJR6e02x.css","assets/MexcCandleProvider-DRT4Wvyk.js","assets/MexcMarketChart-D5GBtEys.css","assets/MexcMarketChart-t12PEUs9.js","assets/MiniChart-ChR-4NQO.css","assets/MiniChart-CyIEqr_B.js","assets/OfficialAlerts-CpjJ7zf_.js","assets/PageFooterNote-C8HIKiP8.js","assets/PanelBoundary-BSfkV1ym.js","assets/PanelBoundary-Blh2_nyn.css","assets/PeRiverChart-DsnSdUjp.js","assets/RankingsPage-BMAoXSUn.css","assets/RankingsPage-DadIGFu9.js","assets/RatesView-0TwVsXRR.js","assets/RelativeStrengthPanel-uBqV26Po.js","assets/ReportGate-CWLrpAE2.js","assets/ScreenerPage-CcifhGoo.css","assets/ScreenerPage-CzpfEXHY.js","assets/SecRadar-DEjcSSfj.js","assets/StockChartList-Bg7_xgOu.css","assets/StockChartList-DW030r7W.js","assets/StockChipsView-Dr5ctewY.js","assets/StockResearch-CmjAkZAe.js","assets/StorageAdminPanel-DRc7pqho.js","assets/SymbolCatalog-B1OKJeMc.js","assets/ThemesPage-B_ArE-W1.css","assets/ThemesPage-Bfly0ju3.js","assets/TimeChart-WPS8vhNB.js","assets/TimeChart-ovghMpp-.css","assets/WarrantsPage-2Qrxhlav.js","assets/WarrantsPage-DaaWnHlB.css","assets/WorldAssetsView-Lr-HG7lG.js","assets/WorldPage-5o9kCr7Z.css","assets/WorldPage-DKNSPopg.js","assets/analysisComparisons-C_izSYm4.css","assets/analysisComparisons-Qi-e4kr8.js","assets/arrow-up-D3V2AAlE.js","assets/breakouts-B5bzOcT7.css","assets/breakouts-CgBNW5Lt.js","assets/breakouts-backfill-DShxafvh.js","assets/btcUsdtArchive-BJz8hB9r.js","assets/chart-BHF6haYo.js","assets/chartStore-Cxs3B-AL.js","assets/chevron-down-xP3PYLU7.js","assets/dataSources-NJMTiaC4.js","assets/dismissOutside-BzyR4xQJ.js","assets/epsBasis-Cn4zPXWS.js","assets/figures--YokGOXY.js","assets/figures-L1fs3nNn.css","assets/financialMetrics-ByQatq0c.js","assets/index-BIQzJz0a.css","assets/index-DdXMyA2G.js","assets/index-jh05VtuY.js","assets/indexCandleDay-DANHH4T1.js","assets/indexMaParameters-0eNNe0T1.js","assets/industryNames-C9L1Q4bg.js","assets/info-CgadRU6k.js","assets/keepRangeOnResize-BMHDJx05.js","assets/layers-syN88TM8.js","assets/legacyImport-CqlEJQVK.js","assets/lineLogin-BVkBchhr.js","assets/lineLoginConfig-CDuRX9og.js","assets/listPicker-BVT4wLnj.css","assets/listPicker-DgOD_yNE.js","assets/loadFailureReason-DSL_TUTL.js","assets/marketPresentation-9NoCeaFq.js","assets/peRiver-BcjbBwTo.js","assets/quoteStatus-Bz0IFBWu.js","assets/rates-BruchTvq.js","assets/rates-CBT2RCFM.css","assets/rates-DnpiJhw_.js","assets/react-DPIr46qh.js","assets/restore-BB1zn16T.js","assets/settingsApi-Cx9aOUkB.js","assets/sliders-horizontal-Cem-GGZk.js","assets/stockPeEvidence-C5yKUT_X.js","assets/stockTimeframeParameters-CEhO-fMc.js","assets/storage-D-cM9J9P.js","assets/supabase-BrCosHje.js","assets/sync-Cpk7gIK9.js","assets/themesMapModel-CgMaEJWm.js","assets/themesView-CVlJjcLl.js","assets/trash-2-DfuVNnlP.js","assets/twChips-yYzzaudk.js","assets/useChartHistoryLoad-CbABzSJJ.js","assets/useDialogFocus-DHHPdfa1.js","assets/useInsiderBuys-BkiDrc2F.js","assets/useLiveExtendedQuote-Bn51uCQt.js","assets/useLiveQuote-CKzuuHYD.js","assets/useMonthlyRevenue-BH3OgwIA.js","assets/useOwnedCashLedgers-B97wozlz.js","assets/useOwnedCashLedgers-DOIKzH74.css","assets/useStockParameters-IrJF-nZP.js","assets/users-DC1Bvy1c.js","assets/webPush-BryrTwas.js","assets/workspace-BVuIR4fh.css","assets/workspace-CqV-bSx2.js","assets/worldPerformance-BiEpfSw6.js"];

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
