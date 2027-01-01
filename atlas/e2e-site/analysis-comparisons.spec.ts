import { chooseDrawingTool } from '../e2e/drawing-picker-helper';
import { settleLayout } from './layout';
import { searchSymbol } from '../e2e/site-helpers';
import { readFileSync } from "node:fs";
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { buildReport, mockSite } from "./mocks";
import { researchFixtureBody } from "./research-fixtures";
import { accountPreference, mockDeviceAccount, mockMarketLogin } from "./account-fixture";

function snapshot(date: string, values: number[]) {
  return {
    version: 1,
    market: "TW",
    dataDate: date,
    capturedAt: date + "T09:57:37.273621+00:00",
    universe: {
      version: 1,
      fields: ["symbol", "name", "close", "volVsPrev", "asOf"],
      markets: {
        TW: {
          asOf: date,
          rows: ["2330.TW", "2317.TW", "1101.TW"].map((symbol, i) => [
            symbol,
            ["台積電", "鴻海", "台泥"][i],
            100,
            values[i],
            date,
          ]),
        },
      },
    },
    report: { version: 1, groups: [] },
    valuation: null,
    growth: null,
  };
}

test("relative strength compares shared dates, switches benchmark/period and preserves original chart", async ({
  page,
}) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  await page.goto("./?page=markets&market=tw");
  await searchSymbol(page, "2330.TW");
  await expect(page.getByTestId("ohlc-header")).toContainText("O ");
  await page.getByTestId("chart").evaluate((node) => {
    (window as unknown as { originalChart: Element }).originalChart = node;
  });
  await page.getByTestId("stock-tab-analysis").click();
  await page.getByTestId("stock-tab-research").click();
  const panel = page.getByRole("region", { name: "個股與大盤強弱比較" });
  const comparison = panel.getByTestId("relative-strength-result");
  await expect(comparison).toContainText(/台積電 [^·]+ · 加權指數 /);
  await expect(comparison).toContainText("大盤");
  await expect(comparison).not.toContainText("2330.TW");
  await expect(
    panel
      .getByRole("img", { name: "個股與大盤累積報酬比較" })
      .locator("canvas")
      .first(),
  ).toBeVisible();
  await panel.getByLabel("比較基準", { exact: true }).selectOption("^TWOII");
  await expect(comparison).toContainText("櫃買指數");
  await expect(comparison).not.toContainText("^TWOII");
  await panel.getByLabel("相對強弱期間").selectOption("21");
  await expect(panel).toContainText("21 個共同交易日");
  const shared = page.url();
  const url = new URL(shared);
  expect(Object.fromEntries(url.searchParams)).toEqual({
    page: "chart", symbol: "2330.TW", tf: "1D", view: "research", benchmark: "^TWOII", sessions: "21",
  });
  expect(
    await page.evaluate(
      () => document.scrollingElement!.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
  await page.getByTestId("stock-tab-chart").click();
  expect(
    await page
      .getByTestId("chart")
      .evaluate(
        (node) =>
          (window as unknown as { originalChart: Element }).originalChart ===
          node,
      ),
  ).toBe(true);
  const researchRestored = async () => {
    await expect(page.getByTestId("stock-tab-research")).toHaveAttribute("aria-current", "page");
    await expect(panel.getByLabel("比較基準", { exact: true })).toHaveValue("^TWOII");
    await expect(panel.getByLabel("相對強弱期間")).toHaveValue("21");
    await expect(panel.getByTestId("relative-strength-result")).toContainText("櫃買指數");
    await expect(panel).toContainText("21 個共同交易日");
  };
  await page.getByTestId("stock-tab-analysis").click();
  await page.getByTestId("stock-tab-research").click();
  await researchRestored();
  await page.goBack();
  await expect(page).toHaveURL(/page=markets&market=tw/);
  await expect(page.getByRole("tablist", { name: "市場", exact: true })).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(shared);
  await researchRestored();
  await page.goto(shared);
  await researchRestored();
  await page.reload();
  await researchRestored();
  // A shared URL has no preceding dropdown change. Hiding it must not reset/fetch the default benchmark.
  await page.getByTestId("stock-tab-chart").click();
  const hiddenPanel = page.locator('section[aria-label="個股與大盤強弱比較"]');
  await expect(hiddenPanel).toBeHidden();
  await expect(hiddenPanel.locator('select[aria-label="比較基準"]')).toHaveValue("^TWOII");
  await expect(hiddenPanel.locator('select[aria-label="相對強弱期間"]')).toHaveValue("21");
});

test("a half-drawn trend line survives a research round trip on the same stock", async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto("./?page=chart&symbol=2330.TW&tf=1D");
  await expect(page.getByTestId("ohlc-header")).toContainText("O ");
  await chooseDrawingTool(page, "趨勢線");
  const anchor = async (x: number, y: number) => {
    const chart = page.getByTestId("chart");
    await chart.scrollIntoViewIfNeeded();
    await settleLayout(page);
    const box = (await chart.boundingBox())!;
    const px = box.x + box.width * x, py = box.y + box.height * y;
    await page.mouse.move(px, py);
    await page.mouse.down();
    await page.mouse.move(px + 8, py + 5, { steps: 6 });
    await page.mouse.up();
  };
  const selection = page.getByRole("toolbar", { name: "所選畫線操作" });
  await anchor(.32, .42);
  await expect(selection).toBeHidden();
  await page.getByTestId("stock-tab-analysis").click();
  await page.getByTestId("stock-tab-research").click();
  await expect(page.getByTestId("stock-tab-research")).toHaveAttribute("aria-current", "page");
  await page.getByTestId("stock-tab-chart").click();
  await anchor(.66, .60);
  // If the first anchor was cancelled on tab change this gesture would only start a new line.
  await expect(selection).toBeVisible();
});

