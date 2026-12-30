import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { archives, openListActions } from './archive-fixture';
import { mockSite, dailyBars, directory } from './mocks';
import { settleLayout } from './layout';

type TickPaint = { label: string; center: number; left: number; right: number; width: number };
declare global { interface Window { __b42Ticks?: TickPaint[] } }

// Observe native time-axis draw calls only. DPR affects the bitmap size, but fillText coordinates
// and measureText widths here are CSS pixels; a DOM box alone cannot detect clipped glyphs.
async function observeTimeAxis(page: Page) {
  await page.addInitScript(() => {
    const axis = (ctx: CanvasRenderingContext2D) => ctx.canvas.matches('.chart-host tr:last-child td:nth-child(2) canvas:first-child');
    const p = CanvasRenderingContext2D.prototype, fill = p.fillRect, text = p.fillText;
    p.fillRect = function(x, y, w, h) {
      if (axis(this) && x === 0 && y === 0 && w >= this.canvas.clientWidth && h >= this.canvas.clientHeight) window.__b42Ticks = [];
      fill.call(this, x, y, w, h);
    };
    p.fillText = function(label, x, y, maxWidth) {
      if (axis(this) && this.textAlign === 'center') {
        const half = this.measureText(label).width / 2;
        (window.__b42Ticks ??= []).push({ label, center: x, left: x - half, right: x + half, width: this.canvas.clientWidth });
      }
      if (maxWidth === undefined) text.call(this, label, x, y); else text.call(this, label, x, y, maxWidth);
    };
  });
}

async function openSearch(page: Page) {
  const bar = page.locator('.site-topbar');
  const mobile = bar.getByRole('button', { name: '搜尋股票', exact: true });
  const desktop = bar.getByRole('combobox', { name: '搜尋股票', exact: true });
  // On the compact stock page the ordinary top bar is hidden: the actual stock title opens search.
  const switchStock = page.locator('.chart-page-host:not([hidden])').getByRole('button', { name: /^切換股票（目前/ });
  await expect(mobile.or(desktop).or(switchStock).first()).toBeVisible();
  if (await desktop.isVisible()) { await desktop.click(); return desktop; }
  if (await mobile.isVisible()) await mobile.click(); else await switchStock.click();
  return page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox');
}

test('guest opens a bare Taiwan link; the stock and exchange-name survive in one recent result', async ({ page, isMobile }, info) => {
  const width = isMobile ? 500 : 1440;
  await page.setViewportSize({ width, height: isMobile ? 900 : 960 });
  await page.clock.setFixedTime(new Date('2026-12-29T11:04:00Z'));
  await mockSite(page);
  await page.route('**/report/ipo-watch.json', r => r.fulfill({ status: 404 }));
  // Same deterministic OHLC, quote date and device on the comparison commits.
  const december = (symbol: string) => {
    const rows = dailyBars(symbol).map(bar => ({ ...bar, time: bar.time + 77 * 86400 }));
    const last = rows.at(-1)!; // Thursday 12/24; TW holiday on 12/25.
    return [...rows, ...[4, 5].map(days => ({ ...last, time: last.time + days * 86400 }))];
  };
  await archives(page, ['2330.TW', '6221.TWO'], december);
  await observeTimeAxis(page);
  await page.goto('./?page=chart&symbol=2330&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
  await expect(page).toHaveURL(/symbol=2330\.TW/);
  await expect(page.locator('.chart-host[data-has-bars]')).toBeVisible();
  await settleLayout(page);
  await expect.poll(() => page.evaluate(() => (window.__b42Ticks ?? []).filter(t => t.label).length)).toBeGreaterThan(0);
  await expect.poll(() => page.evaluate(() => (window.__b42Ticks ?? [])
    .filter(t => t.label && t.left < t.width && t.right > t.width + 0.1).map(t => t.label))).toEqual([]);
  // Measured before this change: the 1440px layout fits the 2027 label (933.35 of 936px).
  // A blanket removal of year ticks cannot make this acceptance pass.
  if (!isMobile) await expect.poll(() => page.evaluate(() => (window.__b42Ticks ?? []).map(t => t.label))).toContain('2027');
  const rightTicks = await page.evaluate(() => (window.__b42Ticks ?? []).filter(t => t.center >= t.width - 35));
  await info.attach('right-edge-ticks', { body: JSON.stringify(rightTicks), contentType: 'application/json' });
  console.log('B42 right edge', width, JSON.stringify(rightTicks));
  await page.screenshot({ path: info.outputPath(`batch21-chart-b42-axis-${width}.png`), scale: 'css' });
  const input = await openSearch(page);
  const option = page.getByRole('option').filter({ hasText: /2330/ });
  await expect(option).toHaveCount(1);
  await expect(option).toContainText('台積電');
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`watchlist-layout-b42-search-${width}.png`), scale: 'css' });
  await input.fill('2330.TW');
  await page.getByRole('option').filter({ hasText: /台積電/ }).first().click();
  await openSearch(page);
  await expect(page.getByRole('option').filter({ hasText: /2330/ })).toHaveCount(1);

  await page.goto('./?page=chart&symbol=6221&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('6221.TWO');
  await openSearch(page);
  const otc = page.getByRole('option').filter({ hasText: /6221/ });
  await expect(otc).toHaveCount(1);
  await expect(otc).toContainText('晉泰');
});

