import { resultScroller } from './layout';
import { mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, directory, mockSite } from './mocks';

async function isPhone(page: Page) {
  return page.locator('.site-tabbar').isVisible();
}
async function openSearch(page: Page) {
  // A signed-in launch renders the shell after LINE login; decide phone/desktop once it is there.
  await page.locator('.site').waitFor();
  if (await isPhone(page)) {
    {
      const topSearch = page.locator('.site-topbar').getByRole('button', { name: '搜尋股票', exact: true });
      if (await topSearch.isVisible()) await topSearch.click();
      else await page.getByRole('button', { name: /^切換股票（目前/ }).click();
    }
    return page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox', { name: '搜尋股票' });
  }
  const input = page.locator('.site-topbar').getByRole('combobox', { name: '搜尋股票' });
  await input.click();
  return input;
}
async function chartReady(page: Page) {
  await expect(page.locator('.chart-loading')).toHaveCount(0, { timeout: 20000 });
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
}

test('lands on 大盤 / 台灣 with report cards, LINE summary and mini charts', async ({ page }) => {
  await mockMarketLogin(page); // mini charts / quotes come from market-chart, which needs a LINE login
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockSite(page);
  await page.goto('./?page=markets&market=tw');
  await expect(page.getByRole('tab', { name: /台灣/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.index-card')).toHaveCount(2);
  await expect(page.locator('.index-card').first()).toContainText('台灣加權指數');
  await expect(page.locator('.mini-chart[data-status="ready"]').first()).toBeVisible();
  const line = page.getByRole('region', { name: /LINE 摘要/ });
  await expect(line.locator('.line-status')).toHaveCount(2);
  await expect(line).toContainText('多頭趨勢中的空頭走勢');
  await expect(page.locator('.page-sub')).toContainText('報告日 2026/10/05');
  // No horizontal page overflow.
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.getByRole('tab', { name: /美國/ }).click();
  await expect(page).toHaveURL(/page=markets&market=us/);
  await expect(page.locator('.index-card')).toHaveCount(5);
  await page.goBack();
  await expect(page).not.toHaveURL(/market=us/);
  await expect(page.getByRole('tab', { name: /台灣/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.index-card')).toHaveCount(2);
  expect(errors).toEqual([]);
});

test('index card opens the chart workspace with the same daily MAs as the card', async ({ page }) => {
  await mockMarketLogin(page); // mini charts / quotes come from market-chart, which needs a LINE login
  await mockSite(page);
  await page.goto('./?page=markets&market=tw');
  await page.locator('.index-card').first().getByRole('link', { name: '台灣加權指數，開啟完整圖表', exact: true }).click();
  await expect(page).toHaveURL(/page=chart&symbol=\^TWII&tf=1D/);
  await chartReady(page);
  await expect(page.getByTestId('active-symbol')).toHaveText('^TWII');
  // One shared index MA set: index.list is unavailable in this fixture, so the report's maList is shown read-only.
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 23', 'SMA 29', 'SMA 61']);
  await page.goBack();
  await expect(page.locator('.index-card')).toHaveCount(2);
});

test('deep links, legacy links and LINE liff.state open the right page', async ({ page }) => {
  await mockMarketLogin(page); // mini charts / quotes come from market-chart, which needs a LINE login
  await mockSite(page);
  await page.goto(`./?liff.state=${encodeURIComponent('/atlas/?page=world&view=indices')}`);
  await expect(page).toHaveURL(/\?page=world&view=indices$/);
  await expect(page.locator('.world-table-card')).toBeVisible();
  await page.goto('./?symbol=2330.TW&tf=1D');
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=1D/);
  await chartReady(page);
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  await page.goto('./?page=screener&group=us_g1');
  await expect(page.getByRole('button', { name: /權值精選/, pressed: true })).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(3);
});

test('2330 shows the source fiscal year next to its TTM valuation in the chart header', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const header = page.getByTestId('valuation');
  const annual = header.locator('dt').first();
  await expect(annual.locator('[title]')).toHaveAttribute('title', '上個完整年度（FY2025）本益比');
  await expect(annual.locator('.ws-pe-basis-full, .ws-pe-basis-short').filter({ visible: true })).toHaveText(
    page.viewportSize()!.width <= 480 ? 'FY2025' : '上個完整年度（FY2025）',
  );
  await expect(header.getByText('TTM', { exact: true })).toBeVisible();
  await expect(header.locator('dt').last()).toContainText('TTM');
  await expect(header.locator('dd').last()).toHaveText('22.6');
  await page.getByTestId('valuation-help-toggle').click();
  const help = page.getByRole('region', { name: '本益比說明', exact: true });
  await expect(help).toContainText('本益比（上個完整年度 FY2025，EPS 45.25 TWD）');
  await expect(help).toContainText('本益比 TTM（近四季 EPS）');
});

test('B18 K4 leaves TTM blank until the stock quote and candle arrive', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/market-chart?symbol=2330.TW&*', async route => {
    await pending;
    await route.fallback();
  });
  try {
    await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
    const ttm = page.getByTestId('valuation').locator('dd').last();
    await expect(page.getByTestId('valuation').locator('dt').last()).toContainText('TTM');
    await expect(ttm).toHaveText('—');
    release();
    await expect(ttm).toHaveText('22.6');
  } finally { release(); }
});

test('global search finds Chinese names, bare digits and tickers, with keyboard and recent list', async ({ page }) => {
  await mockMarketLogin(page); // mini charts / quotes come from market-chart, which needs a LINE login
  await mockSite(page);
  await page.goto('./?page=markets&market=tw');
  let input = await openSearch(page);
  await input.fill('台積');
  const option = page.locator('.search-results [role="option"]').filter({ hasText: '台積電' });
  await expect(option.first()).toBeVisible();
  await input.press('Enter');
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW/);
  await chartReady(page);
  await expect(page.locator('[data-testid="valuation"]')).toContainText('22.6');

  input = await openSearch(page);
  await expect(page.locator('.search-results [role="option"]').first()).toContainText('台積電');
  await input.fill('nvd');
  await expect(page.locator('.search-results [role="option"]').first()).toContainText('NVIDIA');
  await input.press('ArrowDown');
  await input.press('ArrowUp');
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await chartReady(page);
  // P/E = price / EPS; both figures render for a profitable US stock.
  await expect(page.locator('[data-testid="valuation"] dd').first()).not.toHaveText('—');

  input = await openSearch(page);
  await input.fill('2330');
  await expect(page.locator('.search-results [role="option"]').first()).toContainText('2330');
});