test("custom comparison requests only a verified symbol and preserves market RS", async ({ page }) => {
  await mockMarketLogin(page);
  const requested = await mockSite(page, { universe: {
    fields: ["symbol", "name", "rsRank", "asOf"],
    markets: { US: { scope: "full", asOf: "2026-10-28", benchmark: "SPY", rows: [["AAPL", "Apple", 76, "2026-10-28"]] } },
  } });
  await page.goto("./?page=chart&symbol=AAPL&tf=1D");
  await expect(page.getByTestId("ohlc-header")).toContainText("O ");
  await page.getByTestId("stock-tab-analysis").click();
  await page.getByTestId("stock-tab-research").click();
  const panel = page.getByRole("region", { name: "個股與大盤強弱比較" });
  const result = panel.getByTestId("relative-strength-result");
  const rank = panel.getByTestId("stock-rs");
  const benchmark = panel.getByLabel("比較基準", { exact: true });
  await expect(result).toContainText("標普 500 ETF");
  await expect(result).toContainText("Apple");
  await expect(rank).toContainText("76");
  await benchmark.selectOption({ label: "自訂股票／ETF" });
  const input = panel.getByLabel("比較股票代號");
  const taiwanPrefetch = requested.filter(symbol => symbol === "2330.TW").length;
  await input.fill("2330.TW");
  await panel.getByRole("button", { name: "套用比較" }).click();
  await expect(panel.getByRole("alert")).toContainText("只能比較同市場、同幣別");
  expect(requested.filter(symbol => symbol === "2330.TW")).toHaveLength(taiwanPrefetch);
  await input.fill("NOTLISTED");
  await input.press("Enter");
  await expect(panel.getByRole("status")).toContainText("無法確認這兩檔的美股掛牌");
  expect(requested).not.toContain("NOTLISTED");
  await input.fill(" qqq ");
  expect(requested).not.toContain("QQQ");
  await input.press("Enter");
  await expect(result).toContainText("QQQ");
  await expect(panel.getByRole("img", { name: /Apple.* 與 QQQ 累積報酬比較/ })).toBeVisible();
  await expect(rank).toContainText("76");
  await expect(rank).toContainText("基準 標普 500 ETF");
  await benchmark.selectOption("SPY");
  await expect(result).toContainText("標普 500 ETF");
  await benchmark.selectOption({ label: "自訂股票／ETF" });
  await expect(result).toContainText("QQQ");
  expect(requested.filter(symbol => symbol === "QQQ")).toHaveLength(1);
});

