import { test, expect } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite } from './mocks';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';
import { MMS_ARCHIVE, MMS_ARCHIVE_PUBLISHED, mmsQuoteOnly } from '../tests/fixtures/mms-daily-gap';

test('MMS 1D never presents the previous candle as the new New York close', async ({ page }, info) => {
  await page.clock.install({ time: new Date(Date.parse('2026-12-16T00:31:00Z')) });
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
    const payload = mmsQuoteOnly();
    Object.assign(payload.chart.result[0]!.meta, { postMarketPrice: 61.01, postMarketTime: Date.parse('2026-12-16T00:30:00Z') / 1000 });
    return route.fulfill({ json: { results: { MMS: payload }, errors: {} } });
  });
  await page.goto('./?page=chart&symbol=MMS&tf=1D');
  const ohlc = page.getByTestId('ohlc-header');

  const pending = page.getByTestId('pending-stock-candle');
  const header = page.getByTestId('header-quote');
  await expect(pending).toContainText('紐約 12/15 報價 62.34，日 K 待同步。標頭與圖表至 12/14');
  await expect(ohlc).toContainText('C 65.08');
  await expect(header.locator('b')).toHaveText('65.08');
  await expect(header).toContainText('1.89');
  await expect(header).toHaveAttribute('title', '紐約交易日 2026-12-14 收盤');
  await expect(page.getByTestId('extended-quotes-toggle')).toHaveCount(0);
  await expect.poll(() => rechecked).toBe(1);
  await page.screenshot({ path: info.outputPath('mms-pending.png') });

  published = true;
  await page.reload();
  await expect(ohlc).toContainText('C 62.34');
  await expect(ohlc).toContainText('-2.74 (-4.21%)');
  await expect(header.locator('b')).toHaveText('62.34');
  await expect(header).toContainText('2.74 (-4.21%)');
  await expect(header).toHaveAttribute('title', '紐約交易日 2026-12-15 收盤');
  await expect(page.getByTestId('live-time')).toContainText('12/16 05:00 台北');
  await expect(page.getByTestId('extended-quotes-toggle')).toContainText('盤後 61.01');
  await expect(pending).toHaveCount(0);
  await expect(page.getByTestId('chart')).toBeVisible();
  await page.screenshot({ path: info.outputPath('mms-closed.png') });
});
