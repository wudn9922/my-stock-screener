import { test } from '../e2e-support/test';
import { readFileSync } from 'node:fs';
import { expect, type Page } from '@playwright/test';
import { researchFixtureBody } from './research-fixtures';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from "./mocks";
import { openStockMenu, closeStockMenu } from '../e2e/site-helpers';

// The digest is collapsed by default; open it before reading its contents.
const openNews = (page: Page) => page.getByRole('region', { name: '華爾街新聞' }).getByRole('button', { name: /^華爾街新聞/ }).click();

const at = Date.parse("2026-11-03T16:02:00Z") / 1000;

test("ANT and Claude find the IPO record, open details and never open a fictitious stock chart", async ({
  page,
}) => {
  await mockSite(page);
  await page.route("**/report/ipo-watch.json", (route) =>
    route.fulfill({ status: 404, body: "missing" }),
  );
  await page.goto("./");
  // The initial welcome shell has neither search control. Wait for the app before choosing the entry.
  const topbar = page.locator(".site-topbar");
  const mobileSearch = topbar.getByRole("button", { name: "搜尋股票", exact: true });
  const desktopSearch = topbar.getByRole("combobox", { name: "搜尋股票", exact: true });
  await expect(mobileSearch.or(desktopSearch)).toBeVisible();
  let input = desktopSearch;
  if (await mobileSearch.isVisible()) {
    await mobileSearch.click();
    input = page.getByRole("dialog", { name: "搜尋股票", exact: true })
      .getByRole("combobox", { name: "搜尋股票", exact: true });
  }
  await input.fill("ANT");
  await page.getByRole("option", { name: /ANT.*Anthropic.*IPO/ }).click();
  const details = page.getByRole("region", { name: "IPO 公司資料" });
  await expect(details).toContainText("尚未公布");
  await expect(details).toContainText("申請上市");
  await expect(details.getByRole("link", { name: /官方申報/ })).toHaveAttribute(
    "href",
    /www.sec.gov/,
  );
  await expect(page.locator(".site")).toHaveAttribute("data-page", "watchlist");
  await details.getByRole("button", { name: "返回搜尋" }).click();
  await input.fill("Claude");
  await expect(
    page.getByRole("option", { name: /ANT.*Anthropic/ }),
  ).toBeVisible();
});

