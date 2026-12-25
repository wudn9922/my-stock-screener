import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite } from './mocks';

// Keep only the explicit 390px success screenshot for this layout change.
test.use({ screenshot: 'off' });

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

test('[P10-READER] US breakout achievement-rate warning shows both methods, history and fits the phone', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await mockSite(page);
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ json: payload }));
  await page.goto('./?page=markets&market=us');
  const card = page.getByTestId('breakout-warning-card');
  await expect(card).toBeVisible();
  if (await page.evaluate(() => matchMedia('(max-width: 1099px)').matches)) {
    await expect(card.locator('.bw-summary')).toContainText('1／2 項偏低');
    await card.locator('.bw-summary').click();
  }
  await expect(card.locator('.bw-method')).toHaveCount(2);
  await expect(card.locator('.bw-method[data-state="low"]')).toContainText('已連續 10 個交易日');
  await expect(card.locator('.bw-method[data-state="normal"]')).toContainText('未偏低');
  await expect(card.locator('.bw-method[data-state="normal"]')).toContainText('P10.9');
  await expect(card).toContainText('過去 9 次提醒，40 個交易日內大盤跌 7% 以上 4 次');
  await expect(card).toContainText('不是賣出訊號');
  const combined = card.locator('.bw-method[data-state="low"]');
  await combined.getByText('歷次提醒', { exact: true }).click();
  await expect(combined.getByRole('row', { name: /2023-03-29/ })).toHaveAttribute('data-hit', 'false');
  await expect(combined.getByRole('row', { name: /2023-03-29/ })).toContainText('+0.11%');
  await combined.getByText('歷次提醒', { exact: true }).click();
  const chart = combined.getByRole('img', { name: /合併圖/ });
  await expect(chart).toHaveAttribute('data-chart-bands', '10');
  await expect(chart).toHaveAttribute('data-chart-series', /指數:left\|分位:right\|P10 門檻:right/);
  await expect(chart.locator('canvas').first()).toBeVisible();
  const count = combined.getByLabel('顯示資料點數');
  await expect(count).toHaveText('300');
  await combined.getByRole('button', {name:'放大圖表'}).click();
  await expect.poll(async () => Number(await count.textContent())).toBeLessThan(300);
  const zoomed = Number(await count.textContent());
  await combined.getByRole('button', {name:'縮小圖表'}).click();
  await expect.poll(async () => Number(await count.textContent())).toBeGreaterThan(zoomed);
  await combined.getByRole('button', {name:'重設'}).click();
  await expect(count).toHaveText('300');
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('a missing warning file leaves a quiet status line', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ status: 404, body: '' }));
  await page.goto('./?page=markets&market=tw');
  await expect(page.getByTestId('breakout-warning-card')).toContainText('尚未產生');
});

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

