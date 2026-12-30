import { expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite } from './mocks';
import { settleLayout } from './layout';

test.use({ deviceScaleFactor: 2 });
const fixture = (name: string) => readFileSync(new URL('../tests/fixtures/' + name, import.meta.url), 'utf8');
const params = { windowDays: 21, observationDays: 5, minSignals: 15, rule: 'hold5', percentileWindow: 504, percentileMinValid: 252,
  lowPercentile: 10, horizonDays: 40, drawdown: 0.07, episodeGapDays: 20, jumpLimit: 0.3 };
const days = Array.from({ length: 300 }, (_, i) => new Date(Date.UTC(2025, 8, 1) + i * 86_400_000).toISOString().slice(0, 10));
function method(label: string, lowFrom: number) {
  const rows = days.map((date, i) => {
    if (lowFrom === 400 && i === 24) return { date, rate: .5915, n: 71, pct: 10, low: false };
    if (lowFrom === 400 && i === days.length - 1) return { date, rate: .5, n: 400 + i, pct: 10.9, low: false };
    const pct = i < 20 ? null : i >= lowFrom ? 3 : 20 + (i % 60);
    return { date, rate: 0.5, n: 400 + i, pct, low: pct !== null && pct <= 10 };
  });
  const lowDays = rows.length - lowFrom > 0 ? rows.length - lowFrom : 0;
  return { label, rows, latest: { ...rows.at(-1)!, lowDays },
    stats: { episodes: 9, hits: 4, avgDrawdown: -0.068, baseHitRate: 0.2016, baseAvgDrawdown: -0.0432, pending: 0,
      list: [{ date: '2022-03-15', rate: 0.6667, pct: 4.8, drawdown: -0.0783, hit: true },
        { date: '2023-03-29', rate: .4396, pct: 9.7, drawdown: .0011, hit: false }] } };
}
const payload = { version: 1, generatedAt: '2026-11-20T00:00:00Z', params, markets: {
  us: { asOf: days.at(-1), index: { symbol: '^GSPC', name: 'S&P 500' }, stocks: 5389, failedStocks: 0, note: null,
    methods: { swing: method('突破波段前高', 400), ema20: method('突破20EMA', 290) },
    closes: days.map((date, i) => ({ date, close: 6000 + 4 * i })) },
} };

const v2Stats = (legacy: ReturnType<typeof method>['stats'], tw: boolean) => ({
  ...legacy,
  byDay: [
    { day: 1, n: 12, hit7: 5, retest: 4, bearSwingAny: 6, bearSwingDay40: 3, bearTrend: 2 },
    { day: 11, n: 8, hit7: 4, retest: 3, bearSwingAny: 5, bearSwingDay40: 2, bearTrend: 1 },
    { day: 21, n: 0, hit7: 0, retest: 0, bearSwingAny: 0, bearSwingDay40: 0, bearTrend: 0 },
  ],
  base: { n: 500, hit7Rate: 0.25, retestRate: 0.125, bearSwingAnyRate: 0.4, bearSwingDay40Rate: 0.2, bearTrendRate: 0.05 },
  ...(tw ? { byStart: [{ group: 'hot', n: 3, hit7: 2, retest: 1, bearSwingDay40: 1 }] } : {}),
  list: [
    { ...legacy.list[0]!, retest: true, bearSwingAny: true, bearSwingDay40: false, bearTrend: false, fromHigh60: -0.138,
      margin: tw ? { heatPct: 97, coldMdd: -0.01, state: 'hot' } : null },
    { date: '2026-06-01', rate: 0.5, pct: 3, drawdown: null, hit: null, retest: null, bearSwingAny: false,
      bearSwingDay40: null, bearTrend: null, fromHigh60: null, margin: null },
  ],
});
function v2Method(label: string, lowFrom: number, active: boolean, episodeDay: number, tw: boolean) {
  const legacy = method(label, lowFrom);
  return { ...legacy, latest: { ...legacy.latest, active, episodeDay, episodeStart: days[280] }, stats: v2Stats(legacy.stats, tw) };
}
const v2Payload = { ...payload, params: { ...params, activeDays: { tw: 20, us: 40 } }, markets: {
  tw: { ...payload.markets.us, index: { symbol: '^TWII', name: '加權指數' },
    methods: { ema20: v2Method('突破20EMA', 290, true, 20, true) },
    context: { fromHigh60: -0.138, margin: { heatPct: 80, coldMdd: -0.01, state: 'neutral' },
      byMethod: { ema20: { fromHigh60: -0.15, margin: { heatPct: 10, coldMdd: -0.33, state: 'cold' } } } },
    longHistory: [{ fromHigh: 'between-15-and-10', marginCold: true, n: 6, hit7: 2, retest: 1, bearSwingDay40: 1 }],
  },
  us: { ...payload.markets.us,
    methods: { swing: v2Method('突破波段前高', 400, true, 20, false), ema20: v2Method('突破20EMA', 290, false, 41, false) },
    context: { fromHigh60: -0.138, margin: null,
      byMethod: { swing: { fromHigh60: -0.15, margin: null }, ema20: { fromHigh60: null, margin: null } } },
  },
} };


