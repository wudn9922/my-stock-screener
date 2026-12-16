import { test, expect } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite } from './mocks';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { MMS_ARCHIVE, MMS_ARCHIVE_PUBLISHED, MMS_NOW, mmsQuoteOnly } from '../tests/fixtures/mms-daily-gap';

test('MMS 1D never presents the previous candle as the new New York close', async ({ page }) => {
  await page.clock.install({ time: new Date(MMS_NOW * 1000) });
  await mockMarketLogin(page);
  await mockSite(page);
  let published = false;
  let rechecked = 0;
  await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => {
    const url = new URL(route.request().url());
    const csv = published ? MMS_ARCHIVE_PUBLISHED : MMS_ARCHIVE;
    if (url.pathname.endsWith('/index/us/MMS.json')) {
      if (url.searchParams.has('archive-reload')) rechecked++;
      return route.fulfill({ json: archiveIndexFixture('MMS', { 2026: csv }) });
    }
    if (url.pathname.endsWith('/us/MMS/2026.csv')) return route.fulfill({ contentType: 'text/csv', body: csv });
    return route.fallback();
  });
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (!params.get('quotes')?.split(',').includes('MMS')) return route.fallback();
    return route.fulfill({ json: { results: { MMS: mmsQuoteOnly() }, errors: {} } });
  });
  await page.goto('./?page=chart&symbol=MMS&tf=1D');
  const ohlc = page.getByTestId('ohlc-header');
  const pending = page.getByTestId('pending-stock-candle');
  await expect(pending).toContainText('紐約交易日 2026-12-15 的日 K 尚未取得，圖表與圖例至 2026-12-14');
  await expect(ohlc).toContainText('C 65.08');
  await expect(ohlc).not.toContainText('C 62.34');
  await expect.poll(() => rechecked).toBe(1);
  published = true;
  await page.reload();
  await expect(ohlc).toContainText('C 62.34');
  await expect(pending).toHaveCount(0);
  await expect(page.getByTestId('chart')).toBeVisible();
});