test("stale US scan days are labelled instead of presenting four zero counts", async ({ page }) => {
  await mockSite(page);
  const days = ["2026-12-09", "2026-12-10", "2026-12-11"];
  await page.route("**/report/screener-history/index.json", (route) =>
    route.fulfill({ json: { version: 1, markets: { TW: [], US: days },
      groupDates: { US: { "2026-12-09": { us_all: "2026-12-08" } } } } }));
  await page.route("**/report/screener-history/US-*.json", (route) => {
    const day = route.request().url().includes("2026-12-11") ? 2 : 1;
    const asOf = days[day - 1];
    return route.fulfill({ json: {
      version: 1, market: "US", dataDate: days[day], capturedAt: days[day] + "T15:00:00Z",
      universe: { version: 1, fields: ["symbol", "close", "asOf"],
        markets: { US: { asOf: days[day], rows: [["AVGO", 100, days[day]]] } } },
      report: { version: 1, groups: [{ key: "us_all", market: "US", kind: "scan",
        items: [{ symbol: "AVGO", close: 100, asOf }] }] },
    } });
  });
  await page.goto("./?page=screener&group=us_all");
  const changes = page.locator(".screener-changes");
  await changes.locator("summary").first().click();
  await expect(changes).toContainText("比較日的美股名單仍是 2026-12-10 的資料，無法比較");
  await expect(changes.getByLabel("名單比較日").locator("option")).toHaveText(["2026-12-09（所選群組仍為 12/08；有當日行情快照）", "2026-12-10（所選群組仍為 12/09；有當日行情快照）", "2026-12-11（所選群組仍為 12/10；有當日行情快照）"]);
  await expect(changes.getByRole("group", { name: "名單變化類別" })).toHaveCount(0);
});