test("stock volume view compares completed 5m sessions, while extended quotes keep regular close separate", async ({
  page,
}) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  // The published calendar confirms both source dates are consecutive sessions.
  await page.route("**/report/market-calendar.json", route => route.fulfill({
    contentType: "application/json", body: readFileSync(new URL("../tests/fixtures/market-calendar.json", import.meta.url)),
  }));
  // The retained AAPL research observation predates the mocked intraday feed.
  await page.route("**/report/research/volume.json", route =>
    route.fulfill({ contentType: "application/json", body: researchFixtureBody("volume.json") }));
  await page.route("**/report/research/volume/US.json", route => {
    const range = /^bytes=(\d+)-(\d+)$/.exec(route.request().headers().range ?? "");
    if (!range) throw new Error("Expected a single-stock volume range");
    return route.fulfill({ status: 206, contentType: "application/json",
      body: researchFixtureBody("volume/US.json").subarray(Number(range[1]), Number(range[2]) + 1) });
  });
  await page.addInitScript((now) => {
    Date.now = () => now;
  }, at * 1000);
  await page.route(
    "https://edge.test/functions/v1/market-chart**",
    async (route) => {
      const url = new URL(route.request().url());
      if (url.searchParams.has("quotes"))
        return route.fulfill({
          json: { version: 1, quotes: [], errors: [], fetchedAt: at },
        });
      const symbol = url.searchParams.get("symbol") ?? "AAPL",
        interval = url.searchParams.get("interval") ?? "1d";
      const raw = yahooChart(symbol, interval);
      if (interval === "5m") {
        const times = [
          ...Array.from(
            { length: 78 },
            (_, i) => Date.parse("2026-11-02T14:30Z") / 1000 + i * 300,
          ),
          ...Array.from(
            { length: 19 },
            (_, i) => Date.parse("2026-11-03T14:30Z") / 1000 + i * 300,
          ),
        ];
        const result = raw.chart.result[0]!;
        result.timestamp = times;
        const start = times[78]!;
        Object.assign(result.meta, { regularMarketTime: times.at(-1)!,
          currentTradingPeriod:{regular:{start,end:start + 390 * 60}} });
        result.indicators.quote = [
          {
            open: times.map(() => 100),
            high: times.map(() => 100),
            low: times.map(() => 100),
            close: times.map(() => 100),
            volume: times.map((_, i) => (i < 78 ? 100 : 200)),
          },
        ];
      }
      return route.fulfill({ json: raw });
    },
  );
  await page.route("**/report/extended-quotes/AAPL.json", (route) =>
    route.fulfill({
      json: {
        version: 1,
        symbol: "AAPL",
        checkedAt: "2026-11-03T14:00Z",
        source: "Nasdaq 公開快照（非即時）",
        pre: { status: "ok", price: 123.45, asOf: "2026-11-03T14:20:00Z" },
        post: {
          status: "unavailable",
          price: null,
          asOf: null,
          reason: "來源未提供此時段成交報價",
        },
      },
    }),
  );
  await page.goto("./?page=chart&symbol=AAPL");
  await expect(page.getByTestId("active-symbol")).toHaveText("AAPL");
  await expect(page.getByTestId("header-quote").locator("b")).not.toHaveText(
    "—",
  );
  const regular = await page.getByTestId("header-quote").innerText();
  await page.getByTestId("extended-quotes-toggle").click();
  const quotes = page.getByRole("region", { name: "盤前盤後報價" });
  await expect(quotes).toContainText("123.45 USD");
  await expect(quotes).toContainText("非即時");
  await expect(quotes).toContainText("來源未提供此時段成交報價");
  expect(await page.getByTestId("header-quote").innerText()).toBe(regular);
  await page.getByTestId("extended-quotes-toggle").click();
  await page.getByRole("button", { name: "價量", exact: true }).click();
  const volume = page.getByRole("region", { name: "盤中收盤成交量" });
  await expect(volume).toContainText("基準日同期量比2.00×");
  await expect(volume).toContainText("2026/11/03 · 累計至 11:00（紐約）");
  await expect(volume).toContainText("基準日2026/11/02");
  await expect(volume).toContainText("歷史不足 15 日");
  const daily = page.getByRole("region", { name: "異常量", exact: true }).locator("dd");
  await expect(daily.getByText("日 K 資料日 2026-10-21")).toBeVisible();
});

test("missing extended coverage and missing intraday history explain the cause", async ({
  page,
}) => {
  // A Saturday: a stale daily close is never an estimate for this closed date.
  await page.clock.setFixedTime(new Date("2026-12-12T16:00:00Z"));
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  await page.route("https://edge.test/functions/v1/market-chart**", (route) =>
    new URL(route.request().url()).searchParams.get("interval") === "5m"
      ? route.fulfill({ status: 503, json: { error: "upstream" } })
      : route.fallback(),
  );
  await page.route("**/report/extended-quotes/NVDA.json", (route) =>
    route.fulfill({ status: 404, body: "missing" }),
  );
  await page.goto("./?page=chart&symbol=NVDA");
  await expect(page.getByTestId("active-symbol")).toHaveText("NVDA");
  await expect(page.getByTestId("ohlc-header")).toContainText("O ");
  await expect(page.locator(".chart-loading")).toHaveCount(0);
  await openStockMenu(page);
  await page.getByTestId("source-info-toggle").click();
  await expect(
    page.getByRole("region", { name: "行情資料說明" }),
  ).toContainText("此股票尚未收錄延長時段快照");
  await expect(
    page
      .getByRole("region", { name: "行情資料說明" })
      .getByRole("link", { name: "查看官方盤前頁面" }),
  ).toHaveAttribute("href", /nasdaq.com.*nvda\/pre-market/);
  await page.getByTestId("source-info-toggle").click();
  await closeStockMenu(page);
  await page.getByRole("button", { name: "價量", exact: true }).click();
  await expect(
    page.getByRole("region", { name: "盤中收盤成交量" }),
  ).toContainText("收盤量暫不估算");
});

