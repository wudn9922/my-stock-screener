import type { Page } from '@playwright/test';
import { mockMarketLogin } from '../e2e-site/account-fixture';
import { buildReport, mockSite, yahooChart } from '../e2e-site/mocks';

/** Index levels of a real length (38,xxx.xx, 6,9xx.xx) and three averages: what a phone's
 * axis and legend must fit. Synthetic prices. */
const LEVEL: Record<string, number> = { '^TWII': 38_667.49, '^TWOII': 290.92, '^GSPC': 6_900.55 };
/** Source quantity, shares and shares: about 435萬, 95萬張 and 45億股 a day. */
const VOLUME: Record<string, number> = { '^TWII': 3_700_000, '^TWOII': 960_000_000, '^GSPC': 4_400_000_000 };
export async function indexCharts(page: Page, { day = '2026-10-08', zeroVolume = false } = {}) {
  const shiftSeconds = (Date.parse(day) - Date.UTC(2026, 9, 8)) / 1000;
  await mockMarketLogin(page);
  const row = (ticker: string, ma1: number, ma2: number, ma3: number) => ({ ticker, ma1, ma2, ma3, ma4: 0, timeframe_mas: null });
  await mockSite(page, { report: buildReport(3), indexMas: [row('^TWII', 23, 29, 62), row('^TWOII', 23, 29, 62), row('^GSPC', 20, 60, 120)] });
  await page.route('**/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams, symbol = query.get('symbol') ?? '';
    if (query.has('quotes') || !LEVEL[symbol]) return route.fallback();
    const raw = yahooChart(symbol, query.get('interval') ?? '1d'), row = raw.chart.result[0]!;
    const scale = LEVEL[symbol] / row.meta.regularMarketPrice;
    const to = (value: number) => Number((value * scale).toFixed(2));
    for (const quote of row.indicators.quote) {
      for (const field of ['open', 'high', 'low', 'close'] as const) quote[field] = quote[field].map(to);
      quote.volume = quote.volume.map((_, index) => zeroVolume ? 0 : VOLUME[symbol]! * (1 + index % 7 / 40));
    }
    if (shiftSeconds) {
      row.timestamp = row.timestamp.map(time => time + shiftSeconds);
      row.meta.regularMarketTime += shiftSeconds;
    }
    row.meta.regularMarketPrice = to(row.meta.regularMarketPrice);
    row.meta.chartPreviousClose = to(row.meta.chartPreviousClose);
    return route.fulfill({ json: raw });
  });
}