test("historical screener uses the same condition for entries, retained and exits", async ({
  page,
}) => {
  await mockSite(page, { report: buildReport(20) });
  await page.route("**/report/universe.json", (route) =>
    route.fulfill({ json: snapshot("2026-10-28", [2, 2, 1]).universe }),
  );
  await page.route("**/report/screener-history/index.json", (route) =>
    route.fulfill({
      json: {
        version: 1,
        markets: { TW: ["2026-10-27", "2026-10-28"], US: [] },
      },
    }),
  );
  await page.route("**/report/screener-history/TW-*.json", (route) =>
    route.fulfill({
      json: route.request().url().includes("2026-10-27")
        ? snapshot("2026-10-27", [1, 2, 2])
        : snapshot("2026-10-28", [2, 2, 1]),
    }),
  );
  await page.goto("./?page=screener&group=universe-tw&f=vr:1.5");
  const daily = page.getByRole("button", { name: /新進入 1 檔、離開 1 檔/ });
  expect(await daily.innerText()).toMatch(/10\/28\s+新進入/);
  await expect(daily).toHaveAttribute("aria-expanded", "false");
  await expect(daily).toHaveAttribute("aria-controls", /.+/);
  if (page.viewportSize()!.width < 1100) {
    const list = page.locator('.screener-list');
    await expect.poll(async () => {
      const [results, button] = await Promise.all([list.boundingBox(), daily.boundingBox()]);
      return results && button ? button.y - results.y - results.height : Infinity;
    }).toBeLessThanOrEqual(45);
  }
  await expect(daily).not.toContainText(/\d新進入/);
  await expect(daily.locator('.up, .down')).toHaveCount(0);
  await expect(daily).toHaveText('10/28 新進入 1 檔、離開 1 檔');
  // Also check generated content: innerText/accessible names cannot see CSS-drawn +/− strokes.
  const changeStyles = await daily.locator('.delta-entered, .delta-left').evaluateAll(nodes => nodes.map(node => ({
    color: getComputedStyle(node).color, before: getComputedStyle(node, '::before').content,
    after: getComputedStyle(node, '::after').content,
  })));
  expect(changeStyles).toHaveLength(2);
  expect(changeStyles[0]!.color).not.toEqual(changeStyles[1]!.color);
  for (const style of changeStyles) {
    expect(['none', 'normal']).toContain(style.before);
    expect(['none', 'normal']).toContain(style.after);
  }
  expect(await daily.evaluate(el => Number.parseFloat(getComputedStyle(el).borderTopWidth))).toBeGreaterThan(0);
  await page.getByRole("button", { name: "查看 2330 名單原因" }).click();
  const why = page.getByRole("dialog", { name: /2330.*名單原因/ });
  await expect(why).toContainText(/10\/27 未通過：量比.*10\/28 通過/);
  await why.getByRole("button", { name: "關閉" }).click();
  await daily.click();
  await expect(daily).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator(".screener-changes")).toContainText("快照保存於 2026/10/27 17:57／2026/10/28 17:57（台北）");
  await page.getByText("只差一項 · 比較日 1 檔").click();
  await expect(page.locator(".screener-near li")).toContainText("1101.TW");
  await expect(page.locator(".screener-near li")).toContainText("未通過：量比 ≥1.5");
  await daily.click();
  await expect(daily).toHaveAttribute("aria-expanded", "false");
  await page
    .locator("summary")
    .filter({ hasText: /^選股結果變化$/ })
    .click();
  const changes = page.locator("details").filter({
    has: page.locator("summary").filter({ hasText: /^選股結果變化$/ }),
  });
  await expect(
    changes.getByRole("button", { name: "新進入 1", exact: true }),
  ).toBeVisible();
  await expect(changes).toContainText("台積電");
  await expect(changes).toContainText(/10\/27 未通過：量比.*10\/28 通過/);
  await changes
    .getByRole("button", { name: "持續符合 1", exact: true })
    .click();
  await expect(changes).toContainText("鴻海");
  await changes.getByRole("button", { name: "已離開 1", exact: true }).click();
  await expect(changes).toContainText("台泥");
  await changes.getByLabel("名單基準日").selectOption("2026-10-28");
  await expect(changes.getByRole("alert")).toContainText("比較日必須晚於");
  expect(
    await page.evaluate(
      () => document.scrollingElement!.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
});

test("historical comparison explains missing history without breaking current screener", async ({
  page,
}) => {
  await mockSite(page, { report: buildReport(20) });
  await page.route("**/report/screener-history/index.json", (route) =>
    route.fulfill({ status: 404 }),
  );
  await page.goto("./?page=screener&group=tw_all");
  await page
    .locator("summary")
    .filter({ hasText: /^選股結果變化$/ })
    .click();
  await expect(page.getByRole("alert")).toContainText("保存至少兩個交易日");
  await expect(page.locator(".screener-row").first()).toBeVisible();
});

test("historical fixed MAs reject a new price basis instead of manufacturing an exit", async ({
  page,
}) => {
  await mockDeviceAccount(page);
  await page.addInitScript(
    ({ key }) =>
      localStorage.setItem(
        key,
        JSON.stringify({
          version: 1,
          nextId: 2,
          groups: [],
          stocks: [
            {
              id: 1,
              ticker: "2330.TW",
              group_id: "ungrouped",
              ma1: 29,
              ma2: 34,
              ma3: 73,
              ma4: 0,
            },
          ],
        }),
      ),
    { key: accountPreference("atlas-parameter-workspace-v1") },
  );
  await mockSite(page, { report: buildReport(20) });
  await page.route("**/report/universe.json", (route) =>
    route.fulfill({ json: snapshot("2026-10-08", [2, 2, 1]).universe }),
  );
  await page.route("**/report/screener-history/index.json", (route) =>
    route.fulfill({
      json: {
        version: 1,
        markets: { TW: ["2026-10-07", "2026-10-08"], US: [] },
      },
    }),
  );
  await page.route("**/report/screener-history/TW-*.json", (route) =>
    route.fulfill({
      json: route.request().url().includes("2026-10-07")
        ? snapshot("2026-10-07", [1, 2, 2])
        : snapshot("2026-10-08", [2, 2, 1]),
    }),
  );
  await page.goto("./?page=screener&group=universe-tw&f=ema20:-5:5");
  await page
    .locator("summary")
    .filter({ hasText: /^選股結果變化$/ })
    .click();
  const changes = page.locator(".screener-changes");
  await expect(changes).toContainText("固定均線缺少與快照同價格口徑的歷史資料");
  await expect(
    changes.getByRole("group", { name: "名單變化類別" }),
  ).toHaveCount(0);
});

test("industry comparison switches shared windows and metrics; missing volume stays unknown", async ({
  page,
}) => {
  await mockSite(page);
  await page.route("**/report/themes.json", (route) =>
    route.fulfill({
      json: JSON.parse(
        readFileSync(
          new URL("../src/report/fixtures/themes.sample.json", import.meta.url),
          "utf8",
        ),
      ),
    }),
  );
  const row = (name: string, ret: number, volume: number | null) => ({
    name,
    returnPct: ret,
    volumeRatio: volume,
    count: 10,
    validCount: 9,
    upShare: 70,
    volumeCount: volume === null ? 0 : 8,
    pairedCount: 8,
    previousReturnPct: 2,
    momentumChange: ret - 2,
    rank: 1,
  });
  const period = {
    startDate: "2026-09-28",
    endDate: "2026-10-28",
    volumePreviousStart: "2026-08-28",
    rows: [row("Technology", 10, 1.2), row("Finance", 5, null)],
  };
  await page.route("**/report/industry-rotation.json", (route) =>
    route.fulfill({
      json: {
        version: 1,
        generatedAt: "2026-10-28T10:00:00Z",
        markets: {
          US: {
            asOf: "2026-10-28",
            scope: "full",
            periods: {
              d1: { ...period, rows: [row("Technology", 1, 0.8)] },
              w1: period,
              m1: period,
              m3: period,
            },
          },
        },
      },
    }),
  );
  await page.goto("./?page=themes");
  await page
    .locator("summary")
    .filter({ hasText: /^產業輪動比較$/ })
    .click();
  const rows = page.getByRole("list", { name: "產業輪動比較結果" });
  await expect(rows).toContainText("科技 Technology");
  await expect(rows).toContainText("成交量比 —");
  await page
    .getByLabel("產業比較排序", { exact: true })
    .selectOption("volumeRatio");
  await expect(rows.locator("li").first()).toContainText("Technology");
  await page.getByLabel("產業比較期間", { exact: true }).selectOption("d1");
  await expect(rows).toContainText("成交量比 0.80 倍");
  await expect(rows.locator("li")).toHaveCount(1);
  expect(
    await page.evaluate(
      () => document.scrollingElement!.scrollWidth - innerWidth,
    ),
  ).toBeLessThanOrEqual(0);
});

test("public signal outcomes show mature horizons and suppress small-sample returns", async ({ page }, testInfo) => {
  await mockSite(page, { report: buildReport(20) });
  const h = (mature: number, winRate: number | null) => ({
    mature, pending: 30 - mature, mean: mature ? 2 : null, median: mature ? 1 : null,
    winRate, benchmarkMean: mature ? 0.5 : null, insufficient: mature < 20,
  });
  const pending = (count: number, symbols: string[]) => ({ count, symbols, reasons: count ? { archiveAdjustmentBlocked: symbols.length } : {} });
  const window = { samples: 30, horizons: { '1': h(25, 60), '5': h(10, 99), '20': h(0, null) }, mfe: null, mae: null };
  await page.route("**/report/signal-outcomes.json", route => route.fulfill({ json: {
    version: 1, generatedAt: "2026-11-27T12:00:00Z", minSample: 20,
    markets: { TW: { observedThrough: "2026-11-27", asOf: "2026-11-27", benchmark: "^TWII",
      missingDailyScanDates: ["2026-11-18"],
      signals: { "ambush-v2": { startDate: "2026-11-27", lastSignalDate: "2026-11-27", capturedSessions: 1,
        pendingVerification: pending(5, ["1101.TW", "2330.TW"]),
        windows: { '1': { ...window, pendingVerification: pending(0, []) },
          '3': { ...window, pendingVerification: pending(2, ["2330.TW"]) },
          '6': { ...window, pendingVerification: pending(5, ["1101.TW", "2330.TW"]) } } },
        "daily-scan-v1": { startDate: "2026-08-01", lastSignalDate: "2026-11-25", capturedSessions: 12,
          pendingVerification: pending(6, ["2317.TW"]), windows: {
            '1': { ...window, coverage: { firstDate: '2026-11-03', lastDate: '2026-11-25', sessions: 4 } },
            '3': { ...window, coverage: { firstDate: '2026-09-04', lastDate: '2026-11-25', sessions: 8 } },
            '6': window } },
        "ambush-v1": { startDate: "2026-11-16", lastSignalDate: "2026-11-26", capturedSessions: 9,
        windows: { '1': { ...window, pendingVerification: pending(0, []) }, '3': window, '6': window } } } } }
  } }));
  await page.goto("./?page=screener&group=tw_all");
  await page.getByText("訊號事後表現", { exact: true }).click();
  const card = page.locator(".signal-outcomes");
  const comparison = card.getByRole("table", { name: /訊號與同期大盤/ });
  await expect(comparison.locator("tbody tr")).toHaveCount(9);
  await expect(comparison.locator("tbody tr").first().locator("th,td")).toHaveText(["潛伏 v2", "T+1", "25", "2.0%", "0.5%"]);
  await expect(comparison.locator("tbody tr").last().locator("th,td")).toHaveText(["每日掃描", "T+20", /0\s*樣本不足/, "—", "—"]);
  await expect(comparison.getByRole('rowheader', { name: '潛伏 v1' })).toHaveCount(3);
  const legacy = card.getByRole('region', { name: '全市場潛伏 v1（歷史條件）' });
  const active = card.getByRole('region', { name: '全市場潛伏 v2（流動性門檻）' });
  const oldScan = card.getByRole('region', { name: '每日公開掃描清單' });
  await expect(card).toContainText('台股每日掃描缺漏日期：2026-11-18');
  await expect(card.getByText("近 1 月沒有待查證訊號的群組：潛伏 v2、潛伏 v1。", { exact: true })).toHaveCount(1);
  await expect(active.getByRole("note", { name: "近 1 月待查證訊號" })).toHaveCount(0);
  await expect(oldScan.getByRole("note", { name: "近 6 月待查證訊號（舊版資料）" })).toContainText("舊版資料未分列近 1 月；近 6 月有 6 筆");
  await expect(legacy.getByRole("note")).toHaveCount(0);
  await expect(legacy).toContainText("近 1 月：2026-11-16 至 2026-11-26 · 9 個已記錄交易日");
  await expect(active).toContainText("近 1 月：2026-11-27 至 2026-11-27 · 1 個已記錄交易日");
  await expect(oldScan).toContainText("近 1 月：2026-11-03 至 2026-11-25 · 4 個已記錄交易日");
  await expect(active.getByLabel("T+1", { exact: true })).toContainText("60.0%");
  await expect(active.getByLabel("T+5", { exact: true }).locator("dd")).toHaveText(["—", "—", "—"]);
  await expect(active).toContainText("20 日內平均最大漲幅");
  await expect(active).toContainText("20 日內平均最大跌幅");
  await expect(active.getByLabel("T+5", { exact: true })).toContainText("樣本不足");
  await expect(card).not.toContainText("99.0%");
  await expect(active.getByLabel("T+20", { exact: true })).toContainText("尚未成熟 30");
  await card.getByRole("button", { name: "近 3 月" }).click();
  await expect(card.getByRole("button", { name: "近 3 月" })).toHaveAttribute("aria-pressed", "true");
  await expect(comparison).toHaveAccessibleName(/近 3 月/);
  await expect(oldScan).toContainText('近 3 月：2026-09-04 至 2026-11-25 · 8 個已記錄交易日');
  await expect(active.getByRole("note", { name: "近 3 月待查證訊號" })).toContainText("2 筆訊號待查證，暫不計入：封存調整待確認 1 檔（2330.TW）");
  await expect(oldScan.getByRole("note")).toContainText("舊版資料未分列近 3 月");
  await card.getByRole("button", { name: "近 6 月" }).click();
  await expect(oldScan).toContainText("近 6 月：2026-08-01 至 2026-11-25 · 12 個已記錄交易日");
  await expect(active.getByRole("note", { name: "近 6 月待查證訊號" })).toContainText("5 筆訊號待查證，暫不計入：封存調整待確認 2 檔（1101.TW、2330.TW）");
  await expect(oldScan.getByRole("note", { name: "近 6 月待查證訊號" })).toContainText("近 6 月有 6 筆");
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (testInfo.project.name === "iphone-webkit") {
    expect(page.viewportSize()?.width).toBe(390);
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath("signal-outcomes-390.png") });
  }
});