test.describe('IPO timestamps on devices outside Taiwan', () => {
  test.use({ timezoneId: 'UTC' });
  test('fast Enter on ANT opens filing details while the public IPO update is still pending', async ({ page }) => {
    await mockSite(page);
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/report/ipo-watch.json', async route => { await pending; await route.fulfill({ status: 404, body: 'missing' }).catch(() => undefined); });
    await page.goto('./');
    try {
      await page.locator('.site').waitFor();
      if (await page.locator('.site-tabbar').isVisible()) await page.getByRole('button', { name: '搜尋股票', exact: true }).click();
      await page.getByRole('combobox', { name: '搜尋股票', exact: true }).fill('ANT');
      await page.getByRole('combobox', { name: '搜尋股票', exact: true }).press('Enter');
      await expect(page.getByRole('region', { name: 'IPO 公司資料' })).toContainText('Anthropic');
      await expect(page.getByRole('region', { name: 'IPO 公司資料' })).toContainText('核對時間 2026/11/04 16:42');
      await expect(page.locator('.site')).toHaveAttribute('data-page', 'watchlist');
    } finally { release(); }
  });
});

const newsFixture = (text: string) => ({
  version: 1,
  latest: { generatedAt: '2026-12-03T00:00:00Z', text, screenshots: [] },
  history: [{ generatedAt: '2026-12-02T00:00:00Z', text: '前日新聞', screenshots: [] }],
});

// Keep these regressions in a spec explicitly included by atlas-review.yml.
test('news digest retries 503 in place and shows the next 200 only after loading completes', async ({ page }) => {
  await mockSite(page);
  let requests = 0;
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/report/news-digest.json', async route => {
    requests += 1;
    if (requests === 1) return route.fulfill({ status: 503, body: 'temporary unavailable' });
    await pending;
    return route.fulfill({ json: newsFixture('重試成功的新聞') }).catch(() => undefined);
  });
  const card = page.getByRole('region', { name: '華爾街新聞' });
  const retry = card.getByRole('button', { name: '重新載入新聞', exact: true });
  try {
    await page.goto('./?page=markets&market=us');
    await openNews(page);
    await expect(card.getByRole('alert')).toHaveText('新聞載入失敗，請稍後重試。');
    await expect(retry).toBeVisible();
    await expect(card.getByText('目前沒有新聞報告。', { exact: true })).toHaveCount(0);
    expect(requests).toBe(1);
    await page.locator('html').evaluate(el => el.setAttribute('data-news-retry-document', 'original'));
    await retry.click();
    await expect(card.getByRole('status')).toHaveText('正在載入新聞…');
    await expect(card.getByRole('alert')).toHaveCount(0);
    await expect(retry).toHaveCount(0);
    await expect.poll(() => requests).toBe(2);
  } finally {
    release();
  }
  await expect(card.getByText('重試成功的新聞', { exact: true })).toBeVisible();
  await expect(card.getByRole('alert')).toHaveCount(0);
  await expect(card.getByRole('status')).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  await expect(page.locator('html')).toHaveAttribute('data-news-retry-document', 'original');
  await card.getByLabel('歷史新聞').selectOption('2026-12-02T00:00:00Z');
  await expect(card.getByText('前日新聞', { exact: true })).toBeVisible();
  expect(requests).toBe(2);
});

test('news digest keeps repeated failures retryable and distinguishes a valid empty 200', async ({ page }) => {
  await mockSite(page);
  let requests = 0;
  await page.route('**/report/news-digest.json', route => {
    requests += 1;
    return requests <= 2
      ? route.fulfill({ status: 503, body: 'temporary unavailable' })
      : route.fulfill({ json: { version: 1, latest: null, history: [] } });
  });
  await page.goto('./?page=markets&market=us');
  await openNews(page);
  const card = page.getByRole('region', { name: '華爾街新聞' });
  const retry = card.getByRole('button', { name: '重新載入新聞', exact: true });
  await expect(card.getByRole('alert')).toHaveText('新聞載入失敗，請稍後重試。');
  expect(requests).toBe(1);
  await retry.click();
  await expect.poll(() => requests).toBe(2);
  await expect(card.getByRole('alert')).toHaveText('新聞載入失敗，請稍後重試。');
  await expect(retry).toBeVisible();
  await retry.click();
  await expect(card.getByRole('status')).toHaveText('目前沒有新聞報告。');
  await expect(card.getByRole('alert')).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  await expect(card.getByLabel('歷史新聞')).toHaveCount(0);
  expect(requests).toBe(3);
});

