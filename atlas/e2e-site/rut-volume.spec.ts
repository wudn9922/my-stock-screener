import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';

test('[rut-volume] price remains available while unverified volume stays absent across intervals and instruments', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-10-08T21:00:00Z') });
  await mockMarketLogin(page);
  await mockSite(page);
  const rutIntervals: string[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', async (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('quotes') || params.get('symbol') !== '^RUT') return route.fallback();
    const interval = params.get('interval') ?? '1d';
    rutIntervals.push(interval);
    const payload = yahooChart('^RUT', interval);
    const volumes = payload.chart.result[0]!.indicators.quote[0]!.volume;
    volumes[volumes.length - 1] = 6_776_830_000; // A positive but unverified source value.
    volumes[volumes.length - 2] = 0; // A missing session, not proof of zero trades.
    return route.fulfill({ json: payload });
  });
  await page.goto('./?page=chart&symbol=%5ERUT&tf=1D');
  const note = page.getByTestId('rut-volume-unverified');
  const ohlc = page.getByTestId('ohlc-header');
  for (const tf of ['1D', '1W', '1M']) {
    if (tf !== '1D') await page.getByRole('button', { name: `週期 ${tf}`, exact: true }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get('tf')).toBe(tf);
    await expect(ohlc).toHaveText(/O \d.*H \d.*L \d.*C \d/);
    await expect(note).toHaveText('量能無法驗證');
    await expect(page.locator('[data-legacy-volume], [data-volume-average]')).toHaveCount(0);
    await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
    await expect(page.locator('.chart-stage canvas').first()).toBeVisible();
  }
  expect(rutIntervals).not.toContain('5m');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);

  for (const symbol of ['IWM', '^GSPC']) {
    await page.goto(`./?page=chart&symbol=${encodeURIComponent(symbol)}&tf=1D`);
    await expect(ohlc).toHaveText(/O \d.*C \d/);
    await expect(note).toHaveCount(0);
    await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toContainText('股');
  }
});

test('[rut-volume] the Markets overview and full chart agree without hiding S&P 500 volume', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-10-08T21:00:00Z') });
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('https://edge.test/functions/v1/market-chart**', async (route) => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('quotes') || params.get('symbol') !== '^RUT') return route.fallback();
    const payload = yahooChart('^RUT', params.get('interval') ?? '1d');
    const volumes = payload.chart.result[0]!.indicators.quote[0]!.volume;
    volumes[volumes.length - 1] = 2_936_150_000;
    volumes[volumes.length - 2] = 0;
    return route.fulfill({ json: payload });
  });

  await page.goto('./?page=markets&market=us');
  const sp500 = page.getByRole('article', { name: '美國標普500', exact: true });
  await sp500.scrollIntoViewIfNeeded();
  await expect(sp500.locator('.mini-chart-canvas canvas').first()).toBeVisible();
  await expect(sp500.getByText('日 K · 成交量', { exact: true })).toBeVisible();

  const rut = page.getByRole('article', { name: '美國羅素2000', exact: true });
  await rut.scrollIntoViewIfNeeded();
  await expect(rut.locator('.mini-chart-canvas canvas').first()).toBeVisible();
  await expect(rut.getByText('MA21', { exact: false })).toBeVisible();
  await expect(rut.getByText('日 K · 量能無法驗證', { exact: true })).toBeVisible();
  await expect(rut.getByText('日 K · 成交量', { exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(page.viewportSize()!.width);

  await rut.getByRole('link', { name: '美國羅素2000，開啟完整圖表', exact: true }).click();
  await expect(page.getByTestId('ohlc-header')).toHaveText(/O \d.*C \d/);
  await expect(page.getByTestId('rut-volume-unverified')).toHaveText('量能無法驗證');
});