async function holdSymbolDirectory(page: Page, contents = directory) {
  let markRequested!: () => void;
  let release!: () => void;
  const requested = new Promise<void>(resolve => { markRequested = resolve; });
  const response = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/my-stock-screener/atlas/symbols/directory.json', async (route) => {
    markRequested();
    await response;
    await route.fulfill({ json: contents });
  });
  return { requested, release };
}

test('global search opens the selected first IPO before the stock directory finishes', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  const { requested, release } = await holdSymbolDirectory(page, {
    ...directory, items: [...directory.items, ['ANT', 'Ant Listed Fixture', 'NASDAQ']],
  });
  await page.goto('./?page=markets');
  const input = await openSearch(page);
  try {
    await input.fill('ANT');
    await requested;
    const first = page.getByRole('listbox').getByRole('option').first();
    await expect(first).toContainText('IPO 申報');
    await expect(first).toHaveAttribute('aria-selected', 'true');
    await input.press('Enter');
    await expect(page.getByRole('region', { name: 'IPO 公司資料' }).getByRole('heading')).toContainText('Anthropic');
  } finally {
    release();
  }
  await expect(page).toHaveURL(/page=markets/);
});

test('global search honors a non-first selected stock while the fund catalog is pending', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  const entries = [['1001.TW', '測試公司甲', 'TWSE'], ['1002.TW', '測試公司乙', 'TWSE']];
  await page.route('**/symbols/directory.json', route => route.fulfill({ json: { ...directory, items: entries } }));
  let notify!: () => void;
  let release!: () => void;
  const requested = new Promise<void>(resolve => { notify = resolve; });
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/symbols/taiwan.json', async route => {
    notify();
    await gate;
    await route.fulfill({ status: 503 });
  });
  await page.goto('./?page=markets');
  const input = await openSearch(page);
  try {
    await input.fill('測試公司');
    await requested;
    const rows = page.getByRole('listbox').getByRole('option');
    await expect(rows).toHaveCount(2);
    const second = rows.nth(1);
    const secondSymbol = await second.locator('b').innerText();
    await input.press('ArrowDown');
    await expect(second).toHaveAttribute('aria-selected', 'true');
    await input.press('Enter');
    await expect.poll(() => new URL(page.url()).searchParams.get('symbol')).toBe(secondSymbol + '.TW');
  } finally {
    release();
  }
});

