import { captureBatch45, fixedBatch45Phone } from './batch45-market-card-fixture';
import { misOnlyChart, parseMisRow } from '../../supabase/functions/market-chart/twse-mis';
import { inspectCandle } from '../e2e-support/inspect-candle';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, mockSite } from './mocks';
import { accessEnvelope, installLineAccount, mockMarketLogin, OWNER_USER_ID } from './account-fixture';
import { archives } from './archive-fixture';
import { closePanel, openPanel } from '../e2e/site-helpers';
import { isCompactConsole, openConsoleSection } from './console-nav';

type IndexRow = { ticker: string; name: string; ma1: number; ma2: number; ma3: number; ma4: number; timeframe_mas: Record<string, unknown> | null };
const indexRow = (ticker: string, name: string, daily: number[], timeframe_mas: IndexRow['timeframe_mas'] = null): IndexRow =>
  ({ ticker, name, ma1: daily[0] ?? 0, ma2: daily[1] ?? 0, ma3: daily[2] ?? 0, ma4: daily[3] ?? 0, timeframe_mas });
const publicRow = ({ name: _name, ...row }: IndexRow) => row;

/** index_configs kept in memory: public index.list for everyone, admin.index.* only for the administrator. */
async function indexConfigs(page: Page, viewer: 'admin' | 'member' | 'guest', initial: IndexRow[]) {
  const rows = structuredClone(initial);
  const writes: Record<string, unknown>[] = [];
  const publicReads: unknown[] = [];
  const state = { failRead: false };
  if (viewer !== 'guest') {
    await installLineAccount(page, viewer === 'admin' ? OWNER_USER_ID : undefined);
    await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  }
  await mockSite(page, { report: buildReport(3) });
  if (viewer === 'guest') await archives(page, ['^TWII', '^TWOII']);
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'index.list') {
      if (state.failRead) return route.fulfill({ status: 503, json: { ok: false, error: '測試連線失敗' } });
      // Public: no credential is sent.
      publicReads.push(body.idToken ?? route.request().headers().authorization ?? null);
      return route.fulfill({ json: { ok: true, data: rows.map(publicRow) } });
    }
    if (viewer === 'guest') return route.fulfill({ status: 403, json: { ok: false, error: 'guest' } });
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(viewer === 'admin' ? OWNER_USER_ID : undefined, 'cloud', viewer === 'admin') });
    if (String(body.action).startsWith('admin.index.') && viewer !== 'admin') return route.fulfill({ status: 403, json: { ok: false, error: '僅管理員' } });
    if (body.action === 'admin.index.list') return route.fulfill({ json: { ok: true, data: rows } });
    if (body.action === 'admin.index.save') {
      writes.push(body);
      const previous = rows.find(row => row.ticker === body.ticker);
      const row = indexRow(String(body.ticker), String(body.name), body.mas as number[],
        body.timeframeMas === undefined ? previous?.timeframe_mas ?? null : body.timeframeMas as IndexRow['timeframe_mas']);
      rows.splice(0, rows.length, ...rows.filter(entry => entry.ticker !== row.ticker), row);
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({ json: { ok: true, data: [] } });
  });
  return { rows, writes, publicReads, state };
}

const chips = (page: Page) => page.locator('.indicator-chip .indicator-name');
const defaultChip = (page: Page) => page.getByTestId('default-ma-chip');
const twiiCard = (page: Page) => page.getByRole('article', { name: '台灣加權指數', exact: true });
async function loaded(page: Page) {
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('.chart-loading')).toHaveCount(0);
}
async function timeframe(page: Page, value: '1D' | '1W' | '1H') {
  await page.getByRole('button', { name: `週期 ${value}`, exact: true }).click();
  await loaded(page);
}
async function addSma(page: Page, period: number) {
  await openPanel(page, 'indicators');
  const panel = page.locator('.indicator-panel').first();
  await panel.getByRole('spinbutton', { name: 'SMA 週期', exact: true }).fill(String(period));
  await panel.getByRole('button', { name: '新增 SMA', exact: true }).click();
  return panel;
}
async function openTwiiFromMarkets(page: Page) {
  await twiiCard(page).getByRole('link', { name: '台灣加權指數，開啟完整圖表', exact: true }).click();
  await expect(page.getByTestId('active-symbol')).toHaveText('^TWII');
  await loaded(page);
}

