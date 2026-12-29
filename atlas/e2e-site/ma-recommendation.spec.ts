import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { accessEnvelope } from './account-fixture';
import { readFileSync } from 'node:fs';
import { closeStockMenu, openStockMenu } from '../e2e/site-helpers';
import { archives } from './archive-fixture';
import { researchFixtureBody } from './research-fixtures';
import { researchDrawingSymbol } from '../src/market-data/researchIdentity';

// Shape written by ma-selector scripts/build_recommendations.py (synthetic values).
const recommendation = {
  version: 1,
  ticker: '2330.TW',
  kind: 'SMA',
  asof: '2026-10-17',
  bars: 1210,
  limited: false,
  referenceAsof: '2026-10-01',
  suitability: { short: 66.4, long: 99.4 },
  ranges: [
    { key: 'short', label: '短期', min: 15, max: 33, windowYears: 1, final: 24, best: 70.2, candidates: [
      { period: 20, score: 70.2, sarReturn: 0.12, sarDrawdown: -0.08, sarWinRate: 0.5, sarTrades: 10 },
      { period: 24, score: 69.1, sarReturn: 0.153, sarDrawdown: -0.05, sarWinRate: 0.6, sarTrades: 8 },
    ] },
    { key: 'medium', label: '中期', min: 34, max: 45, windowYears: 2, final: 38, best: 60, candidates: [{ period: 38, score: 60, sarReturn: 0.3, sarDrawdown: -0.1, sarWinRate: 0.4, sarTrades: 12 }] },
    { key: 'long', label: '長期', min: 46, max: 110, windowYears: 3, final: 89, best: 99, candidates: [{ period: 89, score: 99, sarReturn: -0.02, sarDrawdown: -0.2, sarWinRate: 0.3, sarTrades: 6 }] },
  ],
};

async function mockLine(page: Page) {
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'userAgent', { get: () => 'Mozilla/5.0 Line/14.0.0' });
    (globalThis as unknown as { liff: unknown }).liff = {
      init: async () => {},
      isLoggedIn: () => true,
      getIDToken: () => 'test-token',
      getDecodedIDToken: () => ({ sub: `U${'0'.repeat(32)}`, exp: Date.now() / 1000 + 3600 }),
    };
  });
  const saves: Record<string, unknown>[] = [];
  const stocks: { id: number; ticker: string; group_id: string; ma1: number; ma2: number; ma3: number; ma4: number; timeframe_mas?: unknown }[] = [];
  await page.route('**/functions/v1/user-settings', async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    expect(body.idToken).toBe('test-token');
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (body.action === 'stocks.save') {
      saves.push(body);
      const mas = body.mas as number[];
      const stock = { id: 7, ticker: String(body.ticker), group_id: String(body.groupId), ma1: mas[0] ?? 0, ma2: mas[1] ?? 0, ma3: mas[2] ?? 0, ma4: mas[3] ?? 0,
        timeframe_mas: body.timeframeMas === undefined ? stocks[0]?.timeframe_mas ?? null : body.timeframeMas };
      stocks.splice(0, stocks.length, stock);
    }
    const data =
      body.action === 'stocks.list'
        ? stocks
        : body.action === 'stocks.save'
          ? [{ id: 7 }]
          : [];
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ok: true, data }) });
  });
  return { saves, stocks };
}

