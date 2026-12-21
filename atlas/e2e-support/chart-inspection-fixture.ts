import type { Page } from '@playwright/test';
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