test('the administrator edits ^TWII SMAs on the chart: the Markets mini chart follows at once and weekly stays separate', async ({ page }) => {
  const cloud = await indexConfigs(page, 'admin', [indexRow('^TWII', '台灣加權指數', [20, 60]), indexRow('^TWOII', '台灣櫃買指數(OTC)', [20, 60, 120])]);
  await page.goto('./?page=markets&market=tw');
  // index_configs, not the report's maList (23 / 29 / 61).
  await expect(twiiCard(page).locator('.mini-chart')).toHaveAttribute('data-ma-periods', '20,60');
  await expect(twiiCard(page).locator('.ma-chip-label')).toHaveText(['距 MA20', '距 MA60']);
  await openTwiiFromMarkets(page);
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await addSma(page, 120); await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60', 'SMA 120']);
  await expect.poll(() => cloud.writes).toEqual([{ action: 'admin.index.save', idToken: 'test-token', ticker: '^TWII', name: '台灣加權指數', mas: [20, 60, 120], timeframeMas: null }]);

  // Weekly is its own set; the daily set is sent unchanged.
  await timeframe(page, '1W');
  await expect(chips(page)).toHaveCount(0);
  await expect(defaultChip(page)).toContainText('EMA 20');
  await addSma(page, 10); await closePanel(page);
  await expect.poll(() => cloud.writes.length).toBe(2);
  expect(cloud.writes[1]).toMatchObject({ mas: [20, 60, 120], timeframeMas: { '1W': [10] } });
  // Intraday charts stay independent and are never saved.
  await timeframe(page, '1H');
  await addSma(page, 13); await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 13']);
  await timeframe(page, '1D');
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60', 'SMA 120']);
  await page.waitForTimeout(1500);
  expect(cloud.writes).toHaveLength(2);

  // Same session: the Markets page shows the new daily set without another read.
  await page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true }).getByRole('button', { name: '市場', exact: true }).click();
  const taiwan = page.getByRole('tablist', { name: '市場' }).getByRole('tab', { name: /台灣/ });
  if ((await taiwan.getAttribute('aria-selected')) !== 'true') await taiwan.click();
  await expect(twiiCard(page).locator('.mini-chart')).toHaveAttribute('data-ma-periods', '20,60,120');
  await expect(twiiCard(page).locator('.ma-chip-label')).toHaveText(['距 MA20', '距 MA60', '距 MA120']);
  expect(cloud.publicReads).toEqual([null]);
});

test('the administrator is asked once when an existing index chart differs from index_configs', async ({ page }) => {
  const cloud = await indexConfigs(page, 'admin', [indexRow('^TWII', '台灣加權指數', [20, 60])]);
  // index.list unavailable: the daily chart shows the report's set (23 / 29 / 61) read-only, weekly is left alone.
  cloud.state.failRead = true;
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D'); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 23', 'SMA 29', 'SMA 61']);
  await timeframe(page, '1W');
  await addSma(page, 30); await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 30']);
  await timeframe(page, '1D');
  cloud.state.failRead = false;
  await page.reload(); await loaded(page);
  const banner = page.getByTestId('ma-sync-align');
  await expect(banner).toContainText('1D 圖表均線（23 / 29 / 61）與指數均線（所有人共用：20 / 60）不同');
  await page.waitForTimeout(1500);
  expect(cloud.writes).toHaveLength(0);
  await banner.getByRole('button', { name: '以參數為準', exact: true }).click();
  await expect(banner).toBeHidden();
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await timeframe(page, '1W');
  await expect(banner).toContainText('1W 圖表均線（30）與指數均線（所有人共用：無）不同');
  await banner.getByRole('button', { name: '以圖表為準', exact: true }).click();
  await expect(banner).toBeHidden();
  await expect.poll(() => cloud.writes).toEqual([expect.objectContaining({ ticker: '^TWII', mas: [20, 60], timeframeMas: { '1W': [30] } })]);
  await page.reload(); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 30']);
  await expect(banner).toHaveCount(0);
  await timeframe(page, '1D');
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await expect(banner).toHaveCount(0);
  // The administrator cannot empty the daily set (it feeds the report and alerts).
  await openPanel(page, 'indicators');
  const panel = page.locator('.indicator-panel').first();
  await panel.getByRole('button', { name: '移除 SMA 20', exact: true }).click();
  await panel.getByRole('button', { name: '移除 SMA 60', exact: true }).click();
  await expect(panel.getByRole('alert')).toHaveText('指數日線至少需保留 1 條均線');
  await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 60']);
  await expect.poll(() => cloud.writes.at(-1)).toMatchObject({ mas: [60], timeframeMas: { '1W': [30] } });
});