test('chart shows the recommendation, applies it on the daily chart and the daily SMAs auto-save as the stock parameters', async ({ page }) => {
  await mockSite(page);
  const { saves, stocks } = await mockLine(page);
  await page.route('**/my-stock-screener/report/ma-selector/2330.TW.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(recommendation) }),
  );
  await page.goto('./?page=chart&symbol=2330.TW&tf=1W');
  const card = page.getByTestId('ma-recommendation');
  const toggle = page.getByTestId('ma-recommendation-toggle');
  // Recommendations and volatility share the stock view control group.
  // Hidden also matches an element not yet mounted; wait for the lazy chart header before measuring it.
  // Phone/tablet: recommendations and volatility are rows of the header's 更多 (⋯) menu.
  await openStockMenu(page);
  const compact = await page.getByTestId('stock-more-toggle').isVisible();
  await expect(toggle).toBeVisible();
  await expect(page.getByTestId('valuation')).toBeVisible();
  await expect(card).toBeHidden();
  await expect(toggle).toBeVisible();
  await settleLayout(page);
  const row = await page.evaluate(() => {
    const tools = document.querySelector('[data-testid="ma-recommendation-toggle"]')!.getBoundingClientRect();
    const tabs = document.querySelector('[data-testid="stock-tab-research"]')!.getBoundingClientRect();
    return {
      tops: ['volatility-toggle', 'ma-recommendation-toggle', 'stock-tab-volume']
        .map(id => document.querySelector(`[data-testid="${id}"]`)!.getBoundingClientRect().top),
      tabsOverlap: Math.max(0, Math.min(tools.right, tabs.right) - Math.max(tools.left, tabs.left)) *
        Math.max(0, Math.min(tools.bottom, tabs.bottom) - Math.max(tools.top, tabs.top)),
      overflow: document.scrollingElement!.scrollWidth - innerWidth,
    };
  });
  if (compact) {
    await expect(page.locator('.ws-more-list').getByTestId('ma-recommendation-toggle')).toBeVisible();
    await expect(page.locator('.ws-more-list').getByTestId('volatility-toggle')).toBeVisible();
  } else {
    expect(Math.max(...row.tops) - Math.min(...row.tops)).toBeLessThanOrEqual(12);
    expect(row.tabsOverlap).toBe(0);
  }
  expect(row.overflow).toBeLessThanOrEqual(0);

  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await page.locator('.ws-ma-timeframes > .help-disclosure > summary').click();
  await expect(card.locator('dd')).toHaveText('短 24（69） · 中 38（60） · 長 89（99）');
  await expect(card.locator('.ws-ma-reco-status').filter({ hasText: /^日線至/ })).toHaveText('日線至 2026-10-17');
  await expect(card.getByRole('button', { name: '套用 SMA 20', exact: true })).toHaveText('20（70）');
  await expect(card.getByRole('button', { name: '套用 SMA 24', exact: true })).toHaveText('★24（69）');
  const explanation = card.locator('.help-disclosure');
  await expect(explanation.locator('.help-disclosure-body')).toBeHidden();
  await explanation.locator('summary').click();
  await expect(explanation.locator('.help-disclosure-body')).toBeVisible();
  await expect(explanation).toContainText('★不一定是分數最高的那條');
  await expect(card.locator('table')).toContainText('+15.3%');
  await expect(card.getByRole('link', { name: /在 ma-selector 查看/ })).toHaveAttribute('href', /streamlit\.app\/\?ticker=2330\.TW$/);

  // The chart's daily SMAs are the stock parameters: there is no separate 「固定為個股參數」 step any more.
  await expect(card.getByRole('button', { name: '固定為個股參數' })).toHaveCount(0);
  await expect(card.getByTestId('stock-ma-parameters')).toHaveCount(0);
  // A non-star candidate can be applied alone and is saved as the only daily parameter.
  await card.getByRole('button', { name: '套用 SMA 20', exact: true }).click();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 20']);
  const applied20 = card.getByRole('button', { name: '取消套用 SMA 20', exact: true });
  await expect(applied20).toBeEnabled();
  await expect(applied20).toHaveAttribute('aria-pressed', 'true');
  await expect.poll(() => saves.at(-1)).toMatchObject({ action: 'stocks.save', ticker: '2330.TW', groupId: 'ungrouped', mas: [20] });
  await expect(card.getByTestId('stock-ma-parameters')).toHaveText('個股均線（所有清單共用）：20（已同步）');
  await applied20.click();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveCount(0);
  await expect(card.getByRole('button', { name: '套用 SMA 20', exact: true })).toHaveAttribute('aria-pressed', 'false');
  // Removing every daily SMA is an explicit empty choice, stored beside the parameters (no default MA20 returns).
  await expect.poll(() => saves.at(-1)).toMatchObject({ mas: [], timeframeMas: { empty: ['1D'] } });
  await expect(page.getByTestId('default-ma-chip')).toHaveCount(0);
  await card.getByRole('button', { name: '套用 SMA 20', exact: true }).click();
  await card.getByRole('button', { name: '套用全部建議' }).click();
  await expect(page.getByRole('status').filter({ hasText: '已在日線圖加入 SMA 24 / 38 / 89' })).toBeVisible();
  // Applying a candidate switches the actual chart to 1D.
  await expect(page.locator('.timeframe-buttons button[aria-label="週期 1D"]')).toHaveAttribute('aria-pressed', 'true');
  await expect(card.getByRole('button', { name: '建議已套用', exact: true })).toBeDisabled();
  // Starred candidates also toggle independently of the other applied lines.
  await card.getByRole('button', { name: '取消套用 SMA 24', exact: true }).click();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 20', 'SMA 38', 'SMA 89']);
  await expect(card.getByRole('button', { name: '取消套用 SMA 20', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await card.getByRole('button', { name: '套用 SMA 24', exact: true }).click();

  await expect.poll(() => saves.at(-1)).toMatchObject({ action: 'stocks.save', id: 7, ticker: '2330.TW', groupId: 'ungrouped', mas: [20, 24, 38, 89], timeframeMas: null });
  await expect(card.getByTestId('stock-ma-parameters')).toHaveText('個股均線（所有清單共用）：20 / 24 / 38 / 89（已同步）');
  expect(stocks).toEqual([expect.objectContaining({ ma1: 20, ma2: 24, ma3: 38, ma4: 89, timeframe_mas: null })]);
  // The recommendation menu stays open while applying; a sibling control dismisses it (on phones the 更多 menu
  // that holds it covers the tabs, so it is closed first).
  await expect(card).toBeVisible();
  await closeStockMenu(page);
  await page.getByTestId('stock-tab-chart').click();
  await expect(card).toBeHidden();
  await expect(page.getByTestId('chart')).toBeVisible();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveCount(4);
  await openStockMenu(page);
  await toggle.click();
  await expect(card).toBeVisible();
});

test('a symbol without a recommendation links to the live ma-selector instead', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/ma-selector/**', (route) => route.fulfill({ status: 404, body: 'not found' }));
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  const card = page.getByTestId('ma-recommendation');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  await expect(card.locator('dd')).toHaveText('—');
  await expect(card.locator('.ws-ma-reco-status')).toContainText('還沒有建議均線');
  await expect(card.getByRole('button', { name: '固定為個股參數' })).toHaveCount(0);
  await expect(card.getByRole('link', { name: /即時計算這檔股票/ })).toHaveAttribute('href', /\?ticker=NVDA$/);
});

// Real ma-selector VERSION 2 output (synthetic prices): ranking, 2-year scores and the experimental selector v2.
const v2Fixture = (name: string) => readFileSync(new URL(`../tests/fixtures/ma-selector/2330.TW.${name}.json`, import.meta.url), 'utf8');

test('the panel shows ranking, 2-year scores and the experimental v2 picks, which apply alongside the current ones', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/ma-selector/2330.TW.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: v2Fixture('with-second') }),
  );
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  const card = page.getByTestId('ma-recommendation');
  await expect(card.locator('dd')).toContainText('短 33');
  await expect(card).toContainText('舊版回測視窗');
  await expect(card).not.toContainText('最大回撤');
  await expect(card).not.toContainText('交易 8 次');
  const rows = card.locator('.ws-ma-reco-table').first().locator('tbody tr');
  await expect(rows.nth(0).locator('th')).toContainText(/贏過 \d+%/);
  await expect(rows.nth(0).getByRole('button').first()).toContainText(/2年 \d+/);
  await expect(rows.nth(2).getByRole('button').first()).not.toContainText('2年');

  const v2 = card.getByTestId('ma-recommendation-v2');
  await expect(v2.locator('summary')).toHaveText(/^實驗選線 v2（尚未驗證）：短 34／15 · 中 \d+ · 長 66$/);
  await v2.locator('summary').click();
  await expect(v2).toContainText('只供比較，不取代上面的建議');
  await expect(v2.getByRole('button', { name: '套用 SMA 34', exact: true })).toContainText('★34');
  await expect(v2.getByRole('button', { name: '套用 SMA 15', exact: true })).toContainText('★15');
  await expect(v2.locator('.ws-ma-v2-suitability li')).toHaveCount(3);
  await expect(v2.locator('.ws-ma-v2-suitability')).toContainText(/短期 2 年最高分 \d+（贏過 \d+%）/);

  await v2.getByRole('button', { name: '套用 v2 全部' }).click();
  const medium = Number((await v2.locator('summary').textContent())!.match(/中 (\d+)/)![1]);
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 34', 'SMA 15', `SMA ${medium}`, 'SMA 66']);
  await expect(v2.getByRole('button', { name: 'v2 已全部套用' })).toBeDisabled();
  // The current long pick is the same SMA 66, so it shows as applied in the current table too.
  await expect(rows.nth(2).getByRole('button', { name: '取消套用 SMA 66', exact: true })).toHaveAttribute('aria-pressed', 'true');
  // Toggling a v2 candidate off removes only that period.
  await v2.getByRole('button', { name: '取消套用 SMA 15', exact: true }).click();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 34', `SMA ${medium}`, 'SMA 66']);
});

test('v2 without a second short line says so and applies three lines', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/ma-selector/2330.TW.json', (route) =>
    route.fulfill({ contentType: 'application/json', body: v2Fixture('no-second') }),
  );
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  const v2 = page.getByTestId('ma-recommendation').getByTestId('ma-recommendation-v2');
  await expect(v2.locator('summary')).toHaveText(/^實驗選線 v2（尚未驗證）：短 35 · 中 \d+ · 長 96$/);
  await v2.locator('summary').click();
  await expect(v2.locator('tbody tr').first().locator('th')).toContainText('無第二條');
  await v2.getByRole('button', { name: '套用 v2 全部' }).click();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveCount(3);
});

test('corrected windows show comparable risk metrics and the selector/chart price basis', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  await page.route('**/my-stock-screener/report/ma-selector/2330.TW.json', route => route.fulfill({ json: {
    ...recommendation, version: 4, adjusted: true, referencePool: 'US',
    windowMode: 'mark_to_market', scoring: 'period+range+mark_to_market',
    ranges: recommendation.ranges.map(range => ({ ...range, rank: { n: 127, pct: 75, best: 80 } })),
  } }));
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  const card = page.getByTestId('ma-recommendation');
  await expect(card).toContainText('選線使用已還原股利價格');
  await expect(card).toContainText('除息附近可能不同');
  await expect(card).toContainText('跨區間持倉以起點前一日收盤重新計價');
  await expect(card).toContainText('逐日市值計算回撤');
  const first = card.locator('.ws-ma-reco-table tbody tr').first();
  await expect(first).toContainText('最大回撤 -5.0%');
  await expect(first).toContainText('交易 8 次');
  await card.getByText('建議均線與分數說明', { exact: true }).click();
  await expect(card).toContainText('127 檔美股基準股票');
  if (process.env.ATLAS_REVIEW_SCREENSHOT === '1') {
    await page.screenshot({ path: testInfo.outputPath('ma-recommendation-corrected-390.png'), scale: 'css' });
  }
});

