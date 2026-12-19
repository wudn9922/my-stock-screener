import { settleLayout } from "./layout";
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite, buildReport } from "./mocks";
import { mockDeviceAccount, accountPreference, mockMarketLogin } from "./account-fixture";
import { createWatchlist, visitWatchlist } from "../src/watchlists/model";

test("welcome is visible before the app bundle and the normal launch opens watchlists", async ({
  page,
}) => {
  await mockSite(page);
  let release!: () => void;
  const waiting = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/assets/index-*.js", async (route) => {
    await waiting;
    await route.continue();
  });
  await page.goto("./", { waitUntil: "commit" });
  try {
    await expect(
      page.getByRole("main", { name: "Atlas 歡迎頁面" }),
    ).toBeVisible();
    await expect(page.getByRole("status")).toContainText("正在開啟 Atlas");
    expect(
      await page
        .locator("#atlas-welcome")
        .evaluate((element) => getComputedStyle(element).backgroundColor),
    ).toBe("rgb(11, 17, 32)");
  } finally {
    release();
  }
  await expect(page.locator(".site")).toHaveAttribute("data-page", "watchlist");
  await expect(page.locator("#atlas-welcome")).toHaveCount(0);
  // End the deliberate bundle interception before a second full navigation (WebKit).
  await page.waitForLoadState("load");
  await page.unroute("**/assets/index-*.js");
  await page.goto("./?page=markets&market=us");
  await expect(page.locator(".site")).toHaveAttribute("data-page", "markets");
});

test("failed console deep link keeps a route-neutral welcome and gives a reason and retry", async ({
  page,
}) => {
  await page.clock.install();
  await page.route("**/assets/index-*.js", (route) => route.abort("failed"));
  await page.goto("./?page=console", { waitUntil: "commit" });
  await expect(
    page.getByRole("main", { name: "Atlas 歡迎頁面" }),
  ).toBeVisible();
  const welcome = page.locator("#atlas-welcome");
  await expect(welcome.getByText("股市報告與技術圖表", { exact: true })).toBeVisible();
  await expect(welcome).not.toContainText("自選清單");
  await expect(page.locator("#atlas-boot-status")).toContainText(
    "應用程式檔案載入失敗",
  );
  await page.clock.fastForward(16000);
  await expect(page.locator("#atlas-boot-status")).toContainText("應用程式檔案載入失敗");
  await expect(
    page.getByRole("button", { name: "重新載入", exact: true }),
  ).toBeVisible();
});