test('global search waits for a verified company name before bare Enter navigates', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  const { requested, release } = await holdSymbolDirectory(page);
  await page.goto('./?page=markets&market=tw');
  const input = await openSearch(page);
  try {
    await input.fill('NVIDIA');
    await requested;
    const fallback = page.getByRole('option').filter({ hasText: '直接開啟代號' });
    await expect(fallback).toContainText('NVIDIA');
    await expect(fallback).toHaveAttribute('aria-selected', 'false');
    await expect(input).not.toHaveAttribute('aria-activedescendant', /.+/);
    await expect(page.locator('.search-results').getByRole('status')).toHaveText('搜尋中…');
    await input.press('Enter');
    await expect(page).toHaveURL(/page=markets/);
  } finally {
    release();
  }
  await expect(page).toHaveURL(/page=chart&symbol=NVDA(?:&|$)/);
});

test('global search never opens a no-match ticker without final explicit selection', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  const { requested, release } = await holdSymbolDirectory(page);
  await page.goto('./?page=markets&market=tw');
  const input = await openSearch(page);
  try {
    await input.fill('ZZATLAS');
    await requested;
    const fallback = page.getByRole('option').filter({ hasText: '直接開啟代號' });
    await expect(fallback).toHaveAttribute('aria-selected', 'false');
    await input.press('ArrowDown');
    await expect(fallback).toHaveAttribute('aria-selected', 'true');
    await input.press('Enter');
    await expect(page).toHaveURL(/page=markets/);
  } finally {
    release();
  }
  await expect(page.locator('.search-results').getByRole('status')).toHaveCount(0);
  await expect(page).toHaveURL(/page=markets/);
  await input.press('Enter');
  await expect(page).toHaveURL(/page=markets/);
  await input.press('ArrowDown');
  await input.press('Enter');
  await expect(page).toHaveURL(/page=chart&symbol=ZZATLAS(?:&|$)/);
});

test('editing a queued company search cancels Enter for the old input', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  const { requested, release } = await holdSymbolDirectory(page);
  await page.goto('./?page=markets');
  const input = await openSearch(page);
  try {
    await input.fill('NVIDIA');
    await requested;
    await input.press('Enter');
    await input.fill('Apple');
  } finally {
    release();
  }
  await expect(page.getByRole('option', { name: /AAPL.*Apple Inc/, selected: true })).toBeVisible();
  await expect(page).toHaveURL(/page=markets/);
  await input.press('Enter');
  await expect(page).toHaveURL(/page=chart&symbol=AAPL(?:&|$)/);
});

test('global search displays directory matches without waiting for the optional fund catalog', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  let requests = 0;
  let release!: () => void;
  const response = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/symbols/taiwan.json', async route => {
    requests++;
    await response;
    await route.fulfill({ status: 503 });
  });
  await page.goto('./?page=markets');
  const input = await openSearch(page);
  try {
    await input.fill('NVIDIA');
    await expect(page.getByRole('option', { name: /NVDA.*NVIDIA/, selected: true })).toBeVisible();
    expect(requests).toBe(0);
    await input.fill('台積電');
    await expect(page.getByRole('option', { name: /2330.*台積電/, selected: true })).toBeVisible();
    await expect.poll(() => requests).toBe(1);
    await input.fill('台積');
    await expect(page.getByRole('option', { name: /2330.*台積電/, selected: true })).toBeVisible();
    expect(requests).toBe(1);
  } finally {
    release();
  }
  await input.fill('0050');
  await expect(page.getByText('找不到「0050」相關的股票')).toBeVisible();
  await input.fill('0056');
  await expect(page.getByText('找不到「0056」相關的股票')).toBeVisible();
  expect(requests).toBe(1);
});