// Real ma-selector VERSION 5 output for ^TWII.
const version5 = () => JSON.parse(readFileSync(new URL('../tests/fixtures/ma-selector/TWII.version5.json', import.meta.url), 'utf8')) as {
  ticker: string; ranges: { final: number; candidates: { period: number }[] }[] };

test('an index shows its recommendation and every candidate\'s breakout odds, but a viewer cannot change the shared index MAs', async ({ page }, testInfo) => {
  await mockSite(page);
  await archives(page, ['^TWII']);
  await page.route('**/functions/v1/user-settings', route => route.fulfill({ json: { ok: true, data: [
    { ticker: '^TWII', ma1: 23, ma2: 62, ma3: 0, ma4: 0, timeframe_mas: null }] } }));
  await page.route('**/my-stock-screener/report/ma-selector/%5ETWII.json', route => route.fulfill({ json: version5() }));
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  const card = page.getByTestId('ma-recommendation'), data = version5(), short = data.ranges[0]!;
  await expect(card.locator('dd').first()).toContainText(`短 ${short.final}`);
  await expect(card).toContainText('用在指數還沒有驗證');
  await expect(card).toContainText('指數均線由管理員設定，這裡只供查看。');
  await expect(card.getByRole('button', { name: '套用全部建議' })).toBeDisabled();
  await expect(card.getByRole('button', { name: `套用 SMA ${short.final}`, exact: true })).toBeDisabled();
  await expect(card.getByRole('link', { name: /在 ma-selector 查看/ })).toHaveAttribute('href', /\?ticker=%5ETWII$/);

  const odds = card.getByTestId('ma-breakout-odds');
  await expect(odds.locator('table')).toHaveCount(3);
  await odds.locator('summary').first().click();
  const table = odds.locator('table').first();
  await expect(table).toBeVisible();
  await expect(table.locator('thead th')).toHaveText(['突破後', `★MA${short.final}`, '全體',
    ...short.candidates.filter(c => c.period !== short.final).map(c => `MA${c.period}`)]);
  await expect(table.locator('tbody tr')).toHaveCount(19);
  await expect(table.locator('tbody tr').first().locator('td').first()).toHaveText(/^\d+% \(\d+\)$/);
  // The pick and 全體 are readable without scrolling, and only the table scrolls sideways.
  const region = odds.getByRole('region', { name: '短期突破後機率' });
  const fits = await region.evaluate(element => {
    const box = element.getBoundingClientRect(), cells = element.querySelectorAll('thead th');
    return { all: cells[2]!.getBoundingClientRect().right <= box.right + 1, page: document.scrollingElement!.scrollWidth - innerWidth };
  });
  expect(fits).toEqual({ all: true, page: 0 });
  if (process.env.ATLAS_REVIEW_SCREENSHOT === '1') {
    await odds.scrollIntoViewIfNeeded();
    await page.screenshot({ path: testInfo.outputPath('ma-odds.png'), scale: 'css' });
  }
});