test('news digest aborts on leaving the market and ignores a late response after returning', async ({ page }) => {
  await mockSite(page);
  // Simulate a transport that still completes its first fetch after abort.
  // The original signal is observed; only the test transport ignores it.
  await page.addInitScript(() => {
    const nativeFetch = window.fetch.bind(window);
    let first = true;
    window.fetch = async (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      if (!first || !url.endsWith('/report/news-digest.json')) return nativeFetch(input, init);
      first = false;
      init?.signal?.addEventListener('abort', () => {
        document.documentElement.setAttribute('data-old-news-aborted', 'yes');
      }, { once: true });
      const response = await nativeFetch(input, { ...init, signal: null });
      const json = response.json.bind(response);
      response.json = async () => {
        const body: unknown = await json();
        document.documentElement.setAttribute('data-old-news-read', 'yes');
        return body;
      };
      return response;
    };
  });
  let requests = 0;
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/report/news-digest.json', async route => {
    requests += 1;
    if (requests === 1) {
      await pending;
      return route.fulfill({ json: newsFixture('過期請求的新聞') }).catch(() => undefined);
    }
    return route.fulfill({ json: newsFixture('新請求的新聞') });
  });
  const card = page.getByRole('region', { name: '華爾街新聞' });
  try {
    await page.goto('./?page=markets&market=us');
    await openNews(page);
    await expect(card.getByRole('status')).toHaveText('正在載入新聞…');
    await expect.poll(() => requests).toBe(1);
    await page.getByRole('tab', { name: '台灣', exact: true }).click();
    await expect(card).toHaveCount(0);
    await expect(page.locator('html')).toHaveAttribute('data-old-news-aborted', 'yes');
    await page.getByRole('tab', { name: '美國', exact: true }).click();
    await openNews(page);
    await expect(card.getByText('新請求的新聞', { exact: true })).toBeVisible();
    expect(requests).toBe(2);
  } finally {
    release();
  }
  await expect(page.locator('html')).toHaveAttribute('data-old-news-read', 'yes');
  await expect(card.getByText('新請求的新聞', { exact: true })).toBeVisible();
  await expect(card.getByText('過期請求的新聞', { exact: true })).toHaveCount(0);
  await expect(card.getByRole('alert')).toHaveCount(0);
  expect(requests).toBe(2);
});

const screenshotFixture = (source: string, file: string) => ({
  source, file, snapshot: '2026-12-02T23:40:00Z', sentAt: '2026-12-03T00:00:00Z',
});
const screenshotDigest = {
  version: 1,
  latest: { generatedAt: '2026-12-03T00:00:00Z', text: '有內容的新聞正文', screenshots: [
    screenshotFixture('WSJ', 'broken-fixture.jpg'), screenshotFixture('FT', 'good-fixture.jpg'),
  ] },
  history: [{ generatedAt: '2026-12-02T00:00:00Z', text: '歷史新聞正文',
    screenshots: [screenshotFixture('WSJ', 'archive-fixture.jpg')] }],
};
// A real 32 × 24 JPEG; neither a remote image nor an SVG disguised as a JPG.
const screenshotJpeg = Buffer.from('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAAYACADASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAP/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCIC0kAAAAAAP/Z', 'base64');

