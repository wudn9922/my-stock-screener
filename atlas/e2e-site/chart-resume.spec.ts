import { expect, test, type Page } from '@playwright/test';
import { chooseDrawingTool } from '../e2e/drawing-picker-helper';
import { openStockMenu } from '../e2e/site-helpers';
import { mockMarketLogin } from './account-fixture';
import { archives } from './archive-fixture';
import { buildReport, mockSite } from './mocks';

test.use({ screenshot: 'off' });

async function returnToPage(page: Page) {
  await page.evaluate(() => {
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('online'));
  });
}

test('[chart-resume] interrupted archive read recovers the same open weekly chart', async ({ page }) => {
  await mockSite(page);
  await archives(page, ['NVDA']);
  const index = '**/kline-archive/index/us/NVDA.json';
  let requests = 0;
  await page.route(index, async route => {
    if (++requests > 1) return route.fallback();
    // The application cancels its real archive fetch on pagehide.
    await page.evaluate(() => window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true })));
    await route.abort();
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1W');
  const retry = page.locator('.chart-loading').getByRole('button', { name: '重試', exact: true });
  await expect(retry).toBeVisible();
  const documentBefore = await page.evaluateHandle(() => document);
  await returnToPage(page);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(retry).toHaveCount(0);
  await expect(page).toHaveURL(/symbol=NVDA&tf=1W$/);
  expect(await documentBefore.evaluate(original => original === document)).toBe(true);
  expect(requests).toBe(2);
});

test('[chart-resume] persistent history failure remains manually retryable', async ({ page, context }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  let requests = 0;
  let fail = true;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === 'NVDA' &&
    url.searchParams.get('interval') === '15m', route => {
    requests++;
    return fail ? route.fulfill({ status: 503, body: 'temporarily unavailable' }) : route.fallback();
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await chooseDrawingTool(page, '水平線');
  const chart = page.getByTestId('chart');
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width * .45, box.y + box.height * .4);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * .5, box.y + box.height * .42, { steps: 5 });
  await page.mouse.up();
  await expect(page.getByRole('toolbar', { name: '所選畫線操作' })).toBeVisible();
  await page.getByRole('button', { name: '取消選取', exact: true }).click();
  await page.getByRole('button', { name: '週期 15m', exact: true }).click();
  const retry = page.locator('.chart-loading').getByRole('button', { name: '重試', exact: true });
  await expect(retry).toBeVisible();
  const initial = requests;
  await context.setOffline(true);
  await context.setOffline(false);
  await expect.poll(() => requests).toBe(initial + 1);
  await expect(retry).toBeVisible();
  await returnToPage(page);
  fail = false;
  await retry.click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  expect(requests).toBe(initial + 2);
  await expect(page).toHaveURL(/symbol=NVDA&tf=15m$/);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openStockMenu(page);
  await expect(page.locator('.chart-status').filter({ visible: true })).toContainText('畫線 1 條');
});

test('[chart-resume] returning recovers a failed market card and keeps the healthy chart zoom', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page, { report: buildReport(3) });
  let endOutage!: () => void;
  const outage = new Promise<void>(resolve => { endOutage = resolve; });
  let requests = 0;
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '^TWOII',
    async route => {
      if (++requests > 1) return route.fallback();
      await outage;
      await route.fulfill({ status: 503 });
    });
  await page.goto('./?page=markets&market=tw');
  const healthy = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const failed = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true }).locator('.mini-chart');
  await healthy.getByRole('button', { name: '放大圖表' }).click();
  await expect(healthy.getByLabel('顯示 K 線根數')).toHaveText('87');
  const canvas = await healthy.locator('canvas').first().elementHandle();
  await failed.scrollIntoViewIfNeeded();
  await expect.poll(() => requests).toBe(1);
  // Some browsers deliver the old fetch rejection after the foreground event.
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  endOutage();
  await expect(failed).toHaveAttribute('data-status', 'ready');
  expect(await canvas!.evaluate(original => original.isConnected)).toBe(true);
  await expect(healthy.getByLabel('顯示 K 線根數')).toHaveText('87');
  expect(requests).toBe(2);
});

test('[chart-resume] a long market page recovers only visible cards with bounded parallel reads', async ({ page }) => {
  await mockMarketLogin(page);
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { name: string; symbol: string }[] }[]).find(m => m.key === 'us')!;
  market.indices = Array.from({ length: 12 }, (_, i) => ({ ...market.indices[0]!, symbol: `TEST${i}`, name: `Index ${i}` }));
  await mockSite(page, { report });
  let recovering = false;
  let inFlight = 0;
  let peak = 0;
  const recovered: string[] = [];
  await page.route(url => url.pathname.endsWith('/market-chart') && !!url.searchParams.get('symbol')?.startsWith('TEST'),
    async route => {
      if (!recovering) return route.fulfill({ status: 503 });
      recovered.push(new URL(route.request().url()).searchParams.get('symbol')!);
      peak = Math.max(peak, ++inFlight);
      try {
        // Keep the reads overlapping so bursts of simultaneous retries are observable.
        await new Promise(resolve => setTimeout(resolve, 100));
        await route.fallback();
      } finally { inFlight--; }
    });
  await page.goto('./?page=markets&market=us');
  const cards = page.locator('.index-card .mini-chart');
  await expect(cards).toHaveCount(12);
  for (let i = 0; i < 12; i++) {
    await cards.nth(i).scrollIntoViewIfNeeded();
    await expect(cards.nth(i)).toHaveAttribute('data-status', 'error');
  }
  await expect(cards.first()).not.toBeInViewport();
  recovering = true;
  await returnToPage(page);
  await expect(cards.last()).toHaveAttribute('data-status', 'ready');
  expect(recovered).not.toContain('TEST0');
  await cards.first().scrollIntoViewIfNeeded();
  await expect(cards.first()).toHaveAttribute('data-status', 'ready');
  expect(recovered.filter(symbol => symbol === 'TEST0')).toHaveLength(1);
  expect(peak).toBeLessThanOrEqual(2);
});
