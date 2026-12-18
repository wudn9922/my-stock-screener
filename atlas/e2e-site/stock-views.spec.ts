import { readFileSync } from 'node:fs';
import { mockMarketLogin } from './account-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { researchFixtureBody } from './research-fixtures';
import { settleLayout } from './layout';
import { closeStockMenu, openStockMenu } from '../e2e/site-helpers';

const tabs = (page: Page) => page.locator('.ws-stock-controls').getByRole('navigation', { name: '個股頁面' });

async function fixtures(page: Page) {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', (route) => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    try {
      const body = researchFixtureBody(path);
      const requested = route.request().headers().range;
      if (requested === undefined)
        return route.fulfill({ contentType: 'application/json', body });
      const match = /^bytes=(\d+)-(\d+)$/.exec(requested);
      const start = Number(match?.[1]);
      const end = Number(match?.[2]);
      if (!match || start > end || end >= body.length)
        return route.fulfill({ status: 416, headers: { 'content-range': `bytes */${body.length}` } });
      return route.fulfill({
        status: 206,
        contentType: 'application/json',
        headers: { 'content-range': `bytes ${start}-${end}/${body.length}` },
        body: body.subarray(start, end + 1),
      });
    } catch {
      return route.fulfill({ status: 404 });
    }
  });
  await page.route('**/report/financials/*.json', (route) => route.fulfill({ contentType: 'application/json',
    body: readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8') }));
}

test('K線｜財務｜價量｜研究 switch views of one stock and keep the same chart', async ({ page }) => {
  await fixtures(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  // Phone/tablet: 建議均線 and 波動率 open from the header's 更多 (⋯) menu instead of sharing the tab row.
  const compact = await page.getByTestId('stock-more-toggle').isVisible();
  await expect(tabs(page).getByRole('button')).toHaveText(compact ? ['K線', '財務', '價量', '研究'] : ['K線', '財務', '價量', '研究', '建議均線', '波動率']);
  await expect(tabs(page).getByRole('button', { name: 'K線', exact: true })).toHaveAttribute('aria-current', 'page');
  // Volume analysis is a view; recommendations and volatility open from the shared header.
  await expect(page.getByTestId('volume-analysis-toggle')).toHaveCount(0);
  await openStockMenu(page);
  await expect(page.getByTestId('volatility-toggle')).toBeVisible();
  await closeStockMenu(page);
  await page.getByTestId('chart').evaluate((node) => { (window as unknown as { viewsChart: Element }).viewsChart = node; });

  await page.getByTestId('stock-tab-volume').click();
  const volume = page.getByRole('region', { name: '價量', exact: true });
  await expect(volume.getByText('上漲縮量比例', { exact: true })).toBeVisible();
  await expect(volume.getByTestId('ma-recommendation')).toHaveCount(0);
  const grid = volume.locator('.volume-ratios-grid');
  await expect(grid.locator(':scope > div')).toHaveCount(4);
  expect(await grid.evaluate(node => getComputedStyle(node).gridTemplateColumns.split(' ').length)).toBe(2);
  expect(await volume.evaluate(node => getComputedStyle(node).overflowY)).toBe('visible');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  await expect(page.getByRole('region', { name: '建議均線', exact: true })).toBeVisible();
  await expect(page.getByTestId('ma-recommendation')).toBeVisible();
  await page.getByTestId('ma-recommendation-toggle').click();
  await closeStockMenu(page);
  await expect(page.locator('.chart-toolbar')).toBeHidden();
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

  await page.getByTestId('stock-tab-research').click();
  const research = page.getByRole('region', { name: '研究', exact: true });
  await expect(research.locator('.stock-official-notices')).toContainText('SEC 8-K');
  await expect(volume).toBeHidden();

  await page.getByTestId('stock-tab-chart').click();
  await expect(page.getByTestId('chart')).toBeVisible();
  await expect(page.locator('.chart-toolbar')).toBeVisible();
  expect(await page.getByTestId('chart').evaluate((node) => (window as unknown as { viewsChart: Element }).viewsChart === node)).toBe(true);
  await expect(page.locator('.chart-host canvas').first()).toBeVisible();
});

test('財務 tabs open the chart page in the chosen view; opening another stock shows K線', async ({ page }) => {
  await fixtures(page);
  await page.goto('./?page=financials&symbol=AAPL&tf=1D');
  const financialTabs = page.locator('.fin-head').getByRole('navigation', { name: '個股頁面' });
  await expect(financialTabs.getByRole('button')).toHaveText(['K線', '財務', '價量', '研究']);
  const identity = page.locator('.fin-head-main');
  await expect(identity.getByRole('button', { name: '切換股票（目前 AAPL）' })).toBeVisible();
  await expect(identity.getByRole('button', { name: /^(加入清單：AAPL|已在清單中，管理 AAPL 的清單)$/ })).toBeVisible();
  await expect(identity.getByRole('button', { name: '分享個股連結' })).toBeVisible();
  await identity.getByRole('button', { name: '更多操作' }).click();
  await expect(identity.getByRole('button', { name: '開啟 K 線圖表' })).toBeVisible();
  await identity.getByRole('button', { name: '更多操作' }).click();
  await financialTabs.getByRole('button', { name: '價量', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  await expect(page.getByRole('region', { name: '價量', exact: true })).toBeVisible();
  await expect(page.getByTestId('stock-tab-volume')).toHaveAttribute('aria-current', 'page');

  await page.getByTestId('stock-tab-financials').click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'financials');
  await page.locator('.fin-head').getByRole('button', { name: 'K線', exact: true }).click();
  await expect(page.getByTestId('chart')).toBeVisible();
  await expect(page.getByTestId('stock-tab-chart')).toHaveAttribute('aria-current', 'page');

  await page.getByTestId('stock-tab-research').click();
  await expect(page.getByRole('region', { name: '研究', exact: true })).toBeVisible();
  // Opening another stock from search starts at its chart.
  await page.getByRole('button', { name: /^切換股票（目前/ }).click();
  const input = page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox', { name: '搜尋股票' });
  await input.fill('NVDA');
  await expect(page.locator('.search-results [role="option"]').first()).toBeVisible();
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.getByTestId('stock-tab-chart')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByTestId('chart')).toBeVisible();
});

test('an index has no stock views and keeps the full chart', async ({ page }) => {
  await fixtures(page);
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.getByTestId('stock-tab-volume')).toHaveCount(0);
  await expect(page.getByTestId('chart')).toBeVisible();
});

test('volume analysis can retry a rejected whole-market response without hiding the volume ratio', async ({ page }) => {
  await fixtures(page);
  let reads = 0;
  await page.route('**/my-stock-screener/report/research/volume/US.json*', route => {
    const body = researchFixtureBody('volume/US.json');
    const range = /^bytes=(\d+)-(\d+)$/.exec(route.request().headers().range ?? '')!;
    const start = Number(range[1]);
    const end = Number(range[2]);
    if (++reads <= 2) return route.fulfill({ status: 200, body: '', headers: { 'Content-Length': '0' } });
    return route.fulfill({ status: 206, contentType: 'application/json', body: body.subarray(start, end + 1),
      headers: { 'Content-Range': `bytes ${start}-${end}/${body.length}` } });
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await page.getByTestId('stock-tab-volume').click();
  const volume = page.getByRole('region', { name: '價量', exact: true });
  const analysis = volume.getByRole('region', { name: '價量分析結果' });
  await expect(analysis.getByRole('status')).toContainText('資料站未提供單檔股票讀取');
  await expect(volume.locator('.same-time-volume')).toBeVisible();
  await analysis.getByRole('button', { name: '重試' }).click();
  await expect(analysis.getByText('上漲縮量比例', { exact: true })).toBeVisible();
  await expect(volume.locator('.same-time-volume')).toBeVisible();
});

test('C4: a directly opened financials page has a regular quote and one row of stock actions', async ({ page }, info) => {
  const width = page.viewportSize()!.width;
  if (width === 390) await page.setViewportSize({ width, height: 844 });
  const symbol = '2330.TW';
  await page.clock.setFixedTime(new Date('2026-10-08T14:30:00+08:00'));
  await fixtures(page);
  await page.route('**/report/financials/2330.TW.json', route => route.fulfill({
    contentType: 'application/json', body: readFileSync(new URL('../tests/fixtures/financials/tsmc-twd.json', import.meta.url)),
  }));
  const payload = yahooChart(symbol, '1d');
  const raw = payload.chart.result[0]!;
  raw.meta.regularMarketTime = Date.parse('2026-10-08T13:30:00+08:00') / 1000;
  await page.route('**/functions/v1/market-chart?**', route => {
    const query = new URL(route.request().url()).searchParams;
    if (!query.get('quotes')?.split(',').includes(symbol)) return route.fallback();
    return route.fulfill({ json: { results: { [symbol]: payload }, errors: {} } });
  });
  await page.goto('./?page=financials&symbol=2330.TW');
  const actions = page.locator('.fin-stock-header .ws-header-actions');
  const more = actions.getByRole('button', { name: '更多操作' });
  const tools = page.locator('.fin-head-tools');
  const quality = tools.getByRole('button', { name: '歷史品質佳' });
  await expect(more).toBeVisible();
  await expect(quality).toBeVisible();
  await expect(tools.locator('.fin-other-queries')).toHaveCount(0);
  await settleLayout(page);
  const price = page.getByTestId('financials-header-quote');
  try {
    await expect(price.locator('strong')).toHaveText(raw.meta.regularMarketPrice.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
    await expect(price).toContainText('%');
    await expect(price.locator('small')).toContainText('10/08');
  } finally {
    const evidence = await page.screenshot({ path: info.outputPath('fin-header-' + width + '.png'), scale: 'css' });
    await info.attach('financials header at ' + width + 'px', { body: evidence, contentType: 'image/png' });
  }
  if (width === 390) {
    const head = await page.locator('.fin-head').boundingBox();
    const quote = await price.boundingBox();
    const tabs = await page.getByRole('navigation', { name: '個股頁面' }).boundingBox();
    expect(head!.height).toBeLessThanOrEqual(149);
    const lines = await quality.evaluate(button => {
      const label = Array.from(button.childNodes).find(node => node.nodeType === Node.TEXT_NODE && node.textContent?.trim());
      if (!label) return 0;
      const range = document.createRange();
      range.selectNodeContents(label);
      return new Set(Array.from(range.getClientRects(), rect => Math.round(rect.top))).size;
    });
    expect(lines).toBe(1);
    expect(quote!.y).toBeLessThan(tabs!.y + tabs!.height);
    expect(tabs!.x + tabs!.width).toBeLessThanOrEqual(quote!.x);
  }
  const [star, share, menu] = await Promise.all([
    actions.getByTestId('list-star').boundingBox(),
    actions.getByRole('button', { name: '分享個股連結' }).boundingBox(),
    more.boundingBox(),
  ]);
  if (!star || !share || !menu) throw new Error('Missing stock actions');
  expect(Math.max(star.y, share.y, menu.y) - Math.min(star.y, share.y, menu.y)).toBeLessThanOrEqual(1);
  expect(star.y).toBeGreaterThanOrEqual(0);
  expect(menu.x + menu.width).toBeLessThanOrEqual(width);
  await more.click();
  await expect(page.getByRole('button', { name: '開啟 K 線圖表' })).toBeVisible();
});