test('news screenshot 404 is isolated from the digest, healthy image and historical report', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-03T00:40:00Z'));
  await mockSite(page);
  let digestRequests = 0;
  let badRequests = 0;
  await page.route('**/report/news-digest.json', route => {
    digestRequests += 1;
    return route.fulfill({ json: screenshotDigest });
  });
  await page.route('**/news/*.jpg', route => {
    if (route.request().url().endsWith('/broken-fixture.jpg')) {
      badRequests += 1;
      return route.fulfill({ status: 404, body: 'not found' });
    }
    return route.fulfill({ contentType: 'image/jpeg', body: screenshotJpeg });
  });
  await page.goto('./?page=markets&market=us');
  await openNews(page);
  const card = page.getByRole('region', { name: '華爾街新聞' });
  await expect(card.getByText('有內容的新聞正文', { exact: true })).toBeVisible();
  const healthy = card.getByRole('button', { name: 'FT 放大截圖', exact: true });
  await healthy.scrollIntoViewIfNeeded();
  await expect.poll(() => healthy.locator('img').evaluate(el => (el as HTMLImageElement).naturalWidth)).toBe(32);
  const broken = card.getByRole('button', { name: 'WSJ 截圖載入失敗，查看截圖', exact: true });
  await expect(broken.getByText('截圖載入失敗', { exact: true })).toBeVisible();
  await expect(broken.locator('img')).toHaveCount(0);
  expect(badRequests).toBeGreaterThanOrEqual(1);
  await expect(card.getByRole('alert')).toHaveCount(0);
  await expect(card.getByText('目前沒有新聞報告。', { exact: true })).toHaveCount(0);
  await expect(card.getByRole('button', { name: '重新載入新聞', exact: true })).toHaveCount(0);
  await broken.click();
  const badViewer = page.getByRole('dialog', { name: 'WSJ 新聞截圖', exact: true });
  await expect(badViewer.getByRole('status')).toContainText('WSJ 截圖載入失敗');
  await expect(badViewer.locator('img')).toHaveCount(0);
  await expect(badViewer.getByRole('button', { name: '放大', exact: true })).toBeDisabled();
  await badViewer.getByRole('button', { name: '關閉', exact: true }).click();
  await expect(badViewer).toHaveCount(0);
  await healthy.click();
  const goodViewer = page.getByRole('dialog', { name: 'FT 新聞截圖', exact: true });
  await expect.poll(() => goodViewer.locator('img').evaluate(el => (el as HTMLImageElement).naturalWidth)).toBe(32);
  await expect(goodViewer.getByRole('status')).toHaveCount(0);
  await expect(goodViewer.getByText('100%', { exact: true })).toBeVisible();
  await goodViewer.getByRole('button', { name: '放大', exact: true }).click();
  await expect(goodViewer.getByText('150%', { exact: true })).toBeVisible();
  await goodViewer.getByRole('button', { name: '重設', exact: true }).click();
  await expect(goodViewer.getByText('100%', { exact: true })).toBeVisible();
  await goodViewer.getByRole('button', { name: '關閉', exact: true }).click();
  await expect(goodViewer).toHaveCount(0);
  await broken.click();
  await expect(badViewer.getByRole('status')).toContainText('截圖載入失敗');
  await badViewer.getByRole('button', { name: '關閉', exact: true }).click();
  await expect(badViewer).toHaveCount(0);
  // Same source, different report/file must start with fresh image state.
  await card.getByLabel('歷史新聞').selectOption('2026-12-02T00:00:00Z');
  await expect(card.getByText('歷史新聞正文', { exact: true })).toBeVisible();
  const archive = card.getByRole('button', { name: 'WSJ 放大截圖', exact: true });
  await archive.scrollIntoViewIfNeeded();
  await expect.poll(() => archive.locator('img').evaluate(el => (el as HTMLImageElement).naturalWidth)).toBe(32);
  await expect(card.getByText('截圖載入失敗', { exact: true })).toHaveCount(0);
  await card.getByLabel('歷史新聞').selectOption('2026-12-03T00:00:00Z');
  await healthy.scrollIntoViewIfNeeded();
  await expect(broken).toBeVisible();
  await expect(card.getByText('有內容的新聞正文', { exact: true })).toBeVisible();
  expect(digestRequests).toBe(1);
});