test('pending verification separates signal counts from truncated symbols and identifies the missing market dates', async ({ page }) => {
  const report = buildReport(20);
  const group = (report.groups as { key: string; market: string }[]).find(g => g.market === 'US')!;
  await mockSite(page, { report });
  const horizon = { mature: 0, pending: 0, mean: null, median: null, winRate: null, benchmarkMean: null, insufficient: true };
  const symbols = Array.from({ length: 30 }, (_, i) => `S${i}`);
  const window = { samples: 0, horizons: { '1': horizon, '5': horizon, '20': horizon }, mfe: null, mae: null,
    pendingVerification: { count: 194, symbols, reasons: { archiveAdjustmentBlocked: 87 } } };
  await page.route('**/report/signal-outcomes.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-12T12:00:00Z', minSample: 20,
    markets: { US: { observedThrough: '2026-12-11', asOf: '2026-12-11', benchmark: '^GSPC',
      missingDailyScanDates: ['2026-12-11'],
      signals: { 'ambush-v1': { startDate: '2026-11-27', lastSignalDate: '2026-12-11', capturedSessions: 10,
        windows: { '1': window, '3': window, '6': window } } } } }
  } }));
  await page.goto(`./?page=screener&group=${group.key}`);
  await page.getByText('訊號事後表現', { exact: true }).click();
  const card = page.locator('.signal-outcomes');
  await expect(card).toContainText('美股每日掃描缺漏日期：2026-12-11');
  await expect(card.getByRole('note')).toContainText('194 筆訊號待查證，暫不計入：封存調整待確認 87 檔');
  await expect(card.getByRole('note')).toContainText('S29 等 87 檔');
});