test('global search resolves bare Taiwan ETF 0050 to its listed chart', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  await page.goto('./?page=markets&market=tw');
  const input = await openSearch(page);
  await input.fill('0050');
  const listed = page.getByRole('option').filter({ hasText: '元大台灣50' });
  await expect(listed).toHaveAttribute('aria-selected', 'true');
  await expect(listed).toContainText('上市');
  await listed.click();
  await expect(page).toHaveURL(/page=chart&symbol=0050\.TW(?:&|$)/);
});

test('screener virtualizes a long list and opens rows without preset MAs', async ({ page }) => {
  await mockMarketLogin(page); // mini charts / quotes come from market-chart, which needs a LINE login
  await mockSite(page, { report: buildReport(600) });
  await page.goto('./?page=screener&group=tw_all');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  const rendered = await page.locator('.screener-row').count();
  expect(rendered).toBeGreaterThan(5);
  expect(rendered).toBeLessThan(80);
  await resultScroller(page).evaluate((list) => list.scrollTo({ top: 64 * 400 }));
  await expect(page.locator('.screener-row').filter({ hasText: /./ }).first()).toBeVisible();
  await page.getByRole('searchbox', { name: '在群組內篩選' }).fill('台泥');
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await page.locator('.screener-row').click();
  await expect(page).toHaveURL(/page=chart&symbol=1101\.TW/);
  await chartReady(page);
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveCount(0);
});

test('world page compares indices and isolates per-row failures', async ({ page }) => {
  await mockMarketLogin(page); // mini charts / quotes come from market-chart, which needs a LINE login
  await mockSite(page, { failingSymbols: ['^FTSE'] });
  await page.goto('./?page=world&view=indices');
  const ftse = page.locator('.data-table tbody tr').filter({ hasText: '英國富時100' });
  await expect(ftse).toContainText('暫無資料', { timeout: 30000 });
  const twii = page.locator('.data-table tbody tr').filter({ hasText: '台灣加權指數' });
  await expect(twii.locator('td').nth(3)).toHaveText(/^[+-]?\d+\.\d{2}%$/);
  const ytd = page.getByRole('group', { name: '比較區間' }).getByRole('button', { name: '今年' });
  await ytd.click();
  await expect(ytd).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('columnheader', { name: /1日/ }).getByRole('button').click();
  await expect(page.getByRole('columnheader', { name: /1日/ })).toHaveAttribute('aria-sort', 'descending');
  const legendButton = page.locator('.series-legend button').filter({ hasText: '日經225' });
  await legendButton.click();
  await expect(legendButton).toHaveAttribute('aria-pressed', 'false');
});

test('a missing or broken report shows a friendly state and search still works', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  await page.goto('./?page=markets&market=tw');
  await expect(page.getByRole('status').filter({ hasText: '今日報告尚未產生' })).toBeVisible();
  await page.unroute('**/my-stock-screener/report/latest.json');
  await page.route('**/my-stock-screener/report/latest.json', (route) =>
    route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html>' }),
  );
  await page.goto('./?page=world&view=indices');
  await expect(page.getByRole('alert')).toContainText('每日報告暫時無法顯示');
  const input = await openSearch(page);
  await input.fill('台積');
  await expect(page.locator('.search-results [role="option"]').first()).toContainText('台積電');
});

test('color convention defaults to 紅漲綠跌 and can be switched', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto('./');
  await expect(page.locator('html')).toHaveAttribute('data-colors', 'tw');
  await page.getByRole('button', { name: '顯示設定' }).click();
  await page.getByText('綠漲紅跌').click();
  await expect(page.locator('html')).toHaveAttribute('data-colors', 'us');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-colors', 'us');
});