test('closing a pending screenshot keeps a late 404 out of the next viewer', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-03T00:40:00Z'));
  await mockSite(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let badRequests = 0;
  await page.route('**/report/news-digest.json', route => route.fulfill({ json: screenshotDigest }));
  await page.route('**/news/*.jpg', async route => {
    if (route.request().url().endsWith('/broken-fixture.jpg')) {
      badRequests += 1;
      await pending;
      return route.fulfill({ status: 404, body: 'not found' }).catch(() => undefined);
    }
    return route.fulfill({ contentType: 'image/jpeg', body: screenshotJpeg });
  });
  const card = page.getByRole('region', { name: '華爾街新聞' });
  const badViewer = page.getByRole('dialog', { name: 'WSJ 新聞截圖', exact: true });
  const goodViewer = page.getByRole('dialog', { name: 'FT 新聞截圖', exact: true });
  try {
    await page.goto('./?page=markets&market=us', { waitUntil: 'domcontentloaded' });
    await openNews(page);
    const pendingButton = card.getByRole('button', { name: 'WSJ 放大截圖', exact: true });
    await pendingButton.scrollIntoViewIfNeeded();
    await expect.poll(() => badRequests).toBeGreaterThanOrEqual(1);
    await pendingButton.click();
    await expect(badViewer).toBeVisible();
    await badViewer.getByRole('button', { name: '關閉', exact: true }).click();
    await expect(badViewer).toHaveCount(0);
    await card.getByRole('button', { name: 'FT 放大截圖', exact: true }).click();
    await expect.poll(() => goodViewer.locator('img').evaluate(el => (el as HTMLImageElement).naturalWidth)).toBe(32);
  } finally {
    release();
  }
  await expect(page.locator('.news-digest-card .news-thumbnail-error')).toHaveCount(1);
  await expect(goodViewer.getByRole('status')).toHaveCount(0);
  await expect(goodViewer.getByText('100%', { exact: true })).toBeVisible();
  await expect(goodViewer.locator('img')).toBeVisible();
  await goodViewer.getByRole('button', { name: '關閉', exact: true }).click();
  await expect(goodViewer).toHaveCount(0);
  await expect(card.getByText('有內容的新聞正文', { exact: true })).toBeVisible();
});

test('market tabs follow keyboard focus, change the active panel and leave one tab stop', async ({ page }) => {
  await mockSite(page);
  await page.goto('./?page=markets&market=tw');
  const tabs = page.getByRole('tablist', { name: '市場' });
  const active = tabs.getByRole('tab', { selected: true });

  async function expectMarket(name: string, market: string) {
    await expect(active).toHaveAccessibleName(name);
    await expect(active).toBeFocused();
    await expect(tabs.locator('[role="tab"][tabindex="0"]')).toHaveCount(1);
    await expect(active).toHaveAttribute('tabindex', '0');
    await expect(page.getByRole('tabpanel', { name })).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`[?&]market=${market}(?:&|$)`));
  }

  await active.focus();
  await page.keyboard.press('ArrowRight');
  await expectMarket('日本', 'jp');
  await page.keyboard.press('ArrowLeft');
  await expectMarket('台灣', 'tw');
  await page.keyboard.press('ArrowLeft');
  await expectMarket('美國', 'us');
  await page.keyboard.press('ArrowRight');
  await expectMarket('台灣', 'tw');
  await page.keyboard.press('End');
  await expectMarket('美國', 'us');
  await page.keyboard.press('Home');
  await expectMarket('台灣', 'tw');
  await page.keyboard.press('Tab');
  await expect(tabs.locator(':focus')).toHaveCount(0);
  await tabs.getByRole('tab', { name: '韓國' }).click();
  await expect(page.getByRole('tabpanel', { name: '韓國' })).toBeVisible();
  await expect(page).toHaveURL(/market=kr/);
});