function breakouts() {
  const report = JSON.parse(fixture('breakouts/breakouts.sample.json'));
  for (const key of ['tw', 'us']) {
    const market = report.markets[key];
    market.currentRegime = 'weak';
    for (const cohort of Object.values<any>(market.windows)) for (const stats of Object.values<any>(cohort.strategies)) if (stats.comparison) {
      const group = { comparison: stats.comparison, returnN: stats.maturedN, medianReturn: stats.medianReturn };
      stats.byRegime = { weak: group, medium: group, strong: group, unclassifiedN: 0 };
    }
  }
  return report;
}
for (const width of [390, 1440]) {
  const height = width === 390 ? 844 : 900;
  test('warrants ' + width, async ({ page }, info) => {
    const DAY = '2026-11-27', now = Date.parse(DAY + 'T11:20:00+08:00');
    await page.setViewportSize({ width, height });
    await page.clock.install({ time: now });
    await mockMarketLogin(page); await mockSite(page);
    await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: fixture('market-calendar.json') }));
    const warrants = Array.from({ length: 12 }, (_, i) => { const code = String(66186 + i).padStart(6, '0');
      return { code, symbol: code + '.TW', name: '測試權證 ' + code, type: 'call', strikePrice: 1285.7, exerciseRatio: 0.01,
        expiryDate: '2027-01-12', lastTradingDate: '2027-01-12', issuer: '測試券商', market: 'TWSE' }; });
    await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: { version: 1, underlying: '2330.TW', asOf: { TWSE: '2026-11-26', TPEx: '2026-11-26' }, warrants } }));
    await page.route('**/functions/v1/market-chart**', route => {
      const symbols = new URL(route.request().url()).searchParams.get('warrantQuotes')?.split(',');
      if (!symbols) return route.fallback();
      return route.fulfill({ json: { asOf: now / 1000, source: 'twse-mis', session: 'regular', results: Object.fromEntries(symbols.map((s, i) =>
        [s, { status: 'available', bid: 0.6 + i / 100, ask: 0.62 + i / 80, bidSize: 10, askSize: 10, quoteTime: now / 1000 }])) } });
    });
    await page.goto('./?page=warrants&symbol=2330.TW');
    await expect(page.getByText(/12 檔/).filter({ visible: true }).first()).toBeVisible();
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath('warrants-' + width + '.png') });
  });
  test('rates ' + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page, { report: 'missing' });
    await page.route('**/report/rates.json', route => route.fulfill({ contentType: 'application/json', body: fixture('rates/rates.sample.json') }));
    await page.route('**/report/rates-history.json', route => route.fulfill({ contentType: 'application/json', body: fixture('rates/rates-history.sample.json') }));
    await page.goto('./?page=world');
    await expect(page.getByText(/Atlas 快照/)).toBeVisible();
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath('rates-' + width + '.png') });
  });
  test('world ' + width, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page);
    await page.goto('./?page=world&view=indices');
    const table = page.getByRole('region', { name: '世界指數表現' });
    await expect(table).toBeVisible();
    await table.evaluate(node => node.scrollIntoView({ block: 'start' }));
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath('world-' + width + '.png') });
  });
  test('markets ' + width, async ({ page }, info) => {
    // Tall enough to hold one whole card.
    await page.setViewportSize({ width, height: 3200 });
    await mockSite(page);
    await page.route('**/report/market-warnings.json', route => route.fulfill({ contentType: 'application/json', body: fixture('market-warnings.sample.json') }));
    await page.route('**/report/breakout-warning.json', route => route.fulfill({ json: v2Payload }));
    await page.route('**/report/breakouts-history.json', route => route.fulfill({ json: { version: 1, intervalDays: 20, snapshots: [] } }));
    await page.route('**/report/breakouts.json', route => route.fulfill({ json: breakouts() }));
    await page.goto('./?page=markets&market=tw');
    const cards = { warning: page.getByRole('region', { name: '多頭末期警示', exact: true }), rate: page.getByTestId('breakout-warning-card'), breakout: page.locator('section.breakout-card') };
    for (const [name, card] of Object.entries(cards)) {
      await expect(card).toBeVisible();
      const summary = card.locator('.mw-summary[aria-expanded=false], .bw-summary[aria-expanded=false]');
      await page.waitForTimeout(500);
      if (await summary.count() && await summary.first().isVisible()) await summary.first().click();
      await card.evaluate(node => node.scrollIntoView({ block: 'start' }));
      await settleLayout(page);
      await page.waitForTimeout(600);
      await card.screenshot({ path: info.outputPath(name + '-' + width + '.png') });
    }
  });
}
