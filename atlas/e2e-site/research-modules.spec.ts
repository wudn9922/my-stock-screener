import { settleLayout } from "./layout";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from "./mocks";
import { researchFixtureBody, researchFixtureRoot } from "./research-fixtures";
const report = resolve(import.meta.dirname, "../../docs/report");
async function setup(page: Page) {
  await mockSite(page);
  await page.clock.setFixedTime(new Date("2026-10-22T10:00:00Z"));
  await page.route("**/my-stock-screener/report/research/**", (route) => {
    const relative = new URL(route.request().url()).pathname.split(
      "/research/",
    )[1]!;
    if (!/^[A-Za-z0-9_./-]+\.json$/.test(relative))
      return route.fulfill({ status: 400 });
    try {
      const body = researchFixtureBody(relative);
      const range = /^bytes=(\d+)-(\d+)$/.exec(
        route.request().headers()["range"] ?? "",
      );
      return route.fulfill({
        status: range ? 206 : 200,
        contentType: "application/json",
        body: range
          ? body.subarray(Number(range[1]), Number(range[2]) + 1)
          : body,
      });
    } catch {
      return route.fulfill({ status: 404, body: "not recorded" });
    }
  });
  await page.route("**/my-stock-screener/report/tw-chips.json", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: readFileSync(resolve(researchFixtureRoot, "tw-chips.json"), "utf8"),
    }),
  );
  await page.route("**/my-stock-screener/report/financials/*.json", (route) => {
    const symbol = new URL(route.request().url()).pathname.split("/").at(-1)!;
    try {
      return route.fulfill({
        contentType: "application/json",
        body: readFileSync(resolve(report, "financials", symbol), "utf8"),
      });
    } catch {
      return route.fulfill({ status: 404 });
    }
  });
}
const noOverflow = (page: Page) =>
  page.evaluate(() =>
    Math.max(
      document.scrollingElement!.scrollWidth - innerWidth,
      document.getElementById("main")!.scrollWidth -
        document.getElementById("main")!.clientWidth,
    ),
  );
