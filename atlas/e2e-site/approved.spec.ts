import { readFileSync } from 'node:fs';
import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockSite, yahooChart } from './mocks';
import { mockDeviceAccount, mockMarketLogin, accountPreference } from './account-fixture';
import { openPanel, closePanel } from '../e2e/site-helpers';
import { createWatchlist } from '../src/watchlists/model';
import { breadthFixture } from '../tests/fixtures/breadth-signals';

const capture = process.env.ATLAS_SHOTS;
async function shot(page: Page, id: string) {
  if (!capture) return;
  const width = page.viewportSize()!.width;
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(450);
  await page.screenshot({ path: '/tmp/approved/' + id + '-' + width + '.png', animations: 'disabled', scale: 'css' });
}
test.beforeEach(async ({ page }) => {
  if (capture) await page.setViewportSize({ width: page.viewportSize()!.width < 1100 ? 600 : 1440, height: 960 });
  await mockSite(page, { fundamentals: true });
  await mockDeviceAccount(page);
});

test('approved breadth slider and theme benchmark', async ({ page }) => {
  const fixture = breadthFixture();
  const h = fixture.markets.us.history;
  const dates = Array.from({ length: 168 }, (_, i) => new Date(Date.UTC(2026, 9, 30 - 167 + i)))
    .filter((d) => d.getUTCDay() % 6 !== 0)
    .map((d) => d.toISOString().slice(0, 10));
  const pct = (n: number) =>
    dates.map((_, i) => Math.round(50 + 18 * Math.sin(i / n) + 10 * Math.cos(i / 5) + 3 * Math.sin(i * 2)));
  Object.assign(h, {
    dates,
    ma20Pct: pct(11),
    ma60Pct: pct(20),
    ma20Above: pct(11).map((n) => n * 5),
    ma20Total: dates.map(() => 500),
    ma60Above: pct(20).map((n) => n * 5),
    ma60Total: dates.map(() => 500),
  });
  await page.route('**/report/breadth.json', (r) => r.fulfill({ json: fixture }));
  await page.route('**/report/themes.json', (r) =>
    r.fulfill({ json: JSON.parse(readFileSync('src/report/fixtures/themes.sample.json', 'utf8')) }),
  );
  await page.goto('./?page=markets&market=us');
  const slider = page.getByRole('slider', { name: '歷史寬度樣本日期' });
  await slider.press('ArrowLeft');
  await expect(slider).toHaveAttribute('aria-valuetext', h.dates.at(-2)!.replaceAll('-', '/'));
  await slider.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await shot(page, '02');
  await page.locator('.breadth-chart-canvas').first().click();
  await expect(slider).not.toHaveAttribute('aria-valuetext', h.dates.at(-2)!.replaceAll('-', '/'));
  await page.goto('./?page=themes');
  await expect(page.locator('.themes-legend')).toContainText('相對大盤（同期間）');
  await shot(page, '03');
  await page.getByRole('button', { name: '絕對報酬' }).click();
  await expect(page.locator('.themes-legend')).toContainText('絕對報酬');
});

test('approved chart alerts persist across periods and hold series can be inspected', async ({ page }) => {
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'alerts');
  const alerts = page.locator('.alert-panel:visible');
  await alerts.getByLabel('提醒價格', { exact: true }).fill('1234');
  await alerts.getByRole('button', { name: '建立提醒' }).click();
  await closePanel(page);
  await page.getByRole('button', { name: '週期 1W', exact: true }).click();
  await openPanel(page, 'alerts');
  await expect(alerts).toContainText('1W 的均線／畫線提醒');
  await expect(alerts.locator('.alert-card')).toContainText('1234');
  await alerts.locator('.alert-card').scrollIntoViewIfNeeded();
  await shot(page, '05');
  await alerts.getByRole('button', { name: '停用提醒' }).click();
  await closePanel(page);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'backtest');
  const panel = page.locator('.backtest-panel:visible');
  await panel.getByLabel('參考均線週期').fill('2');
  await panel.getByRole('button', { name: '執行回測' }).click();
  await expect(panel.locator('.backtest-results')).toContainText(/同期間買進持有.*報酬.*%.*最大回撤.*%/);
  const chart = panel.getByRole('img', { name: /資金曲線/ });
  await chart.scrollIntoViewIfNeeded();
  const legend = panel.locator('output').last();
  await expect(legend).toHaveText(/^\d{4}\/\d{2}\/\d{2} · 策略 /);
  await expect(panel.locator('.backtest-results')).toContainText('賣出證交稅 30 bp');
  const before = await legend.textContent();
  // The cursor reads each day as it moves and gives the last day back when it leaves.
  await chart.hover();
  await expect(legend).not.toHaveText(before!);
  await page.mouse.move(1, 1);
  await expect(legend).toHaveText(before!);
  await chart.click();
  await expect(legend).not.toHaveText(before!);
  await legend.scrollIntoViewIfNeeded();
  await shot(page, '09');
});