test('members cannot edit index SMAs: they see the shared set, local lines are replaced and nothing is written', async ({ page }) => {
  const cloud = await indexConfigs(page, 'member', [indexRow('^TWII', '台灣加權指數', [20, 60], { '1W': [13] })]);
  await page.goto('./?page=chart&symbol=%5ETWII&tf=1D'); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  const panel = await addSma(page, 120);
  await expect(panel.getByRole('alert')).toHaveText('指數均線由管理員設定');
  await expect(panel.getByTestId('parameter-sync-note')).toContainText('指數均線由管理員設定');
  await panel.getByRole('button', { name: '移除 SMA 20', exact: true }).click();
  await expect(panel.getByRole('alert')).toHaveText('指數均線由管理員設定');
  await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await expect(page.getByTestId('ma-sync-align')).toHaveCount(0);
  await timeframe(page, '1W');
  await expect(chips(page)).toHaveText(['SMA 13']);
  // Intraday stays the viewer's own.
  await timeframe(page, '1H');
  await addSma(page, 9); await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 9']);
  await page.waitForTimeout(1500);
  expect(cloud.writes).toEqual([]);
});

test('signed-out visitors see the shared index MAs read-only, and an unconfigured index shows the default EMA20', async ({ page }) => {
  const cloud = await indexConfigs(page, 'guest', [indexRow('^TWII', '台灣加權指數', [13, 34]), indexRow('^TWOII', '台灣櫃買指數(OTC)', [])]);
  await page.goto('./?page=markets&market=tw');
  await expect(twiiCard(page).locator('.mini-chart')).toHaveAttribute('data-ma-periods', '13,34');
  const otc = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true });
  await otc.scrollIntoViewIfNeeded();
  await expect(otc.locator('.mini-chart')).toHaveAttribute('data-ma-periods', '20');
  await expect(otc.getByText('未設定均線（顯示預設 EMA20）', { exact: true })).toBeVisible();
  await openTwiiFromMarkets(page);
  await expect(chips(page)).toHaveText(['SMA 13', 'SMA 34']);
  const panel = await addSma(page, 60);
  await expect(panel.getByRole('alert')).toHaveText('指數均線由管理員設定');
  await closePanel(page);
  await page.goto('./?page=chart&symbol=%5ETWOII&tf=1D'); await loaded(page);
  await expect(chips(page)).toHaveCount(0);
  await expect(defaultChip(page)).toContainText('EMA 20');
  await openPanel(page, 'indicators');
  await page.locator('.indicator-panel').first().getByRole('button', { name: '移除預設 EMA 20', exact: true }).click();
  await expect(page.locator('.indicator-panel').first().getByRole('alert')).toHaveText('指數均線由管理員設定');
  await closePanel(page);
  await inspectCandle(page);
  await expect(defaultChip(page)).toBeVisible();
  expect(cloud.writes).toEqual([]);
  expect(cloud.publicReads.every(credential => credential === null)).toBe(true);
});