test('logged out watchlist reaches the signal gate without calling a private monitor', async ({ page, isMobile }, info) => {
  const width = isMobile ? 500 : 1440;
  await page.setViewportSize({ width, height: isMobile ? 900 : 960 });
  await page.clock.setFixedTime(new Date('2026-12-29T11:04:00Z'));
  await mockSite(page);
  let calls = 0;
  await page.route('**/functions/v1/monitor-signals', r => { calls++; return r.fulfill({ status: 403 }); });
  await page.goto('./?page=watchlist');
  const source = page.getByRole('group', { name: '行情來源' });
  await source.getByRole('button', { name: '突破訊號', exact: true }).click();
  await expect(page.getByRole('status').filter({ hasText: '個人雲端監控資料' })).toBeVisible();
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`watchlist-layout-b42-gate-${width}.png`), scale: 'css' });
  await page.locator('.wb-empty').getByRole('button', { name: '登入', exact: true }).click();
  await expect(page).toHaveURL(/page=console/);
  await expect(page.locator('.storage-policy-account')).toContainText('訪客模式');
  expect(calls).toBe(0);

  // Alternative B is a VISUAL proposal only. Its one change is an absent tab;
  // render it with the real guest board, not a second production auth mode.
  await page.goto('./?page=watchlist');
  await source.getByRole('button', { name: 'LINE 熱門', exact: true }).click();
  const tab = source.getByRole('button', { name: '突破訊號', exact: true });
  await tab.evaluate(el => { (el as HTMLElement).style.display = 'none'; });
  await expect(tab).toBeHidden();
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`watchlist-layout-b42-proposal-B-${width}.png`), scale: 'css' });
  expect(calls).toBe(0);
});

