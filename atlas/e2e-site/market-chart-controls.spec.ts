import { test } from '../e2e-support/test';
import { expect, type Locator } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { archives, clock } from './archive-fixture';
import { buildReport, mockSite } from './mocks';

async function paintedSeries(chart: Locator) {
  return chart.locator('canvas').evaluateAll(canvases => {
    const counts = { firstMa: 0, secondMa: 0, volume: 0 };
    const near = (a: number, b: number) => Math.abs(a - b) <= 5;
    for (const element of canvases) {
      const canvas = element as HTMLCanvasElement;
      const context = canvas.getContext('2d');
      if (!context || !canvas.width || !canvas.height) continue;
      const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
      for (let pixel = 0; pixel < data.length; pixel += 4) {
        const [r, g, b, alpha] = data.subarray(pixel, pixel + 4);
        if (near(r, 240) && near(g, 179) && near(b, 91) && alpha > 240) counts.firstMa++;
        if (near(r, 142) && near(g, 153) && near(b, 243) && alpha > 240) counts.secondMa++;
        // Histograms use translucent up/down fills; candle bodies are opaque.
        if (alpha >= 145 && alpha <= 160 && (
          (near(r, 255) && near(g, 90) && near(b, 95)) ||
          (near(r, 43) && near(g, 200) && near(b, 168))
        )) counts.volume++;
      }
    }
    return counts;
  });
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

test('market chart paints configured long MAs and volume, zooms independently and opens the workspace explicitly', async ({ page }, info) => {
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { maList: number[] }[] }[]).find(entry => entry.key === 'tw')!;
  // Both periods exceed the 130-bar initial viewport; rendering either requires
  // calculating with source history before that viewport.
  market.indices[0]!.maList = [200, 250];
  await mockSite(page, { report });
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const chart = card.locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await expect(card.locator('.ma-chip')).toContainText(['MA200', 'MA250']);
  const count = chart.getByLabel('顯示 K 線根數');
  await expect(count).toHaveText('130');
  await expect.poll(async () => (await paintedSeries(chart)).firstMa).toBeGreaterThan(20);
  await expect.poll(async () => (await paintedSeries(chart)).secondMa).toBeGreaterThan(20);
  await expect.poll(async () => (await paintedSeries(chart)).volume).toBeGreaterThan(20);
  await chart.getByRole('button', { name: '放大圖表', exact: true }).click();
  await expect(count).toHaveText('87');
  await chart.getByRole('button', { name: '縮小圖表', exact: true }).click();
  await expect(count).toHaveText('131');
  await chart.getByRole('button', { name: '重設', exact: true }).click();
  await expect(count).toHaveText('130');
  await expect(page).toHaveURL(/page=markets&market=tw/);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await card.screenshot({ path: info.outputPath('market-configured-ma-volume.png') });
  await card.getByRole('link', { name: '台灣加權指數，開啟完整圖表', exact: true }).click();
  await expect(page).toHaveURL(/page=chart&symbol=\^TWII&tf=1D/);
  await expect(page.getByTestId('active-symbol')).toHaveText('^TWII');
  // The full chart shows the same daily index MAs as the mini chart (index.list is unavailable here: the report's set).
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 200', 'SMA 250']);
  expect(errors).toEqual([]);
});

test('an unconfigured market chart has volume and the display-only default MA20, and unavailable data keeps controls disabled', async ({ page }) => {
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { maList: number[] }[] }[]).find(entry => entry.key === 'tw')!;
  market.indices[0]!.maList = [];
  await mockSite(page, { report, failingSymbols: ['^TWOII'] });
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const chart = card.locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await expect(card.getByText('未設定均線（顯示預設 MA20）', { exact: true })).toBeVisible();
  await expect(card.locator('.ma-chip')).toHaveCount(0);
  await expect.poll(async () => (await paintedSeries(chart)).volume).toBeGreaterThan(20);
  // Only the one default SMA 20 is drawn (first MA colour); nothing is configured or saved.
  await expect.poll(async () => (await paintedSeries(chart)).firstMa).toBeGreaterThan(20);
  expect((await paintedSeries(chart)).secondMa).toBe(0);
  const missing = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true }).locator('.mini-chart');
  await missing.scrollIntoViewIfNeeded();
  await expect(missing).toHaveAttribute('data-status', 'error');
  await expect(missing.getByText('暫無圖表資料')).toBeVisible();
  await expect(missing.getByRole('button', { name: '放大圖表', exact: true })).toBeDisabled();
});

test('keyboard reader inspects real candles and leaves unrelated controls alone', async ({ page }) => {
  await page.clock.setFixedTime(clock);
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  // The reader lives in the chart's existing tool panel, never between plot and bottom toolbar.
  const summary = page.locator('summary', { hasText: '逐根讀取 K 線' });
  // The desktop dock can already be open; its toolbar control is a toggle.
  if (!await summary.isVisible()) {
    const indicators = page.locator('.chart-toolbar').getByRole('button', { name: '指標', exact: true });
    await indicators.focus();
    await page.keyboard.press('Enter');
  }
  await expect(summary).toBeVisible();
  await summary.focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  const slider = page.getByRole('slider', { name: '選擇 K 線' });
  await expect(slider).toBeFocused();
  await expect(slider).toBeInViewport();
  const last = await slider.inputValue();
  expect(Number(last)).toBeGreaterThan(1);
  const latest = await slider.getAttribute('aria-valuetext');
  expect(latest).toMatch(/開 .*高 .*低 .*收 .*成交量 .*股/);
  await page.keyboard.press('ArrowLeft');
  await expect(slider).toHaveValue(String(Number(last) - 1));
  await expect(slider).not.toHaveAttribute('aria-valuetext', latest!);
  await page.keyboard.press('Home');
  await expect(slider).toHaveValue('0');
  await page.keyboard.press('ArrowRight');
  await expect(slider).toHaveValue('1');
  await page.keyboard.press('End');
  await expect(slider).toHaveAttribute('aria-valuetext', latest!);
  await page.keyboard.press('Tab');
  await expect(slider).not.toBeFocused();
  await page.keyboard.press('ArrowLeft');
  await expect(slider).toHaveValue(last);
});