for (const timeframe of ['1D', '1W', '1M', '5m'] as const) test(`BT1/BT2: US ${timeframe} equity dates and trading costs`, async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-14T17:18:30Z'));
  await mockMarketLogin(page);
  if (timeframe === '5m') {
    await page.route('https://edge.test/functions/v1/market-chart**', route => {
      const p = new URL(route.request().url()).searchParams;
      if (p.get('symbol') !== 'AAPL' || p.get('interval') !== '5m') return route.fallback();
      const payload = yahooChart('AAPL', '5m');
      const bar = payload.chart.result[0]!;
      const at = (time: string) => Date.parse(`2026-12-14T${time}Z`) / 1000;
      bar.timestamp = [at('17:00'), at('17:05'), at('17:10')];
      Object.assign(bar.meta, {
        regularMarketTime: at('17:18'), regularMarketPrice: 103,
        currentTradingPeriod: { regular: { start: at('14:30'), end: at('21:00') } },
      });
      bar.indicators.quote[0] = { open: [100, 101, 102], high: [102, 103, 104], low: [99, 100, 101], close: [101, 102, 103], volume: [2000, 2200, 2400] };
      return route.fulfill({ json: payload });
    });
  }
  await page.goto(`./?page=chart&symbol=AAPL&tf=${timeframe}`);
  await expect(page.getByTestId('ohlc-header')).toContainText('C ');
  await openPanel(page, 'backtest');
  const panel = page.locator('.backtest-panel:visible');
  await panel.getByLabel('參考均線週期').fill('2');
  await panel.getByRole('button', { name: '執行回測', exact: true }).click();
  const results = panel.locator('.backtest-results');
  await expect(results.getByText(/成本設定：手續費 0 bp.*滑價 0 bp/)).toBeVisible();
  await expect(results).not.toContainText('證交稅');
  const legend = results.locator('section:has(h3) output');
  await expect(legend).toHaveText(timeframe !== '5m'
    ? /^\d{4}\/\d{2}\/\d{2} · 策略 .* · 持有 /
    : /^2026\/12\/15 01:10 台北 · 策略 .* · 持有 /);
});

test('approved backup preview restores only selected data', async ({ page }) => {
  const key = accountPreference('atlas-parameter-workspace-v1');
  await page.addInitScript(
    (key) =>
      localStorage.setItem(
        key,
        JSON.stringify({
          version: 1,
          nextId: 3,
          groups: [{ id: 1, name: '半導體', ma1: 5, ma2: 10, ma3: 20, ma4: 60 }],
          stocks: [
            {
              id: 2,
              ticker: '2330.TW',
              group_id: 'custom_1',
              ma1: 20,
              ma2: 60,
              ma3: 0,
              ma4: 0,
              timeframe_mas: { '1W': [10] },
            },
          ],
        }),
      ),
    key,
  );
  await page.goto('./?page=console&view=backup');
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: '匯出備份' }).click();
  const data = JSON.parse(readFileSync(await (await download).path(), 'utf8'));
  expect(data.favorites.length).toBeGreaterThan(0);
  expect(data.groups[0].name).toBe('半導體');
  expect(data.stocks[0].timeframe_mas['1W']).toEqual([10]);
  data.stocks[0].ma1 = 30;
  data.favorites = [];
  await page
    .locator('.me-backup input[type=file]')
    .setInputFiles({ name: 'restore.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(data)) });
  await page.getByRole('checkbox', { name: /圖表收藏/ }).uncheck();
  await shot(page, '08');
  const auto = page.waitForEvent('download');
  await page.getByRole('button', { name: '確認還原' }).click();
  expect((await auto).suggestedFilename()).toBe('atlas-before-restore.json');
  await expect(page.getByText('還原預覽')).toHaveCount(0);
  expect(await page.evaluate((key) => JSON.parse(localStorage.getItem(key)!).stocks[0].ma1, key)).toBe(30);
  await expect(page.locator('.me-backup')).toContainText('圖表收藏 8 檔');
});