test('idle search shows personal suggestions before a collapsed IPO section; typing searches all IPOs', async ({ page, isMobile }, info) => {
  await page.setViewportSize({ width: isMobile ? 500 : 1440, height: isMobile ? 900 : 960 });
  await mockSite(page);
  await page.route('**/atlas/symbols/directory.json', route => route.fulfill({ json: {
    ...directory, items: [...directory.items, ['COST', 'COST', 'NASDAQ']],
  } }));
  // Small, fixed excerpt of the published 12/29 IPO list (including the filings from the report).
  const companies = [
    ["ELOS", "Edge Total Intelligence Inc.", "2026-12-28"],
    ["FFGG", "FF Global Holdings Ltd", "2026-12-23"],
    ["RIGP", "ReadySpaces Industrial Growth Partners, Inc.", "2026-12-23"],
    ["FORP", "Forest One Network Enterprise Sdn. Bhd.", "2026-12-23"],
    ["RZRA", "Rezera Inc.", "2026-12-23"],
    ["BYOP", "KiNRG, Inc.", "2026-12-23"],
    ["BLSR", "BluGlass Ltd", "2026-12-21"],
    ["DDR", "Artios Pharma Ltd", "2026-12-18"],
  ].map(([symbol, name, filedDate], i) => ({
    id: 'filing-' + i, name, symbol, filedDate, aliases: [], status: '已申報', exchange: 'Nasdaq',
    listingDate: null, price: null, checkedAt: '2026-12-29T12:47:36Z', sourceUrl: 'https://www.sec.gov/',
  }));
  await page.route('**/report/ipo-watch.json', r => r.fulfill({ json: { version: 1, generatedAt: '2026-12-29T12:47:36Z', companies } }));
  await page.goto('./?page=watchlist');
  await openListActions(page);
  await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
  await page.getByRole('textbox', { name: '手動清單名稱' }).fill('每日看盤');
  await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
  await page.getByRole('textbox', { name: '手動清單股票' }).fill('AAPL,NVDA,MSFT,NVO,COST,TSM');
  await page.getByRole('button', { name: '套用手動清單', exact: true }).click();
  await expect(page.getByRole('textbox', { name: '手動清單名稱' })).toHaveCount(0);
  const input = await openSearch(page);
  await input.fill('2330');
  await page.getByRole('option').filter({ hasText: /2330.*台積電/ }).first().click();
  await expect(page).toHaveURL(/2330\.TW/);
  const search = await openSearch(page);
  await expect(page.getByRole('listbox', { name: '搜尋結果' }).getByRole('option').filter({ hasText: '台積電' })).toBeVisible();
  const favorites = page.getByRole('listbox', { name: '自選股票' });
  await expect(favorites.getByRole('option')).toHaveCount(5);
  await expect(favorites.locator('.lucide-star')).toHaveCount(5);
  await expect(favorites.getByText('每日看盤', { exact: true })).toHaveCount(5);
  await expect(favorites.locator('.lucide-clock')).toHaveCount(0);
  const favoriteHeading = page.locator('.search-section-title').filter({ hasText: /^自選$/ });
  await expect(favoriteHeading.locator('.lucide-star')).toBeVisible();
  await expect(favoriteHeading.locator('.lucide-clock')).toHaveCount(0);
  // AAPL is resolved by the shared stock directory; an unknown label may not repeat its ticker.
  await expect(favorites.getByRole('option').filter({ hasText: 'AAPL' })).toContainText('Apple Inc.');
  const withoutName = favorites.getByRole('option').filter({ hasText: 'COST' });
  await expect(withoutName.locator('.result-text')).toHaveText('COST');
  await expect(page.getByRole('listbox', { name: '搜尋結果' }).getByRole('option')
    .filter({ hasText: '台積電' }).locator('.lucide-clock')).toBeVisible();
  const disclosure = page.getByRole('button', { name: '近期 IPO', exact: true });
  await expect(disclosure).toHaveAttribute('aria-expanded', 'false');
  await expect(page.getByRole('option').filter({ hasText: 'IPO 申報' })).toHaveCount(0);
  await settleLayout(page);
  await page.screenshot({ path: info.outputPath(`watchlist-layout-b42-personal-search-${isMobile ? 500 : 1440}.png`), scale: 'css' });
  await disclosure.click();
  await expect(page.getByRole('listbox', { name: '近期 IPO' }).getByRole('option')).toHaveCount(3);
  await search.fill('DDR');
  await expect(page.getByRole('option').filter({ hasText: /DDR.*Artios Pharma/ })).toBeVisible();
});