test("US daily latent preset uses same-day volume, preserves reload and old turnover links", async ({ page }) => {
  const report = buildReport(20);
  const group = (report.groups as { key: string; items: unknown[]; scanRule?: string; scanRuleAsOf?: string }[])
    .find(g => g.key === 'us_all')!;
  group.scanRule = 'daily-scan-v2';
  group.scanRuleAsOf = String(report.reportDate);
  group.items = [499_999, 500_000, null, 2_000_000].map((volume, i) => ({
    symbol: ['THIN', 'EXACT', 'UNKNOWN', 'DOWN'][i], name: '測試', status: 'matched', close: 100, changePct: 1,
    maList: [20], maValues: { 20: 100 }, asOf: report.reportDate, volume,
    metrics: { ma: { 20: 0 }, ma20Slope5: i === 3 ? -1 : 1, rsRank: 95-i,
      turnover20: [900_000, 1_000_000, null, 20_000_000][i], volumeAvg20: 9_000_000 },
  }));
  await mockSite(page, { report });
  await page.goto(`./?page=screener&group=${group.key}`);
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  const quick = sheet.getByRole('region', { name: '快速組合' });
  await expect(quick).toContainText('最新已收盤日 K 成交量至少 50 萬股');
  await quick.getByRole('button', { name: '潛伏', exact: true }).click();
  expect(new URL(page.url()).searchParams.get('f')).toBe('tr:slope,near20;dayvol:500000');
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('EXACT');
  await page.reload();
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('EXACT');
  // Existing saved average-turnover links continue to apply their original rule.
  await page.goto(`./?page=screener&group=${group.key}&f=tr:slope,near20;amt:1000000`);
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('EXACT');
  // No same-session volume is an unverified source, not a true empty result.
  for (const row of group.items as { volume: number | null }[]) row.volume = null;
  await page.goto(`./?page=screener&group=${group.key}&f=tr:slope,near20;dayvol:500000`);
  await expect(page.locator('.result-count')).toContainText('沒有同一資料日的完整日 K 成交量');
  await expect(page.getByRole('button', { name: '存成自選清單', exact: true })).toBeDisabled();
  await expect(page.locator('.screener-row')).toHaveCount(0);
});

