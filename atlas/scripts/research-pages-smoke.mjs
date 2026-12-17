// Serve the actual Pages build + repository report directory first; see docs/RESEARCH_ACCEPTANCE.md.
// Report and Pages bytes stay real and local. Optional backend reads have explicit offline fixtures.
import { chromium, webkit, devices } from "playwright";
import { openVolumeForResearch } from "./research-disclosure-ready.mjs";
import { networkBoundary } from '../e2e-support/network-boundary.mjs';
import { writeFile, mkdir } from "node:fs/promises";
import { resolve } from "node:path";
const out = process.env.RESEARCH_PAGES_OUT
  ? resolve(process.env.RESEARCH_PAGES_OUT)
  : resolve(import.meta.dirname, "../test-results/research-pages-live");
await mkdir(out, { recursive: true });
const base =
  process.env.RESEARCH_PAGES_BASE ||
  "http://127.0.0.1:4188/my-stock-screener/atlas/";
const results = [];
for (const [name, type, settings] of [
  ["desktop-chromium", chromium, { viewport: { width: 1440, height: 900 } }],
  ["iphone-webkit", webkit, devices["iPhone 13"]],
]) {
  const boundary = await networkBoundary();
  const browser = await type.launch();
  const context = await browser.newContext({
    ...settings,
    proxy: boundary.proxy,
    serviceWorkers: "block",
    locale: "zh-TW",
    timezoneId: "Asia/Taipei",
  });
  await boundary.register(context);
  // This smoke verifies bytes served by Pages, not the optional live cloud
  // overlay or the separate permanent archive. Exercise the retained data
  // fallback without passing on any other user-settings action.
  await context.route('**/functions/v1/user-settings', (route) =>
    route.request().method() === 'POST' && route.request().postDataJSON()?.action === 'index.list'
      ? route.fulfill({ status: 503, json: { ok: false, error: 'No live index settings in Pages smoke' } })
      : route.fallback(),
  );
  // Keep the real published candles while simulating an unavailable optional ticker.
  await context.route('https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT',
    route => route.fulfill({ status: 503 }));
  const reportArchive = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/index/';
  // The research tab also starts its optional relative-strength benchmark read.
  const optionalStockManifests = new Set(['tw/2330.TW.json', 'tw/6488.TWO.json', 'us/AAPL.json', 'us/SPY.json']);
  await context.route(
    (url) => {
      if (!url.href.startsWith(reportArchive)) return false;
      const relativePath = url.href.slice(reportArchive.length);
      return /^(?:tw|us)\/%255E[^/?#]+\.json$/.test(relativePath) || optionalStockManifests.has(relativePath);
    },
    (route) => route.fulfill({ status: 404 }),
  );
  const page = await context.newPage();
  const errors = [];
  const research = [];
  const monthly = [];
  const indexVolume = [];
  const cryptoAssets = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("response", (response) => {
    if (response.url().includes("/report/research/"))
      research.push({
        path: new URL(response.url()).pathname,
        status: response.status(),
        range: response.headers()["content-range"] ?? null,
        bytes: Number(response.headers()["content-length"] ?? 0),
      });
  });
  try {
    await page.goto(base + "?page=world&view=commodities");
    await page.getByRole('button', { name: /連續看全部圖表/ }).click();
    await page.getByRole("heading", { name: "WTI 原油" }).waitFor();
    await page.waitForFunction(() =>
      document
        .querySelector('[data-chart-identity="world:CMD-WTI"] .candle-ohlc')
        ?.textContent?.includes("O "),
    );
    await page.screenshot({
      path:
        out +
        "/" +
        (name === "iphone-webkit" ? "iphone-world.png" : "desktop-world.png"),
      fullPage: false,
    });
    const btc = page.locator('.world-candle-card').filter({ has: page.getByRole('heading', { name: 'BTC/USDT', exact: true }) });
    await btc.scrollIntoViewIfNeeded();
    await page.waitForFunction(() => document.querySelector('[data-chart-identity="world:CRYPTO-BTCUSDT"] .candle-ohlc')?.textContent?.includes('O '));
    if (!(await btc.innerText()).includes('USDT/BTC')) throw new Error('BTC/USDT must retain the actual quote currency');
    cryptoAssets.push({ pair: 'BTC/USDT', source: await btc.locator('.source-note').first().innerText() });
    await btc.screenshot({ path: resolve(out, name + '-btcusdt.png') });
    await page.getByRole("button", { name: "匯率", exact: true }).click();
    await page.getByRole('button', { name: /連續看全部圖表/ }).click();
    await page.getByRole("heading", { name: "USD/TWD", exact: true }).waitFor();
    await page.waitForFunction(() =>
      document
        .querySelector('[data-chart-identity="world:FX-USDTWD"] .candle-ohlc')
        ?.textContent?.includes("O "),
    );
    for (const market of ["tw", "us"]) {
      await page.goto(base + "?page=markets&market=" + market);
      // Exercise the real generated report and the bundled historical record,
      // including the case where the producer has not yet published monthly data.
      await page.waitForFunction(() => {
        const plots = [...document.querySelectorAll(".breakout-card .bo-history-chart")];
        return plots.length === 3 && plots.every(plot =>
          Number(plot.getAttribute("data-point-count")) >= 4 &&
          (plot.getAttribute("aria-label")?.match(/\d{4}-\d{2}-\d{2} \d+(?:\.\d+)?%/g)?.length ?? 0) >= 4,
        );
      });
      const card = page.locator("section.breakout-card");
      if (/近一週|近1週/.test(await card.innerText()))
        throw new Error("Full-market success rates still expose the retired weekly view");
      monthly.push({ market, pointCounts: await card.locator(".bo-history-chart").evaluateAll(plots =>
        plots.map(plot => Number(plot.getAttribute("data-point-count"))),
      ) });
      if (market === "tw") {
        const volume = page.getByRole("region", { name: "多頭末期警示", exact: true });
        // Phone/tablet widths show a collapsed summary first; open it before reading the detail.
        await volume.locator(".mw-score:visible, .mw-summary:visible").first().waitFor();
        const summary = volume.locator(".mw-summary");
        if (await summary.isVisible() && (await summary.getAttribute("aria-expanded")) === "false") await summary.click();
        await volume.getByLabel("警示價量窗口").waitFor();
        if (await volume.getByLabel("警示價量窗口").inputValue() !== "60")
          throw new Error("Market warnings must default to the researched 60-session window");
        if (await volume.locator(".mw-plot").count() !== 3)
          throw new Error("Market warnings must render all three charts");
        const rawResponse = await page.request.get(new URL("../report/market-warnings.json", base).href);
        if (!rawResponse.ok()) throw new Error("Real market warning calculation unavailable");
        const raw = await rawResponse.json();
        const latest = raw.markets.tw.indices["^TWII"].latest;
        const expected = value => value === null ? "資料不足" : `${(value * 100).toFixed(1)}%`;
        const values = await volume.locator(".mw-values dd").allTextContents();
        if (values[0] !== expected(latest.up_vol_up_ratio_60) || values[1] !== expected(latest.down_vol_down_ratio_60) ||
            values[2] !== `${expected(latest.avg60)}／${expected(latest.median756)}`)
          throw new Error("Warning ratios differ from the real generated calculation");
        const day = volume.locator(".mw-score time");
        if (await day.getAttribute("datetime") !== raw.markets.tw.asOf ||
            !(await day.innerText()).includes(raw.markets.tw.asOf.replaceAll("-", "/")))
          throw new Error("Market warning source date was lost");
        indexVolume.push({ symbol: "^TWII", asOf: raw.markets.tw.asOf, ratios: values });
      }
    }
    for (const symbol of ["2330.TW", "6488.TWO", "AAPL"]) {
      const volume = await openVolumeForResearch(page, base, symbol);
      await volume.getByText("上漲縮量比例", { exact: true }).waitFor();
      if (symbol === "2330.TW" && name === "iphone-webkit") {
        await volume.scrollIntoViewIfNeeded();
        await page.screenshot({
          path: resolve(out, "iphone-stock.png"),
          fullPage: false,
        });
      }
      if (symbol !== "AAPL") {
        await page.getByTestId("stock-tab-financials").click();
        await page.locator('.fin-chips-section[aria-busy="false"]').waitFor({ state: "attached" });
        const flow = page.locator("details.data-research").filter({
          has: page.locator(":scope > summary", { hasText: "法人買賣超" }),
        });
        await flow.locator(":scope > summary").click();
        await flow
          .getByText("法人買超日價格區間（估計）", { exact: true })
          .waitFor();
      } else {
        await page.getByTestId("stock-tab-research").click();
        const sec = page.getByRole("region", { name: "研究", exact: true }).locator("details.data-research").filter({
          has: page.locator(":scope > summary", { hasText: "SEC 8-K" }),
        });
        await sec.locator(":scope > summary").click();
        await sec
          .locator("summary", { hasText: /^查詢覆蓋與申報類型$/ })
          .click();
        await sec.getByText(/CIK 對應/).waitFor();
      }
    }
    const overflow = await page.evaluate(() =>
      Math.max(
        document.scrollingElement.scrollWidth - innerWidth,
        document.getElementById("main").scrollWidth -
          document.getElementById("main").clientWidth,
      ),
    );
    results.push({
      project: name,
      source: "Local Pages build with actual generated report JSON",
      research,
      monthly,
      indexVolume,
      cryptoAssets,
      errors,
      horizontalOverflow: overflow,
      passed:
        errors.length === 0 &&
        overflow <= 1 &&
        research.length >= 5 &&
        research.every((r) => r.status === 200 || r.status === 206) &&
        research.some(
          (r) => r.status === 206 && r.bytes > 0 && r.bytes < 100000,
        ),
    });
  } catch (error) {
    await page
      .screenshot({
        path: resolve(out, name + "-failure.png"),
        fullPage: false,
      })
      .catch(() => {});
    await writeFile(
      resolve(out, name + "-failure.json"),
      JSON.stringify(
        { url: page.url(), message: String(error), errors, research },
        null,
        2,
      ) + "\n",
    );
    throw error;
  } finally {
    await browser.close();
    await boundary.close();
    boundary.assertClean();
  }
}
await writeFile(
  resolve(out, "pages-live-smoke.json"),
  JSON.stringify({ checkedAt: new Date().toISOString(), results }, null, 2) +
    "\n",
);
console.log(JSON.stringify(results));
if (results.some((r) => !r.passed)) process.exit(1);