test("world views, historical source frequency, reload and browser back", async ({
  page,
}, info) => {
  await setup(page);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto("./?page=world&view=commodities");
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(
    page.getByRole("heading", { name: "原物料", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("heading", { name: "WTI 原油" })).toBeVisible();
  await expect(
    page.getByTestId("research-candle-host").first().locator("canvas").first(),
  ).toBeVisible();
  const gold = page
    .locator("article.card")
    .filter({ has: page.getByRole("heading", { name: "黃金", exact: true }) });
  await gold.scrollIntoViewIfNeeded();
  await expect(
    gold.getByTestId("research-candle-host").locator("canvas").first(),
  ).toBeVisible();
  await expect(gold).toContainText("期貨");
  const goldSource = gold.locator(".research-provenance");
  await expect(goldSource).not.toHaveAttribute("open");
  await expect(goldSource.locator("a")).not.toBeVisible();
  await goldSource.locator(":scope > summary").click();
  await expect(goldSource.locator("a")).toHaveText("Yahoo Finance daily OHLC");
  await expect(goldSource.locator("a")).toBeVisible();
  await expect(gold.locator('.candle-ohlc')).toContainText('O ');
  await page.getByRole("button", { name: "匯率", exact: true }).click();
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(page).toHaveURL(/view=fx/);
  await expect(
    page.getByRole("heading", { name: "USD/TWD", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("每 1 USD 兌 TWD").first()).toBeVisible();
  // A title comes from metadata before the lazy candle effect runs. Verify real
  // bars before replacing the document; reloading between those two phases can
  // make WebKit start fetch on an already-unloading document.
  const fx = page.locator('[data-chart-identity="world:FX-USDTWD"]');
  await expect(fx.locator('.candle-ohlc')).toContainText('O ');
  await page.reload();
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(
    page.getByRole("heading", { name: "USD/TWD", exact: true }),
  ).toBeVisible();
  await expect(fx.locator('.candle-ohlc')).toContainText('O ');
  await page.goBack();
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(page.getByRole("heading", { name: "WTI 原油" })).toBeVisible();
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
  await page.screenshot({
    path: info.outputPath("research-world.png"),
    fullPage: true,
  });
});
for (const [label, time, late] of [
  ["before due", "2026-10-24T07:59:59Z", false],
  ["one trading day", "2026-10-25T09:25:45Z", false],
  ["three trading days", "2026-10-28T09:25:45Z", true],
] as const) test(`FX lists a pending close with the last verified date, not a source failure (${label})`, async ({ page }) => {
  await setup(page);
  await page.clock.setFixedTime(new Date(time));
  await page.route("**/my-stock-screener/report/research/world-assets.json", route => {
    const snapshot = JSON.parse(researchFixtureBody("world-assets.json").toString());
    Object.assign(snapshot.series.usdjpy, {
      status: "ok",
      pendingClose: { date: "2026-10-23", dueAt: "2026-10-24T08:00:00Z", lateAt: "2026-10-27T08:00:00Z" },
    });
    return route.fulfill({ json: snapshot });
  });
  // The FX module is lazy loaded after navigation. Wait for its actual
  // manifest before checking the DOM, rather than spending the assertion
  // timeout resolving unrelated startup modules on a cold browser.
  await Promise.all([
    page.waitForResponse(response => response.ok() && new URL(response.url()).pathname.endsWith("/research/world-assets.json")),
    page.goto("./?page=world&view=fx", { waitUntil: "domcontentloaded" }),
  ]);
  const yen = page.getByRole("region", { name: "匯率清單" }).getByRole("button", { name: /USD\/JPY/ });
  await expect(yen).toContainText("資料日 2026/10/22");
  await expect(yen).toContainText("來源尚未提供 2026/10/23 收盤價");
  await expect(yen).not.toContainText("沿用有效報價");
  if (late) await expect(yen).toContainText("日線資料落後");
  else await expect(yen).not.toContainText("日線資料落後");
  // The chart has its own lazy request; the list's already-rendered candle is
  // not evidence that the chart header can be asserted yet.
  const [candle] = await Promise.all([
    page.waitForResponse(response => response.ok() &&
      new URL(response.url()).pathname.endsWith("/research/candles/usdjpy.json")),
    yen.click(),
  ]);
  expect(await candle.finished()).toBeNull();
  await expect(page.getByTestId("world-quote-stamp")).toHaveText(
    "資料日 2026-10-22 · 來源尚未提供 2026-10-23 收盤價" + (late ? " · 日線資料落後" : ""),
  );
});
test("USD/CNY keeps held Yahoo candles separate from the ECB reference line", async ({ page }) => {
  await setup(page);
  await page.clock.setFixedTime(new Date("2026-12-26T11:00:00Z"));
  let failed = false;
  await page.route("**/my-stock-screener/report/research/world-assets.json", route => {
    const snapshot = JSON.parse(researchFixtureBody("world-assets.json").toString());
    const yuan = snapshot.series.usdcny;
    Object.assign(yuan, {
      status: "stale", stalledThrough: "2026-12-24", stagnantDates: ["2026-12-23", "2026-12-24"],
      cnyReference: {
        methodVersion: "research-v1", basis: "ecb-eur-cross", unit: "CNY/USD",
        source: "European Central Bank (ECB)", sourceUrl: "https://www.ecb.europa.eu/stats/eurofxref/",
        asOf: "2026-12-24", publishedAt: null, fetchedAt: "2026-12-26T09:00:00Z",
        status: failed ? "stale" : "ok",
        missingReason: failed ? "ECB 參考匯率暫時無法取得。" : null,
        history: [["2026-12-23", 7.1575 / 1.0678], ["2026-12-24", 7.1433 / 1.0695]],
      },
    });
    return route.fulfill({ json: snapshot });
  });
  await page.goto("./?page=world&view=fx", { waitUntil: "domcontentloaded" });
  const rows = page.getByRole("region", { name: "匯率清單" });
  const yuan = rows.getByRole("button", { name: /USD\/CNY/ });
  const yen = rows.getByRole("button", { name: /USD\/JPY/ });
  const reference = page.getByRole("article", { name: "美元／人民幣 ECB 參考匯率" });
  const line = reference.getByRole("img", { name: "ECB 美元／人民幣參考匯率折線" });
  await expect(yuan).toContainText("參考價資料日 2026/12/24");
  await expect(yuan).toContainText("ECB 每日參考價");
  await expect(yuan).toContainText("6.6791");
  await expect(yuan).not.toContainText("2026/10/22");
  await expect(yen).not.toContainText("疑似停滯");
  await expect(reference).toContainText("非市場收盤價");
  await expect(reference).toContainText("6.6791");
  await expect(reference).toContainText("參考匯率資料日 2026/12/24");
  await expect(line).toHaveAttribute("data-chart-series", "ecb-usdcny:right");
  await expect(line.locator("canvas").first()).toBeVisible();
  // The line needs room to move, and the text stays inside the card's padding.
  expect((await line.boundingBox())!.height).toBeGreaterThanOrEqual(180);
  const [card, heading] = [(await reference.boundingBox())!, (await reference.getByRole("heading").boundingBox())!];
  expect(heading.x - card.x).toBeGreaterThanOrEqual(12);
  await expect(reference.getByTestId("research-candle-host")).toHaveCount(0);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  failed = true;
  await page.getByRole("button", { name: "重新讀取快照" }).click();
  await expect(reference).toContainText("ECB 參考匯率暫時無法取得。");
  await expect(reference).toContainText("6.6791");
  await expect(yuan).toContainText("沿用上次參考價");
  await yuan.click();
  await expect(reference).toBeFocused();
  await page.getByRole("button", { name: /連續看全部圖表/ }).click();
  await expect(line).toBeVisible();
  await expect(reference).toHaveCount(1);
  await expect(page.locator('[data-chart-identity="world:FX-USDCNY"]')).toHaveCount(0);
});

test("Taiwan real chips, institutional units, volume structure and symbol separation", async ({
  page,
}, info) => {
  await setup(page);
  await page.goto("./?page=chart&symbol=2330.TW&tf=1D&view=chips");
  await page.getByTestId("chips-part-holders").click();
  await page
    .locator("summary")
    .filter({ hasText: "大戶持股比例與集保戶人數" })
    .click();
  await expect(
    page.getByRole("heading", { name: "大戶持股比例與集保戶人數" }),
  ).toBeVisible();
  await expect(page.getByText("87.33%").first()).toBeVisible();
  await page.getByTestId("chips-part-institutions").click();
  const institutional = page.getByRole("region", { name: "籌碼", exact: true }).getByRole("region", { name: "法人買賣超", exact: true });
  await expect(institutional.locator(".research-provenance").first()).toContainText("2026/10/22");
  // No separate unit switch; each reading uses the shared whole-lot/odd-lot convention.
  await expect(institutional.getByRole("combobox")).toHaveCount(2);
  await expect(institutional.locator('option[value="shares"], option[value="lots"]')).toHaveCount(0);
  const stat = (label: string) => institutional.locator(".research-stat").filter({
    has: page.getByText(label, { exact: true }),
  }).locator("dd");
  await expect(stat("10/22 賣出")).toHaveCount(1);
  await expect(stat("10/22 買進").getByTitle("原始股數：12,403,967 股")).toContainText("12,404 張");
  await expect(stat("10/22 買賣超").getByTitle("原始股數：-12,694,626 股")).toContainText("-12,695 張");
  await expect(stat("10/22 買賣超").locator(".sr-only")).toHaveText("（原始股數：-12,694,626 股）");
  await expect(stat("外資淨買超／當日成交量")).toHaveText("-42.6%");
  const caption = institutional.locator("figcaption");
  await expect(caption).toContainText("2026/10/22");
  await expect(institutional.getByRole("slider")).toHaveAttribute("aria-valuetext", "2026/10/22");
  await expect(institutional.locator(".research-plot > small")).toHaveText(/^\d{4}\/\d{2}\/\d{2} – 2026\/10\/22$/);
  await expect(caption.getByTitle("原始股數：-12,694,626 股")).toContainText("-12,695 張");
  await expect(institutional.locator("svg rect title").last()).toHaveText("2026/10/22 -12,695 張（原始股數：-12,694,626 股）");
  await institutional.getByLabel("法人", { exact: true }).selectOption("trust");
  await expect(stat("10/22 買賣超").getByTitle("原始股數：1,349,951 股")).toContainText("1,350 張");
  await expect(caption.getByTitle("原始股數：1,349,951 股")).toContainText("1,350 張");
  await institutional.getByLabel("法人", { exact: true }).selectOption("foreign");
  await expect(institutional).toContainText("法人買超日價格區間（估計）");
  const costDetails = institutional.locator("details").filter({
    has: page.locator(":scope > summary", { hasText: "估計使用的實際觀測日" }),
  });
  await costDetails.locator(":scope > summary").click();
  await expect(costDetails.getByRole("columnheader", { name: "正向淨買超", exact: true })).toBeVisible();
  await expect(costDetails.locator("tbody tr").first().locator("td").nth(1)
    .getByTitle("原始股數：3,090,730 股")).toContainText("3,091 張");
  await expect(page.locator('.financials-page-body details.data-research > summary').filter({ hasText: '價量分析' })).toHaveCount(0);
  await page.getByTestId("stock-tab-analysis").click();
  const volume = page.getByRole("region", { name: "價量分析結果", exact: true });
  await expect(volume.locator(".research-stats dt")).toHaveText([
    "異常量 RVOL20", "上漲放量比例", "上漲縮量比例", "下跌放量比例", "下跌縮量比例",
  ]);
  await expect(volume.locator(".volume-analysis-anomaly dd")).toContainText("1.2");
  await expect(volume.locator("table, svg")).toHaveCount(0);
  for (const removed of ["ADV", "Amihud", "流動性與完整數據", "近期最大量日期", "價格變化", "連續縮量上漲"])
    await expect(volume).not.toContainText(removed);
  await volume.getByText("調整門檻與計算方式", { exact: true }).click();
  await volume.getByLabel("異常放量門檻").fill("1");
  await expect(volume.locator(".volume-analysis-anomaly dd")).toContainText("異常放量");
  await volume.getByLabel("價量觀測窗口").selectOption("5");
  const volumeNote = volume.locator(".volume-analysis-ratios .research-note").filter({
    has: page.locator(":scope > summary", { hasText: "計算說明" }),
  });
  await expect(volumeNote.locator(":scope > summary")).toContainText("/5 日");
  await expect(volumeNote).not.toHaveAttribute("open");
  await expect(volumeNote.locator("p").first()).not.toBeVisible();
  await volumeNote.locator(":scope > summary").click();
  await expect(volumeNote.locator("p").first()).toBeVisible();
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  await page.screenshot({
    path: info.outputPath("research-tw.png"),
    fullPage: true,
  });
  await page.goto("./?page=financials&symbol=AAPL");
  await expect(
    page.getByRole("heading", { name: "大戶持股比例與集保戶人數" }),
  ).toHaveCount(0);
  await expect(page.locator('.financials-page-body details.data-research > summary').filter({ hasText: 'SEC 8-K' })).toHaveCount(0);
  await page.getByTestId("stock-tab-analysis").click();
  await page.getByTestId("stock-tab-research").click();
  await page.getByTestId("stock-tab-notices").click();
  // One stock's filings show at once, without a second card to open.
  const sec = page.getByRole("region", { name: "公告", exact: true });
  await expect(sec.getByRole("heading", { name: "SEC 8-K 重大事件", exact: true })).toBeVisible();
  const coverage = sec.locator('details.research-note').filter({
    has: page.locator(':scope > summary', { hasText: /^查詢覆蓋與申報類型$/ }),
  });
  const cik = coverage.getByText(/CIK 對應/);
  await expect(coverage).not.toHaveAttribute('open');
  await expect(cik).toBeAttached();
  await expect(cik).not.toBeVisible();
  await coverage.locator(':scope > summary').click();
  await expect(coverage).toHaveAttribute('open', '');
  await expect(cik).toBeVisible();
  await expect(sec).not.toContainText("2330.TW");
});
test("institutional flow keeps signed odd lots and zero in shares across all readouts", async ({ page }) => {
  await setup(page);
  await page.goto("./?page=chart&symbol=1240.TWO&tf=1D&view=chips");
  const institutional = page.getByRole("region", { name: "籌碼", exact: true }).getByRole("region", { name: "法人買賣超", exact: true });
  const stat = (label: string) => institutional.locator(".research-stat").filter({
    has: page.getByText(label, { exact: true }),
  }).locator("dd");
  await institutional.getByLabel("法人", { exact: true }).selectOption("dealer");
  await expect(stat("10/22 買賣超")).toHaveText("-295 股");
  await expect(institutional.locator("figcaption")).toContainText("-295 股");
  await expect(institutional.locator("svg rect title").last()).toHaveText("2026/10/22 -295 股");
  await institutional.getByText("每日明細與法人分類", { exact: true }).click();
  await expect(institutional.getByRole("cell", { name: "-295 股", exact: true })).toBeVisible();
  await institutional.getByLabel("法人", { exact: true }).selectOption("trust");
  await expect(stat("10/22 買賣超")).toHaveText("0 股");
  await expect(institutional.locator("figcaption")).toContainText("0 股");
});
test("institutional flow uses 當日 when the source provides no date", async ({ page }) => {
  await setup(page);
  const symbol = "2330.TW";
  const role = { windows: {} };
  const body = Buffer.from(JSON.stringify({
    symbol, market: "TW", currency: "TWD", unit: "shares",
    methodVersion: "research-v1", source: "臺灣證券交易所 T86",
    sourceUrl: "https://www.twse.com.tw/rwd/zh/fund/T86",
    asOf: null, status: "unavailable", fetchedAt: null, publishedAt: null, missingReason: null,
    rows: [], summary: { foreign: role, trust: role, dealer: role },
    costs: { foreign: {}, trust: {}, dealer: {} }, priceBasis: "close",
  }));
  await page.route("**/report/research/institutions.json", route => route.fulfill({
    json: { generatedAt: "2026-10-22T10:00:00Z", storage: { format: "research-market-v1",
      markets: { TW: { path: "institutions/TW.json", records: { [symbol]: [0, body.length, 0] }, shapes: {} } } } },
  }));
  await page.route("**/report/research/institutions/TW.json*", route => route.fulfill({
    status: 206, contentType: "application/json", body,
    headers: { "Content-Range": `bytes 0-${body.length - 1}/${body.length}` },
  }));
  await page.goto("./?page=chart&symbol=2330.TW&tf=1D&view=chips");
  const institutional = page.getByRole("region", { name: "法人買賣超", exact: true });
  for (const label of ["當日 買進", "當日 賣出", "當日 買賣超"]) {
    const value = institutional.locator(".research-stat").filter({ has: page.getByText(label, { exact: true }) }).locator("dd");
    await expect(value).toHaveText("N/A");
  }
});
for (const mode of ["versioned-range", "bounded-full-file", "wrong-symbol"] as const) {
  test(`stock research byte range recovery: ${mode}`, async ({ page }) => {
    await setup(page);
    const index = JSON.parse(researchFixtureBody("volume.json").toString("utf8")) as {
      generatedAt: string;
      storage: { markets: { US: { records: Record<string, [number, number, ...number[]]> } } };
    };
    const [offset, length] = index.storage.markets.US.records.AAPL!;
    const end = offset + length - 1;
    const body = researchFixtureBody("volume/US.json");
    const record = body.subarray(offset, end + 1);
    const otherStock = Buffer.from(record.toString("utf8").replace('"AAPL"', '"MSFT"'));
    expect(offset).toBeGreaterThan(0);
    expect(otherStock).not.toEqual(record);
    expect(otherStock.length).toBe(length);
    const requests: { version: string | null; range: string | undefined }[] = [];
    await page.route((url) => url.pathname.endsWith("/research/volume/US.json"), (route) => {
      const version = new URL(route.request().url()).searchParams.get("v");
      requests.push({ version, range: route.request().headers().range });
      const partial = version !== null && mode === "versioned-range";
      const response = partial ? record
        : version !== null && mode === "wrong-symbol"
          ? Buffer.concat([body.subarray(0, offset), otherStock, body.subarray(end + 1)])
          : body;
      return route.fulfill({
        status: partial ? 206 : 200,
        contentType: "application/json",
        headers: {
          "content-length": String(response.length),
          ...(partial ? { "content-range": `bytes ${offset}-${end}/${body.length}` } : {}),
        },
        body: response,
      });
    });
    await page.goto("./?page=chart&symbol=AAPL&tf=1D");
    await page.getByTestId("stock-tab-analysis").click();
    const volume = page.getByRole("region", { name: "價量", exact: true });
    const stats = volume.getByText("上漲縮量比例", { exact: true });
    if (mode === "wrong-symbol") {
      await expect(volume).toContainText("股票代號不符，已拒絕顯示其他股票資料");
      await expect(stats).toHaveCount(0);
    } else {
      await expect(stats).toBeVisible();
      await expect(volume).not.toContainText("資料站未提供單檔股票讀取");
    }
    await expect(page.getByTestId("active-symbol")).toHaveText("AAPL");
    expect(requests).toEqual([
      { version: null, range: `bytes=${offset}-${end}` },
      { version: index.generatedAt, range: `bytes=${offset}-${end}` },
    ]);
  });
}
test("official alert timeline and stale source cannot become normal status", async ({
  page,
}) => {
  await setup(page);
  await page.goto("./?page=markets&market=tw");
  const alerts = page.locator("details.data-research").filter({
    has: page.locator(":scope > summary", { hasText: "台股官方注意" }),
  });
  await alerts.locator(":scope > summary").click();
  await alerts.getByLabel("注意處置搜尋").fill("3354");
  await expect(alerts).toContainText("3354.TWO");
  await expect(
    alerts.getByRole("link", { name: "查看官方公告原文" }).first(),
  ).toHaveAttribute("href", /^https:\/\/(www\.)?tpex.org.tw\//);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
});
test("chart research panel leaves candles mounted and settings intact", async ({
  page,
}) => {
  await setup(page);
  await page.goto("./?page=chart&symbol=AAPL&tf=1D");
  await expect(page.getByTestId("active-symbol")).toHaveText("AAPL");
  await page.getByTestId("stock-tab-analysis").click();
  const volume = page.getByRole("region", { name: "價量", exact: true });
  await expect(volume.locator(":scope summary").filter({ hasText: "價量分析" })).toHaveCount(0);
  await expect(volume.getByText("上漲縮量比例", { exact: true })).toBeVisible();
  await expect(volume.locator(".stock-official-notices")).toHaveCount(0);
  await settleLayout(page);
  // The route scrolls with the page, not an inner volume card. Its last
  // card must remain reachable above the dock, even on a short phone.
  expect(await volume.evaluate((element) => getComputedStyle(element).overflowY)).toBe("visible");
  const end = volume.getByText("下跌縮量比例", { exact: true });
  await end.scrollIntoViewIfNeeded();
  await expect(end).toBeInViewport({ ratio: 1 });
  const volumeBounds = await end.evaluate((element) => ({
    bottom: element.getBoundingClientRect().bottom,
    navigation: document.querySelector(".site-tabbar")?.getBoundingClientRect(),
  }));
  if (volumeBounds.navigation && volumeBounds.navigation.height > 0)
    expect(volumeBounds.bottom).toBeLessThanOrEqual(volumeBounds.navigation.top);
  await page.getByTestId("stock-tab-notices").click();
  await expect(volume).not.toBeVisible();
  const menu = page.getByRole("region", { name: "公告", exact: true });
  await expect(menu.locator("summary").filter({ hasText: "價量分析" })).toHaveCount(0);
  await expect(menu.getByRole("heading", { name: "SEC 8-K 重大事件", exact: true })).toBeVisible();
  // The last filing (or the line saying there is none) stays reachable above the dock.
  const last = menu.locator(".research-empty, .research-timeline > li").last();
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeVisible();
  await settleLayout(page);
  const bounds = await last.evaluate((element) => ({
    bottom: element.getBoundingClientRect().bottom,
    navigation: document.querySelector(".site-tabbar")?.getBoundingClientRect(),
  }));
  if (bounds.navigation && bounds.navigation.height > 0) expect(bounds.bottom).toBeLessThanOrEqual(bounds.navigation.top);
  expect(await page.locator(".chart-host canvas").count()).toBeGreaterThan(0);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
});
test("missing research has a separate honest state", async ({ page }) => {
  await setup(page);
  await page.route("**/research/volume.json", (route) =>
    route.fulfill({ status: 503 }),
  );
  await page.goto("./?page=financials&symbol=AAPL");
  await expect(page.locator('.financials-page-body details.data-research > summary').filter({ hasText: '價量分析' })).toHaveCount(0);
  await page.getByTestId("stock-tab-analysis").click();
  await expect(
    page.getByRole("region", { name: "價量分析結果", exact: true }).getByText("資料來源暫時無法取得（HTTP 503）。"),
  ).toBeVisible();
});

test('price-volume provenance exposes the actual K-line date but not the cached publisher internals', async ({ page }, info) => {
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({ width: 600, height: 900 });
  await setup(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=volume');
  const volume = page.getByRole('region', { name: '價量', exact: true });
  const source = volume.getByTestId('volume-kline-source');
  await source.locator('summary').click();
  await expect(source.getByText('日 K：既有已收盤資料', { exact: false })).toBeVisible();
  await expect(source.locator('time')).toHaveAttribute('datetime', /^\d{4}-\d{2}-\d{2}$/);
  await expect(source.locator('time')).toHaveText(/^\d{4}\/\d{2}\/\d{2}$/);
  await expect(source.getByRole('link')).toHaveCount(0);
  await expect(source).not.toContainText(/OHLCV|cached completed|來源沒有提供|來源未提供/);
  if (info.project.name === 'desktop-chromium') {
    await source.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('pwa-atlas-b15-013-600.png') });
  }
});