test('OTC research defaults to TPEx but keeps an explicit TAIEX choice and trading-date range', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.goto('./?page=chart&symbol=6488.TWO&tf=1D&view=research');
  const panel = page.getByRole('region', { name: '個股與大盤強弱比較' });
  const benchmark = panel.getByLabel('比較基準', { exact: true });
  await expect(benchmark).toHaveValue('^TWOII');
  await expect(panel.getByTestId('relative-strength-result')).toContainText('櫃買指數');
  await expect(panel.getByTestId('research-return-range')).toHaveText(/起點 \d{4}\/\d{2}\/\d{2} · 至 \d{4}\/\d{2}\/\d{2}/);
  await benchmark.selectOption('^TWII');
  await expect(benchmark).toHaveValue('^TWII');
  await expect(panel.getByTestId('relative-strength-result')).toContainText('加權指數');
  await expect(page).toHaveURL(url => url.searchParams.get('benchmark') === '^TWII');
  await page.reload();
  await expect(benchmark).toHaveValue('^TWII');
});

for (const [name, route, ready] of [
  ['個股', '?page=chart&symbol=2330.TW&tf=1D', '.stock-tabs'],
  ['財務', '?page=financials&symbol=2330.TW', '.financials-page'],
  ['原物料', '?page=world&view=commodities', '.asset-list-row'],
  ['題材', '?page=themes', '.themes-grid'],
  ['資料狀態', '?page=console&view=status', '.data-status-source'],
  ['自選', '?page=watchlist', '.watchlist-board'],
]) {
  test(`main text excludes decorative runs: ${name} (Batch 13D #111)`, async ({ page }) => {
    await mockSite(page, { fundamentals: true });
    if (name === '題材') await page.route('**/report/themes.json', route => route.fulfill({
      json: JSON.parse(readFileSync(new URL('../src/report/fixtures/themes.sample.json', import.meta.url), 'utf8')),
    }));
    if (name === '原物料') await page.route('**/report/research/**', route => {
      const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
      return route.fulfill({ contentType: 'application/json', body: researchFixtureBody(path) });
    });
    if (name === '資料狀態') await page.route('**/report/data-status.json', route => route.fulfill({ json: {
      version: 1, generatedAt: '2026-12-15T06:08:00Z', workflows: [],
      sources: [{ id: 'tw', name: '全市場台股', market: 'TW', dataDate: '2026-12-15',
        generatedAt: '2026-12-15T06:08:00Z', expectedDate: '2026-12-15', lagTradingDays: 0, status: 'ok',
        reason: '收盤快照已更新' }],
    } }));
    await page.goto('./' + route);
    const main = page.locator('#main');
    await expect(main.locator(ready).filter({ visible: true }).first()).toBeVisible();
    // Browser text, not DOM textContent or a sanitised copy.
    expect(await main.innerText()).not.toMatch(/›\s*›|＋\s*＋/);
  });
}