test("compact home reserves at least 80% of main viewport for quotes; tickers lead and notes follow the content", async ({
  page,
}, testInfo) => {
  await mockDeviceAccount(page);
  const report = buildReport(40) as ReturnType<typeof buildReport> & {
    reportDate: string;
    groups: { key: string; items: { symbol: string; name: string }[] }[];
  };
  const group = report.groups.find((group) => group.key === "tw_all")!;
  const members = group.items
    .slice(0, 30)
    .map((item) => ({ symbol: item.symbol, name: item.name }));
  const list = visitWatchlist(
    createWatchlist({
      name: "密集自選",
      market: "TW",
      kind: "manual",
      group: "tw_all",
      filters: "",
      symbols: members.map((item) => item.symbol),
    }),
    members,
    report.reportDate,
  ).list;
  await page.addInitScript(
    ({ key, list }) =>
      localStorage.setItem(key, JSON.stringify({ version: 1, lists: [list] })),
    { key: accountPreference("atlas-saved-watchlists-v1"), list },
  );
  await mockSite(page, { report });
  await page.goto("./");
  const board = page.getByRole("region", { name: "自選行情" }),
    row = board.locator(".wb-row").first();
  await expect(row).toBeVisible();
  await expect(row.locator(".wb-name b")).toHaveText(
    members[0]!.symbol.replace(/\.TWO?$/, ""),
  );
  await expect(row.locator(".wb-name small")).toHaveText(members[0]!.name);
  await settleLayout(page);
  const geometry = await row.evaluate((element) => {
    const main = document.getElementById("main")!,
      list = document.querySelector(".wb-rows")!;
    const top = main.getBoundingClientRect().top,
      height = main.getBoundingClientRect().height;
    return {
      proportion: (top + height - list.getBoundingClientRect().top) / height,
      height: element.getBoundingClientRect().height,
      overflow: main.scrollWidth - main.clientWidth,
      ticker: parseFloat(
        getComputedStyle(element.querySelector(".wb-name b")!).fontSize,
      ),
      name: parseFloat(
        getComputedStyle(element.querySelector(".wb-name small")!).fontSize,
      ),
    };
  });
  expect(geometry.proportion).toBeGreaterThanOrEqual(0.8);
  expect(geometry.height).toBeGreaterThanOrEqual(43.5);
  expect(geometry.height).toBeLessThanOrEqual(await page.locator('.site-tabbar').isVisible() ? 89 : 52);
  expect(geometry.ticker).toBeGreaterThan(geometry.name);
  expect(geometry.overflow).toBe(0);
  for (const button of await board
    .locator(".wb-toolbar button, .wb-list-toolbar button, select")
    .filter({ visible: true })
    .all())
    expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  await page.screenshot({ path: testInfo.outputPath("compact-watchlist.png") });
  const footer = page.locator(".site-data-footer");
  await expect(footer).not.toContainText("設定選股條件、追蹤名單變化");
  await expect(board.locator(".wb-caption")).toContainText("清單：密集自選");
  await expect(page.getByText("這台裝置沒有可匯入的舊版資料。", { exact: true })).toHaveCount(0);
  await expect(footer.getByTestId('legacy-import-card')).toHaveCount(0);
  const footerBox = await footer.boundingBox();
  if (footerBox && footerBox.height) expect(footerBox.y).toBeGreaterThan((await row.boundingBox())!.y);
  await board.getByRole("button", { name: /^連續看全部股票圖表/ }).click();
  await expect(
    board.getByRole("button", { name: "返回行情清單", exact: true }),
  ).toBeVisible();
});

test("quote failures name a useful public cause without exposing the response body", async ({
  page,
}) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page, { failingSymbols: ["AAPL"] });
  await page.route("**/report/trending-stocks.json", (route) =>
    route.fulfill({
      json: {
        version: 1,
        source: "line",
        fetchedAt: "2026-11-03T10:00:00Z",
        sentAt: "2026-11-03T10:00:00Z",
        symbols: ["AAPL"],
      },
    }),
  );
  await page.goto("./");
  const row = page.locator(".wb-row").first();
  await expect(row).toContainText("載入失敗");
  await expect(row).toContainText("行情服務暫時無法使用");
  await expect(row).not.toContainText("upstream");
});

test('[b14-b] welcome no longer overlays a ready page', async ({ page }, testInfo) => {
  if (testInfo.project.name === 'mobile-chromium') await page.setViewportSize({ width: 600, height: 900 });
  await mockSite(page);
  await page.addInitScript(() => {
    const timings: { ready?: number; gone?: number } = {};
    Object.assign(window, { atlasBootTimings: timings });
    const observer = new MutationObserver(() => {
      const usable = document.querySelector('#root .site .wb-toolbar button');
      if (!usable) return;
      timings.ready ??= performance.now();
      if (!document.querySelector('#atlas-welcome')) {
        timings.gone ??= performance.now();
        observer.disconnect();
      }
    });
    observer.observe(document, { childList: true, subtree: true });
  });
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/assets/index-*.js', async route => { await waiting; await route.continue(); });
  await page.goto('./', { waitUntil: 'commit' });
  try {
    await expect(page.getByRole('main', { name: 'Atlas 歡迎頁面' })).toBeVisible();
  } finally {
    release();
  }
  await expect(page.getByRole('button', { name: 'LINE 熱門', exact: true })).toBeVisible();
  await expect(page.locator('#atlas-welcome')).toHaveCount(0);
  const timings = await page.evaluate(() =>
    (window as typeof window & { atlasBootTimings: { ready?: number; gone?: number } }).atlasBootTimings);
  expect(timings.ready).toBeDefined();
  expect(timings.gone).toBeDefined();
  expect(timings.gone! - timings.ready!).toBeLessThanOrEqual(500);
  const width = page.viewportSize()?.width;
  if (width === 600 || width === 1440)
    await page.screenshot({ scale: "css", path: testInfo.outputPath(`pwa-atlas-b14-b-036-${width}.png`) });
});