test('the administrator console index editor uses the same index_configs set and keeps weekly/monthly', async ({ page }) => {
  test.skip(isCompactConsole(page), 'desktop layout (the index editor is on the desktop 均線參數 tab)');
  const cloud = await indexConfigs(page, 'admin', [indexRow('^TWII', '台灣加權指數', [20, 60], { '1W': [10] })]);
  await page.goto('./?page=console');
  await openConsoleSection(page, 'parameters');
  await page.getByText('大盤指數均線參數（管理員）', { exact: true }).click();
  await page.getByRole('button', { name: '載入大盤參數', exact: true }).click();
  const input = page.getByRole('textbox', { name: '^TWII 均線參數', exact: true });
  await expect(input).toHaveValue('20, 60');
  await input.fill('13, 34');
  await page.getByRole('button', { name: '儲存大盤參數', exact: true }).click();
  await expect(page.getByText('^TWII 大盤參數已儲存')).toBeVisible();
  // Daily only: the weekly set saved from the chart is not sent and stays stored.
  expect(cloud.writes).toEqual([{ action: 'admin.index.save', idToken: 'test-token', ticker: '^TWII', name: '台灣加權指數', mas: [13, 34] }]);
  expect(cloud.rows[0]).toMatchObject({ ma1: 13, ma2: 34, timeframe_mas: { '1W': [10] } });
  await page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true }).getByRole('button', { name: '市場', exact: true }).click();
  await expect(twiiCard(page).locator('.mini-chart')).toHaveAttribute('data-ma-periods', '13,34');
  await openTwiiFromMarkets(page);
  await expect(chips(page)).toHaveText(['SMA 13', 'SMA 34']);
  await timeframe(page, '1W');
  await expect(chips(page)).toHaveText(['SMA 10']);
  await page.waitForTimeout(1500);
  expect(cloud.writes).toHaveLength(1);
});

test('a single-MA market card shows the reported position', async ({ page }, info) => {
  await fixedBatch45Phone(page, info);
  const report = buildReport(1);
  const market = (report.markets as { key: string; indices: { name: string }[] }[]).find(item => item.key === 'jp')!;
  const index = market.indices[0]!;
  Object.assign(index, { asOf: '2026-12-30', close: 61_060.46, maList: [24], maValues: { 24: 60_000 }, score: 1, scoreMax: 1, scoreLabel: '看多' });
  await mockSite(page, { report });
  await page.goto('./?page=markets&market=jp');
  const card = page.getByRole('article', { name: index.name, exact: true });
  await expect(card.locator('.index-score')).toHaveText('均線 MA24：在上方（12/30 收盤）');
  await captureBatch45(card, page, info, 'single-ma');
});


test('市場卡片用日報收盤判斷單一均線，較新價格只影響乖離', async ({ page }) => {
  const now = Date.parse('2026-12-30T09:20:00Z');
  await page.clock.setFixedTime(new Date(now));
  await mockMarketLogin(page);
  const report = buildReport(1);
  const tw = (report.markets as { key: string; indices: Record<string, unknown>[] }[]).find(row => row.key === 'tw')!;
  const index = tw.indices.find(row => row.symbol === '^TWII')!;
  Object.assign(index, { asOf: '2026-12-29', close: 38_773.48, maList: [24], maValues: { 24: 39_000 },
    score: -1, scoreMax: 1, scoreLabel: '看空' });
  await mockSite(page, { report });
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    if (!new URL(route.request().url()).searchParams.get('quotes')?.split(',').includes('^TWII')) return route.fallback();
    const row = parseMisRow({ c: 't00', ex: 'tse', n: '加權指數', z: '39075.91', o: '38800', h: '39100',
      l: '38700', y: '38773.48', v: '-', d: '20261230', t: '13:30:00' }, '^TWII', now)!;
    return route.fulfill({ json: { asOf: now / 1000, results: { '^TWII': misOnlyChart(row) }, errors: {} } });
  });
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  await expect(card.locator('.index-card-quote b')).toHaveText('39,075.91');
  await expect(card.getByTestId('index-observation')).toContainText('收盤 12/30');
  await expect(card.locator('.ma-chip')).toContainText('+0.2%');
  await expect(card.locator('.index-score')).toHaveText('均線 MA24：在下方（12/29 收盤）');
});