test('approved watchlist and screener columns, recent opens and ADR search', async ({ page }) => {
  const list = createWatchlist({
    market: 'TW',
    name: '台股觀察',
    group: 'universe-tw',
    kind: 'manual',
    filters: '',
    symbols: ['2330.TW', '2303.TW', '2317.TW', '2412.TW', '2382.TW', '2454.TW'],
  });
  await page.addInitScript(
    ({ key, list }) => localStorage.setItem(key, JSON.stringify({ version: 1, lists: [list] })),
    { key: accountPreference('atlas-saved-watchlists-v1'), list },
  );
  await page.goto('./?page=watchlist');
  const desktop = page.viewportSize()!.width >= 1100;
  const board = page.locator('.watchlist-board');
  const first = board.locator('.wb-row').first();
  await expect(first.locator('.wb-change')).toContainText('%');
  await expect(board.getByRole('columnheader')).toHaveCount(desktop ? 7 : 0);
  await shot(page, '10-watch');
  await first.click();
  await expect(page.getByTestId('active-symbol')).toContainText('2330');
  if (!desktop)
    await page
      .getByRole('button', { name: /^切換股票（目前/ })
      .first()
      .click();
  const input = page.getByRole('combobox', { name: '搜尋股票' }).filter({ visible: true });
  await input.click();
  await expect(page.locator('.search-results [role=option]').first()).toContainText('2330');
  await input.fill('台積');
  await expect(page.locator('.search-results')).toContainText('2330');
  await expect(page.getByRole('option', { name: /TSM/ })).toContainText('ADR · 2330');
  await page.goto('./?page=screener&group=universe-tw');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(page.locator('.screener-head [role=columnheader]')).toHaveCount(desktop ? 8 : 0);
  await shot(page, '10-screen');
  if (desktop) {
    const column = page.getByRole('columnheader', { name: 'RS 百分位' });
    await column.getByRole('button').click();
    await expect(column).toHaveAttribute('aria-sort', 'descending');
  }
});

test('approved empty list opens manual form', async ({ page }) => {
  await page.goto('./?page=watchlist');
  const board = page.locator('.watchlist-board');
  await board.getByRole('button', { name: '我的清單', exact: true }).click();
  await board.getByRole('button', { name: '建立手動清單' }).click();
  await expect(page.getByLabel('手動清單名稱')).toBeVisible();
});

test('global search verifies English issuer aliases before Enter', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  await page.goto('./?page=markets');
  const top = page.locator('.site-topbar');
  await expect(top).toBeVisible(); // isVisible() below does not wait for the page shell to render.
  if (await page.locator('.site-tabbar').isVisible()) await top.getByRole('button', { name: '搜尋股票', exact: true }).click();
  const input = page.getByRole('combobox', { name: '搜尋股票', exact: true }).filter({ visible: true });
  await input.click();
  await input.fill('ZZATLAS');
  const fallback = page.getByRole('option', { name: /ZZATLAS.*直接開啟代號/ });
  await expect(fallback).toHaveAttribute('aria-selected', 'false');
  await expect(page.locator('.search-results').getByRole('status')).toHaveCount(0);
  await input.press('Enter');
  await expect(page).toHaveURL(/page=markets/);
  await input.fill('TSM');
  await expect(page.getByRole('option', { name: /TSM.*ADR/, selected: true })).toBeVisible();
  await input.fill('UMC');
  await expect(page.getByRole('option', { name: /UMC.*ADR/, selected: true })).toBeVisible();
  await expect(page.getByRole('option', { name: /2303.*聯電/ })).toBeVisible();
  await input.fill('tsmc');
  await expect(page.getByRole('option', { name: /2330.*台積電/, selected: true })).toBeVisible();
  await expect(page.getByRole('option', { name: /TSM.*ADR/ })).toBeVisible();
  await expect(page.getByRole('listbox').getByRole('option').last()).toContainText('直接開啟代號');
  await input.press('Enter');
  await expect(page).toHaveURL(/page=chart&symbol=2330.TW(?:&|$)/);
});

test('definitive unknown stock disables mutations but a service outage does not', async ({ page }) => {
  await mockSite(page, { report: 'missing' });
  await mockMarketLogin(page);
  await page.route('**/functions/v1/market-chart**', route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('symbol') === 'ZZATLAS') {
      return route.fulfill({ status: 404, json: { error: { code: 'not_found' } } });
    }
    if (url.searchParams.get('symbol') === 'ZZSERVICE') {
      return route.fulfill({ status: 503, json: { error: { code: 'upstream_error' } } });
    }
    return route.fallback();
  });
  await page.goto('./?page=chart&symbol=ZZATLAS&tf=1D');
  await expect(page.getByRole('button', { name: '回到搜尋', exact: true })).toBeVisible();
  await expect(page.getByTestId('list-star').filter({ visible: true })).toBeDisabled();
  await expect(page.getByTestId('ma-recommendation-toggle')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '改看離線模擬資料', exact: true })).toHaveCount(0);
  await expect(page.locator('.chart-pe-history')).toHaveCount(0);
  await openPanel(page, 'alerts');
  await expect(page.getByText('查無此代號，無法建立價格提醒。')).toBeVisible();
  await expect(page.getByLabel('提醒價格')).toHaveCount(0);
  await page.goto('./?page=chart&symbol=ZZSERVICE&tf=1D');
  await expect(page.getByRole('button', { name: '改看離線模擬資料', exact: true })).toBeVisible();
  await expect(page.getByTestId('list-star').filter({ visible: true })).toBeEnabled();
});