test('[b14-b] a missing startup helper cannot cover a successfully loaded app', async ({ page }) => {
  await mockSite(page);
  await page.route('**/atlas/startup.js', route => route.abort('failed'));
  await page.goto('./');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
  await expect(page.locator('#atlas-welcome')).not.toBeVisible();
  await page.getByRole('button', { name: '我的清單', exact: true }).click();
  await expect(page.getByRole('button', { name: '我的清單', exact: true })).toHaveAttribute('aria-pressed', 'true');
});

test('C16: the initial market route does not request unrelated settings and data chunks', async ({ page }, info) => {
  await mockSite(page);
  const scripts: string[] = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (path.includes('/assets/') && path.endsWith('.js')) scripts.push(path);
  });
  await page.goto('./?page=markets&market=tw');
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
  await expect(page.locator('.index-card').first()).toBeVisible();
  expect(scripts.some(path => /\/MarketsPage-/.test(path))).toBe(true);
  expect(scripts.filter(path => /\/(?:StorageAdminPanel|RatesView|rates|GrowthProvider|Inbox|LegacyImportCard)-/.test(path))).toEqual([]);
  await info.attach('market-route-lazy-chunks.json', {
    body: JSON.stringify(scripts, null, 2), contentType: 'application/json',
  });
});

test('C16: a failed first-use legacy chunk leaves navigation and same-route reload available', async ({ page }) => {
  await mockSite(page);
  let broken = true;
  let legacyRequests = 0;
  let reloadedLegacy = false;
  // A retry fetches the site's current graph; WebKit can retain failed module URLs.
  await page.route('**/assets/index-*.js', async route => {
    if (broken) { await route.continue(); return; }
    const response = await route.fetch();
    const body = (await response.text()).replace(/LegacyImportCard-[\w-]+\.js/g, match => match + '?c16=restored');
    await route.fulfill({ response, body });
  });
  await page.route(url => /\/assets\/LegacyImportCard-[\w-]+\.js$/.test(url.pathname), async route => {
    legacyRequests++;
    if (broken) {
      await route.fulfill({ status: 503, headers: { 'cache-control': 'no-store' }, body: 'temporary legacy bundle failure' });
      return;
    }
    reloadedLegacy ||= new URL(route.request().url()).searchParams.get('c16') === 'restored';
    await route.continue();
  });
  await page.goto('./?page=markets&market=tw');
  await expect(page.locator('.index-card').first()).toBeVisible();
  expect(legacyRequests).toBe(0);
  const nav = page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
  await nav.getByRole('button', { name: '我的', exact: true }).click();
  await expect.poll(() => legacyRequests).toBeGreaterThan(0);
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'console');
  const fallback = page.getByRole('alert').filter({ hasText: '舊版資料暫時無法開啟' });
  await expect(fallback).toBeVisible();
  await expect(nav.getByRole('button', { name: '市場', exact: true })).toBeVisible();
  const consoleUrl = page.url();
  broken = false;
  await fallback.getByRole('button', { name: '重新載入', exact: true }).click();
  await expect.poll(() => reloadedLegacy).toBe(true);
  await expect(page).toHaveURL(consoleUrl);
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'console');
  await expect(fallback).toHaveCount(0);
});

test('C16: compact storage status reports a failed first-use recheck without leaving the page', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockDeviceAccount(page);
  await mockSite(page);
  let requests = 0;
  await page.route('**/assets/legacyImport-*.js', async route => {
    requests++;
    await route.fulfill({ status: 503, headers: { 'cache-control': 'no-store' }, body: 'temporary recheck bundle failure' });
  });
  await page.goto('./?page=console&view=status');
  const button = page.getByTestId('legacy-import-reopen');
  await expect(button).toBeVisible();
  expect(requests).toBe(0);
  await button.click();
  await expect.poll(() => requests).toBeGreaterThan(0);
  const notice = page.getByRole('complementary', { name: '目前儲存權限' });
  const fallback = notice.getByRole('alert').filter({ hasText: '舊版資料功能載入失敗' });
  await expect(fallback.getByRole('button', { name: '重新載入', exact: true })).toBeVisible();
  await expect(page).toHaveURL(/page=console&view=status/);
  await expect(page.getByRole('button', { name: '返回我的', exact: true })).toBeVisible();
});
