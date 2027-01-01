import { expect, type Page } from '@playwright/test';
import { settleLayout } from '../e2e-site/layout';
import { mockMarketLogin } from '../e2e-site/account-fixture';
import { mockSite, yahooChart } from '../e2e-site/mocks';

export async function chartExamples(page: Page) {
  await page.route(/^https:\/\//, route => route.abort());
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route(url => url.pathname.endsWith('/market-chart'), route => {
    const q = new URL(route.request().url()).searchParams;
    if (q.has('mexcMarket')) {
      const time = Array.from({ length: 100 }, (_, i) => 1772323200 + i * 86400);
      const open = time.map((_, i) => 100 + (i % 7)), high = open.map(v => v + 2);
      const low = open.map(v => v - 1), close = open.map(v => v + 1), vol = time.map(() => 25);
      return route.fulfill({ json: { success: true, code: 0, data: { time, open, high, low, close, vol } } });
    }
    if (q.get('symbol') === 'AMZN' && q.get('interval') === '1d') {
      const data = yahooChart('AMZN', '1d'), r = data.chart.result[0]!;
      // Loaded history has an old split but the visible window does not.
      const date = r.timestamp[0]!;
      Object.assign(r, { events: { splits: { [date]: { date, numerator: 2, denominator: 1, splitRatio: '2:1' } } } });
      return route.fulfill({ json: data });
    }
    return route.fallback();
  });
}

/** A Taiwan candle can paint before security classification, valuation and the
 * quote fill the header. Its height then changes independently of any gesture.
 * Wait for a quoted index or the full 2330 header before measuring the plot. */
export async function settleTaiwanInspectionHeader(page: Page, kind: 'stock' | 'index' = 'stock') {
  const quote = page.getByTestId('header-quote');
  await expect(quote.locator('b')).toHaveText(/\d/);
  await expect(quote).not.toContainText('報價載入中…');
  if (kind === 'stock') await expect(page.getByTestId('valuation').locator('dd')).toHaveText([/\d/, /\d/]);
  await settleLayout(page);
  // Native autoSize floors the host height to an even CSS pixel, then paints.
  // In WebKit the new header can already be visible while the native table
  // still has the old height. Wait for that resize, not a guessed frame count.
  await expect.poll(() => page.locator('.chart-host').evaluate(host => {
    const height = host.getBoundingClientRect().height;
    const table = host.querySelector<HTMLTableElement>('.tv-lightweight-charts table');
    return height > 0 && table?.style.height === `${2 * Math.floor(height / 2)}px`;
  }), { message: 'native candle table has fitted the settled Taiwan header' }).toBe(true);
}