test('native disclosure keeps its accessible name and keyboard behavior (Batch 13D #111–112)', async ({ page }) => {
  await mockSite(page);
  await page.route('**/report/upcoming-events.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-15T06:08:00Z',
    coverage: { earnings: 0, alerts: 0, dividends: 0, cashDividends: 0 }, events: [], moves: {},
  } }));
  await page.goto('./?page=watchlist');
  const events = page.locator('details.upcoming-events');
  const summary = events.locator(':scope > summary');
  await expect(summary).toBeVisible();
  await expect(summary).toHaveAccessibleName('未來 14 天事件');
  const icon = await summary.evaluate(el => {
    const pseudo = getComputedStyle(el, '::after');
    return [pseudo.content, pseudo.transform];
  });
  expect(icon[0]).toBe('""');
  await summary.focus();
  await page.keyboard.press('Enter');
  await expect(events).toHaveJSProperty('open', true);
  await expect.poll(() => summary.evaluate(el => getComputedStyle(el, '::after').transform)).not.toBe(icon[1]);
  await page.keyboard.press('Enter');
  await expect(events).toHaveJSProperty('open', false);
});

test("batch17 SC4 identifies stable lists without hiding the comparison details", async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-29T20:00:00+08:00'));
  await mockSite(page, { report: buildReport(20) });
  await page.route("**/report/universe.json", route =>
    route.fulfill({ json: snapshot("2026-10-28", [2, 2, 1]).universe }));
  await page.route("**/report/screener-history/index.json", route =>
    route.fulfill({ json: { version: 1, markets: { TW: ["2026-10-27", "2026-10-28"], US: [] } } }));
  await page.route("**/report/screener-history/TW-*.json", route =>
    route.fulfill({ json: snapshot(route.request().url().includes("2026-10-27") ? "2026-10-27" : "2026-10-28", [2, 2, 1]) }));
  await page.goto("./?page=screener&group=universe-tw&f=vr:1.5");
  const stable = page.getByRole("button", { name: "10/28 名單無變化", exact: true });
  await expect(stable).toBeVisible();
  await expect(stable).toHaveAttribute("aria-expanded", "false");
  await stable.click();
  await expect(stable).toHaveAttribute("aria-expanded", "true");
  const retained = page.locator(".screener-changes").getByRole("button", { name: "持續符合 2", exact: true });
  await retained.click();
  await expect(page.locator(".screener-changes")).toContainText("鴻海");
});