test('gold uses its own recommendation file and its picks apply to that chart only', async ({ page }) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    if (path === 'candles/gold.json') return route.fulfill({ json: { version: 1, symbol: 'CMD-GOLD', interval: '1D', bars: [
      ['2026-12-09', 4085, 4166, 4083, 4131, 1000], ['2026-12-10', 4131, 4155, 4082, 4120, 1000]] } });
    const body = JSON.parse(researchFixtureBody(path).toString());
    if (path === 'world-assets.json') Object.assign(body.series.gold, { status: 'ok', asOf: '2026-12-10', latest: 4120 });
    return route.fulfill({ json: body });
  });
  await page.route('**/my-stock-screener/report/ma-selector/GC%3DF.json', route => route.fulfill({ json: { ...version5(), ticker: 'GC=F' } }));
  await page.goto('./?page=chart&symbol=' + encodeURIComponent(researchDrawingSymbol('world:CMD-GOLD')) + '&tf=1D');
  await openStockMenu(page);
  await page.getByTestId('ma-recommendation-toggle').click();
  const card = page.getByTestId('ma-recommendation');
  await expect(card).toContainText('用在商品還沒有驗證');
  await expect(card.getByRole('link', { name: /在 ma-selector 查看/ })).toHaveAttribute('href', /\?ticker=GC%3DF$/);
  await card.getByRole('button', { name: '套用全部建議' }).click();
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(version5().ranges.map(range => `SMA ${range.final}`));
});