test('DAX uses the source-reported European session and index currency', async ({ page }) => {
  const start = Date.parse('2026-12-07T08:00:00Z') / 1000;
  const end = Date.parse('2026-12-07T16:30:00Z') / 1000;
  await page.clock.install({ time: new Date('2026-12-07T09:00:27Z') });
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('quotes') || params.get('symbol') !== '^GDAXI') return route.fallback();
    return route.fulfill({ json: { chart: { result: [{
      meta: { symbol: '^GDAXI', currency: 'EUR', exchangeTimezoneName: 'Europe/Berlin',
        regularMarketTime: start + 45 * 60, regularMarketPrice: 25783.28, dataGranularity: '1d',
        currentTradingPeriod: { regular: { start, end } } },
      timestamp: [start - 3 * 86400, start],
      indicators: { quote: [{ open: [25890, 25800], high: [25933, 25815], low: [25870, 25760],
        close: [25917.05, 25783.28], volume: [0, 0] }] },
    }] } } });
  });
  await page.goto('./?page=chart&symbol=%5EGDAXI&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('C 25,783.28');
  await expect(page.getByTestId('live-time').filter({ visible: true })).toContainText('盤中（延遲）');
  await expect(page.getByTestId('live-time').filter({ visible: true })).toContainText('12/07 16:45 台北');
  const more = page.getByTestId('stock-more-toggle');
  if (await more.isVisible()) await more.click();
  await page.getByTestId('source-info-toggle').filter({ visible: true }).click();
  const details = page.getByRole('region', { name: '行情資料說明' });
  await expect(details).toContainText('指數點（EUR）');
  await expect(details).not.toContainText('USD');
});