test('v2 Taiwan warning: active day, context, expandable tables and contained horizontal scrolling', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  if (info.project.name === 'iphone-webkit') await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ json: v2Payload }));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByTestId('breakout-warning-card');
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute('data-ready', '');
  if (await card.locator('.bw-summary').isVisible()) {
    await expect(card.locator('.bw-summary')).toContainText('1／1 項提醒中');
    await card.locator('.bw-summary').click();
  }
  await expect(card.locator('.bw-score')).toContainText('風險升高');
  await expect(card.locator('.bw-method-head')).toContainText('第 20／20 天');
  await expect(card.locator('.bw-context')).toContainText('過冷 −33%');
  await expect(card.locator('.bw-context')).toContainText('不熱不冷 P80');
  await expect(card.locator('.bw-context')).toContainText('−13.8%');
  await expect(card.locator('.bw-day-table tr[data-current]')).toHaveCount(1);
  await expect(card.locator('.bw-day-table tr[data-current]')).toContainText('第 11 天');
  await expect(card.locator('.bw-day-table tr[data-current]')).toContainText('4/8');
  await expect(card.locator('.bw-day-table tfoot')).toContainText('12.5%');
  for (const title of ['依提醒開始時的狀態分組', '2007 年起：大盤已跌深時，融資冷不冷的差別', '歷次提醒']) {
    const summary = card.locator('summary').filter({ hasText: title });
    await expect(summary).toBeVisible();
    await expect(summary.locator('..')).not.toHaveAttribute('open', '');
    await summary.click();
    await expect(summary.locator('..')).toHaveAttribute('open', '');
  }
  await expect(card.locator('.bw-episodes')).toContainText('過熱 P97');
  await expect(card.locator('.bw-episodes tr[data-hit="pending"]')).toContainText('曾轉：未知');
  await expect(card.locator('.bw-episodes tr[data-hit="pending"]')).toContainText('第 40 天：未知');
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (page.viewportSize()!.width <= 420) {
    const scrolls = card.locator('.bw-table-scroll');
    await expect(scrolls).toHaveCount(4);
    for (const scroll of await scrolls.all()) {
      const size = await scroll.evaluate(el => ({ width: el.clientWidth, scroll: el.scrollWidth, mode: getComputedStyle(el).overflowX }));
      expect(size.mode).toBe('auto');
      expect(size.width).toBeGreaterThan(0);
      const wide = await scroll.evaluate(el => !!el.querySelector('.bw-day-table') || !!el.closest('.bw-episodes'));
      if (wide) expect(size.scroll).toBeGreaterThan(size.width);
      // The smaller group tables may naturally fit; all four must contain any overflow.
      if (size.scroll > size.width) {
        await scroll.evaluate(el => { el.scrollLeft = el.scrollWidth; });
        expect(await scroll.evaluate(el => el.scrollLeft)).toBeGreaterThan(0);
        await scroll.evaluate(el => { el.scrollLeft = 0; });
      }
    }
    expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  }
  if (info.project.name === 'iphone-webkit' && process.env.ATLAS_BREAKOUT_SCREENSHOT === '1') {
    await card.getByRole('region', { name: '提醒天數統計' }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('breakout-warning-v2-390.png'), scale: 'css' });
  }
  expect(errors).toEqual([]);
});

test('v2 US warning: recovered active method, expired still-low method, no financing fields', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ json: v2Payload }));
  await page.goto('./?page=markets&market=us');
  const card = page.getByTestId('breakout-warning-card');
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute('data-ready', '');
  if (await card.locator('.bw-summary').isVisible()) await card.locator('.bw-summary').click();
  await expect(card.locator('.bw-score')).toContainText('1／2 項提醒中');
  const active = card.locator('[data-method="swing"]'), expired = card.locator('[data-method="ema20"]');
  await expect(active).toHaveAttribute('data-state', 'low');
  await expect(active).toContainText('第 20／40 天');
  await expect(active).toContainText('已回升');
  await expect(expired).toHaveAttribute('data-state', 'normal');
  await expect(expired).toContainText('提醒期已結束');
  await expect(expired).toContainText('仍偏低');
  await expect(active.locator('.bw-context')).toContainText('−13.8%');
  await expect(card.locator('.bw-context').filter({ hasText: '融資' })).toHaveCount(0);
  await expect(card.locator('.bw-groups')).toHaveCount(0);
  await active.locator('.bw-episodes summary').click();
  await expect(active.locator('.bw-episodes')).not.toContainText('融資（開始時）');
  await expect(active.locator('.bw-episodes')).toContainText('離 60 日高點');
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});


