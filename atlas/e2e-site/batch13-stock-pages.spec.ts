import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { mockForecastCalendar, mockTwForecast } from './volume-forecast-fixture';
import { settleLayout } from './layout';

test('B25–26: after the Taiwan close, top and chart do not label the confirmed daily close as delayed', async ({ page }) => {
  const symbol = '2330.TW', close = Date.parse('2026-10-08T05:30:00Z');
  await page.clock.install({ time: new Date(close + 20 * 60_000) });
  await mockDeviceAccount(page);
  await mockSite(page);
  const raw = yahooChart(symbol, '1d');
  const daily = raw.chart.result[0]!;
  daily.meta.regularMarketTime = close / 1000;
  daily.indicators.quote[0]!.volume.splice(-2, 2, 5000, 12000);
  await page.route('**/market-chart?quotes=*', route => route.fulfill({ json: { results: { [symbol]: raw }, errors: {} } }));
  await page.route('**/market-chart?symbol=2330.TW&*', route => route.fulfill({ json: raw }));
  await mockForecastCalendar(page);
  await mockTwForecast(page, symbol, '2026-10-08', close / 1000 + 1200, 54, 26_000, 20_000);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const header = page.getByTestId('header-quote');
  await expect(header).toBeVisible();
  await expect(page.getByTestId('chart-data-state')).toHaveText('收盤價');
  await expect(page.getByTestId('live-time')).not.toContainText('延遲');
  await expect(page.getByTestId('chart-data-state')).not.toContainText('延遲');
  const ratio = page.getByTestId('stock-volume-forecast');
  await expect(ratio).toHaveAttribute('data-status', 'post_close');
  await expect(ratio).toContainText('收盤量較昨 +30.0%'); // 54 native slots, not the daily 12000/5000 (+140%).
  await ratio.click();
  const details = page.getByRole('tooltip');
  await expect(details).toContainText('實際收盤量1,404 張（1,404,000 股）');
  await expect(details).toContainText('收盤量較基準日+30.0%（1.30×）');
  await expect(details).not.toContainText('預估全日量');
  await page.keyboard.press('Escape');
  // The same latest-session ratio must not appear when the visible OHLC
  // switches to an older candle.
  const plot = page.getByTestId('chart').locator('.tv-lightweight-charts tr:first-child td:nth-child(2) canvas').last();
  await settleLayout(page);
  const bounds = (await plot.boundingBox())!;
  await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
  await expect(ratio).toBeHidden();
  await page.mouse.move(0, 0);
  await expect(ratio).toBeVisible();
});

test('B39: a pending listed request cannot render its portal in the volume or research tab', async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.route('**/market-chart?quotes=*', route => route.fulfill({
    json: { listedFlow: true, results: { '2330.TW': yahooChart('2330.TW', '1d') }, errors: {} },
  }));
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/market-chart?listedFlow=2330.TW', async route => { await pending; await route.abort().catch(() => undefined); });
  try {
    const widths = info.project.name === 'desktop-chromium' ? [600, 1440] : [600];
    for (const width of widths) {
      await page.setViewportSize({ width, height: 900 });
      const request = page.waitForRequest('**/market-chart?listedFlow=2330.TW');
      await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
      await request;
      const foreign = page.getByRole('region', { name: '外資買賣超', exact: true });
      await expect(foreign.getByRole('status')).toHaveText('上市外資買賣超載入中…');
      for (const [tab, label] of [['volume', '價量'], ['research', '研究']] as const) {
        if (tab === 'volume') await page.getByTestId('stock-tab-analysis').click();
        else await page.getByTestId(`stock-tab-${tab}`).click();
        await expect(page.getByRole('region', { name: label, exact: true })).toBeVisible();
        await expect(page.getByText('上市外資買賣超載入中…', { exact: true })).toHaveCount(0);
        await expect(page.getByRole('region', { name: '外資買賣超', exact: true })).toHaveCount(0);
        if (info.project.name === 'desktop-chromium') {
          await settleLayout(page);
          const path = info.outputPath(`pwa-atlas-b13-b-39-${tab}-${width}.png`);
          await page.screenshot({ path, scale: 'css' });
          await info.attach(`未載入外資橫條：${label} ${width}px`, { path, contentType: 'image/png' });
        }
      }
    }
  } finally { release(); }
});

test('B44–45: the index chart has an index-specific accessible group and only one chart link', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  await expect(card.getByRole('group', { name: '台灣加權指數 日 K 圖', exact: true })).toBeVisible();
  const link = card.getByRole('link', { name: '台灣加權指數，開啟完整圖表', exact: true });
  await expect(link).toHaveCount(1);
  await expect(card.locator('a[href*="symbol="]')).toHaveCount(1);
  await link.focus();
  await link.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText('^TWII');
});