test('Taiwan benchmark quote headers use points while Taiwan equities keep TWD', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  for (const [symbol, unit] of [['^TWII', '指數點'], ['^TWOII', '指數點'], ['2330.TW', 'TWD']]) {
    await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=1D`);
    await expect(page.getByTestId('ohlc-header')).toContainText('C ');
    const header = page.getByTestId('header-quote').filter({ visible: true });
    await expect(header).toContainText(unit);
    await expect(header).not.toContainText(unit === 'TWD' ? '指數點' : 'TWD');
  }
});

test('mainland stock deep links explain the unsupported market without loading another chart', async ({ page }) => {
  await mockSite(page);
  const stockRequests: string[] = [];
  page.on('request', request => {
    if (/market-chart|financials\/(?:600519|000001)/.test(decodeURIComponent(request.url()))) stockRequests.push(request.url());
  });
  for (const [view, symbol] of [['chart', '600519.SS'], ['financials', '000001.SZ']]) {
    await page.goto(`./?page=${view}&symbol=${symbol}`);
    await expect(page.getByText(`${symbol}：不支援陸股個股；世界指數仍可查看。`)).toBeVisible();
    await expect(page.locator('.chart-page-layout')).toHaveCount(0);
  }
  expect(stockRequests).toEqual([]);
  await page.getByRole('button', { name: '查看世界指數' }).click();
  await expect(page).toHaveURL(/page=world&view=indices/);
});

test('unpublished text shows the existing public screenshots and retries to a full digest', async ({page}) => {
  await mockSite(page);
  let checks = 0, indices = 0;
  await page.route('**/report/news-digest.json', r => ++checks === 1 ? r.fulfill({status:404,body:'missing'}) :
    r.fulfill({json:{version:1,latest:{generatedAt:'2026-12-11T09:40:00Z',text:'已發布摘要',screenshots:[]},history:[]}}));
  await page.route('**/news/state.json', r => {
    indices++;
    return r.fulfill({json:{version:1,sources:{
      WSJ:{file:'docs/news/wsj-20261211-448253833c59.jpg',sentAt:'2026-12-11T09:29:38Z',snapshot:'2026-12-11T04:39:13Z'},
      "Barron's":{file:'docs/news/barrons-20261208-1b954817c785.jpg',sentAt:'2026-12-08T09:30:54Z',snapshot:'2026-12-07T04:58:12Z'}
    }}});
  });
  await page.route('**/news/*.jpg', r => r.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"></svg>'}));
  await page.clock.setFixedTime(new Date('2026-12-11T09:40:00Z'));
  await page.goto('./?page=markets&market=us');
  await openNews(page);
  const card = page.getByRole('region',{name:'華爾街新聞'});
  await expect(card.getByRole('status')).toContainText('文字摘要尚未發布');
  await expect(card.locator('figure').filter({hasText:"Barron's"})).toHaveCount(0);
  await expect(card.getByRole('list', { name: '暫無可用的新聞截圖' }).getByText(/Barron's.*超過 36 小時/)).toBeVisible();
  await expect(card.locator('figure').filter({hasText:'WSJ'})).toBeVisible();
  await card.getByRole('button',{name:'WSJ 放大截圖'}).click();
  const viewer = page.getByRole('dialog',{name:'WSJ 新聞截圖'});
  await expect(viewer).toBeVisible();
  await viewer.getByRole('button',{name:'關閉',exact:true}).click();
  await card.getByRole('button',{name:'重新載入新聞'}).click();
  await expect(card.getByText('已發布摘要',{exact:true})).toBeVisible();
  await expect(card.locator('figure')).toHaveCount(0);
  expect(indices).toBe(1);
});

test('news digest 503 still opens public screenshots and retries without claiming the text is unpublished', async ({page}) => {
  await page.clock.setFixedTime(new Date('2026-12-11T09:40:00Z'));
  await mockSite(page);
  let requests = 0, indices = 0;
  await page.route('**/report/news-digest.json', r => ++requests === 1 ? r.fulfill({status:503,body:'unavailable'}) :
    r.fulfill({json:newsFixture('恢復的文字摘要')}));
  await page.route('**/news/state.json', r => {
    indices++;
    return r.fulfill({json:{version:1,sources:{
      WSJ:{file:'docs/news/wsj-20261211-448253833c59.jpg',sentAt:'2026-12-11T09:29:38Z',snapshot:'2026-12-11T04:39:13Z'}
    }}});
  });
  await page.route('**/news/*.jpg', r => r.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"></svg>'}));
  await page.goto('./?page=markets&market=us');
  await openNews(page);
  const card = page.getByRole('region',{name:'華爾街新聞'});
  await expect(card.getByRole('alert')).toContainText('摘要載入失敗');
  await expect(card).not.toContainText('尚未發布');
  await card.getByRole('button',{name:'WSJ 放大截圖'}).click();
  const viewer = page.getByRole('dialog',{name:'WSJ 新聞截圖'});
  await expect.poll(() => viewer.locator('img').evaluate(el => (el as HTMLImageElement).naturalWidth)).toBe(32);
  await viewer.getByRole('button',{name:'關閉',exact:true}).click();
  await card.getByRole('button',{name:'重新載入新聞'}).click();
  await expect(card.getByText('恢復的文字摘要',{exact:true})).toBeVisible();
  await expect(card.getByRole('alert')).toHaveCount(0);
  await expect(card.locator('figure')).toHaveCount(0);
  expect(indices).toBe(1);
});

test('missing public index is distinct from a valid empty digest; broken index is retryable', async ({page}) => {
  await mockSite(page);
  await page.route('**/report/news-digest.json', r => r.fulfill({status:404,body:'missing'}));
  let attempts = 0;
  await page.route('**/news/state.json', r => r.fulfill({status:++attempts === 1 ? 503 : 404,body:'unavailable'}));
  await page.goto('./?page=markets&market=us');
  await openNews(page);
  const card = page.getByRole('region',{name:'華爾街新聞'});
  await expect(card.getByRole('alert')).toContainText('新聞載入失敗');
  await card.getByRole('button',{name:'重新載入新聞'}).click();
  await expect(card.getByRole('status')).toHaveText('文字摘要尚未發布，目前沒有可用的公開截圖。');
  await expect(card.locator('img')).toHaveCount(0);
});

test('[b14-b] blank search shows recent IPO rather than a popularity rank', async ({ page }) => {
  await mockSite(page);
  await page.goto('./');
  const top = page.locator('.site-topbar');
  const mobile = top.getByRole('button', { name: '搜尋股票', exact: true });
  let input = top.getByRole('combobox', { name: '搜尋股票', exact: true });
  await expect(mobile.or(input)).toBeVisible();
  if (await mobile.isVisible()) {
    await mobile.click();
    input = page.getByRole('dialog', { name: '搜尋股票', exact: true }).getByRole('combobox');
  }
  await input.click();
  await expect(page.getByText('近期 IPO', { exact: true })).toBeVisible();
  await expect(page.getByText(/熱門 IPO/)).toHaveCount(0);
});