test('Taiwan snapshot date and low percentile do not imply a live warning', async ({ page }) => {
  await mockSite(page);
  const tw = v2Payload.markets.tw;
  const { ema20 } = tw.methods;
  const asOf = '2026-12-04';
  const latest = { ...ema20.latest, date: asOf, pct: 4.4, active: false, episodeDay: 23, episodeStart: '2026-11-04' };
  const snapshot = { ...v2Payload, generatedAt: '2026-12-05T01:00:00Z', markets: {
    tw: { ...tw, asOf, methods: { ema20: { ...ema20, latest, rows: [...ema20.rows.slice(0, -1), latest] } },
      closes: [...tw.closes.slice(0, -1), { date: asOf, close: tw.closes.at(-1)!.close }] },
  } };
  await page.clock.setFixedTime(new Date('2026-12-07T01:15:00Z'));
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ json: snapshot }));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByTestId('breakout-warning-card');
  await expect(card).toHaveAttribute('data-ready', '');
  const summary = card.locator('.bw-summary');
  if (await summary.isVisible()) {
    await expect(summary).toContainText('資料日 2026/12/04');
    await expect(summary).toContainText('提醒期已結束，目前達成率仍偏低');
    await summary.click();
  }
  await expect(card.locator('.bw-score')).toContainText('提醒期已結束，目前達成率仍偏低');
  const dates = card.locator('.bw-label time, .bw-context time');
  await expect(dates).toHaveText(['11/04', '2026/12/04']);
  await expect(dates.first()).toHaveAttribute('datetime', '2026-11-04');
  for (const date of await dates.all()) {
    expect(await date.evaluate(element => {
      const range = document.createRange();
      range.selectNodeContents(element);
      const bounds = element.parentElement!.getBoundingClientRect();
      const rects = range.getClientRects();
      return rects.length === 1 && rects[0]!.left >= bounds.left - 1 && rects[0]!.right <= bounds.right + 1;
    })).toBe(true);
  }
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await expect(card.locator('.bw-score')).not.toContainText('0／1 項提醒中');
  await expect(card.locator('.bw-method-head')).toContainText('上次提醒 11/04 開始，至資料日已過 23 個交易日，提醒期已結束');
  await expect(card.locator('.bw-method-head')).toContainText('目前達成率仍偏低（P4.4）');
  await expect(card.locator('.bw-context')).toContainText('資料日 2026/12/04');
  await expect(card.locator('.bw-values')).toContainText('偏低門檻：≤ P10');
  await expect(card).not.toContainText('今天');
  await expect(card).not.toContainText('≤ P10 提醒');
});

test('[P10-READER] retained warning explains the actual data day; a fresh warning has no retention notice', async ({ page }) => {
  await mockSite(page);
  let retained = true;
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ json: {
    ...payload, generatedAt: '2026-12-22T10:04:09Z', markets: { us: {
      ...payload.markets.us,
      asOf: retained ? '2026-12-18' : '2026-12-21',
      ...(retained ? { update: { status: 'retained', reason: '美股覆蓋不足，沿用 2026-12-18（US current stocks 4880/5452 below 90%）',
        checkedAt: '2026-12-22T10:04:09Z' } } : {}),
    } },
  } }));
  await page.goto('./?page=markets&market=us');
  const card = page.getByTestId('breakout-warning-card');
  const message = card.locator('.bw-retained');
  await expect(message).toBeVisible();
  await expect(message).toHaveText('沿用 12/18 的資料：這次美股資料不夠完整');
  await expect(message.locator('time')).toHaveAttribute('datetime', '2026-12-18');
  await expect(card).not.toContainText('4880/5452');

  retained = false;
  await page.reload();
  await expect(card.locator('time[datetime="2026-12-21"]').filter({ visible: true })).toBeVisible();
  await expect(message).toHaveCount(0);
});

test('TW breakout card shows the retail leveraged ETF line without opening the detail; US does not', async ({ page }) => {
  await mockSite(page);
  const market = payload.markets.us;
  await page.route('**/my-stock-screener/report/breakout-warning.json', route => route.fulfill({ json: { ...payload, markets: { tw: market, us: market } } }));
  await page.route('**/my-stock-screener/report/retail-leverage.json', route => route.fulfill({ json: {
    version: 1, asOf: '2026-12-22', params: { sumDays: 20, percentileWindow: 504, hotPercentile: 95, horizonDays: 40, drawdown: .07 },
    latest: { date: '2026-12-22', netBuy: 57_000_000_000, pct: 97.2, hot: true, hotDays: 3 },
    stats: { episodes: 13, hits: 7, baseHitRate: .2056, list: [] } } }));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByTestId('breakout-warning-card');
  const line = card.locator('.bw-retail');
  await expect(line.locator('summary')).toContainText('散戶正二買超：過熱 · 近兩年 P97');
  // WebKit reports the 44px row as 43.99998 because of its fractional page offset.
  expect(Math.round((await line.locator('summary').boundingBox())!.height * 100) / 100).toBeGreaterThanOrEqual(44);
  await line.locator('summary').click();
  await expect(line).toContainText('過去 13 次過熱');
  await expect(line.getByText('不是買進或賣出訊號')).toBeVisible();
  expect(await card.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.goto('./?page=markets&market=us');
  await expect(card).toHaveAttribute('data-ready', '');
  await expect(line).toHaveCount(0);
});
