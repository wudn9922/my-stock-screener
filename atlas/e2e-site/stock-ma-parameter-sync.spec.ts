import { inspectCandle } from '../e2e-support/inspect-candle';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { accessEnvelope, installLineAccount } from './account-fixture';
import type { ParameterStock } from '../src/cloud/settingsApi';
import { closePanel, openPanel } from '../e2e/site-helpers';

const stock = (ticker: string, id: number, periods: number[], timeframe_mas: ParameterStock['timeframe_mas'] = null): ParameterStock => ({
  id, ticker, group_id: 'ungrouped', ma1: periods[0] ?? 0, ma2: periods[1] ?? 0, ma3: periods[2] ?? 0, ma4: periods[3] ?? 0, timeframe_mas });

/** A cloud account whose user-settings function keeps stock parameters in memory across reloads. */
async function cloudParameters(page: Page, initial: ParameterStock[] = []) {
  await mockSite(page); await installLineAccount(page);
  const stocks = [...initial];
  const writes: Record<string, unknown>[] = [];
  const state = { failRead: false, nextId: 100 };
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    let data: unknown = [];
    if (body.action === 'stocks.list') {
      if (state.failRead) return route.fulfill({ status: 503, json: { ok: false, error: '測試連線失敗' } });
      data = stocks;
    }
    if (body.action === 'stocks.save') {
      writes.push(body);
      const id = Number(body.id ?? state.nextId++);
      const previous = stocks.find(entry => entry.id === id);
      const row = stock(String(body.ticker), id, body.mas as number[],
        body.timeframeMas === undefined ? previous?.timeframe_mas ?? null : body.timeframeMas as ParameterStock['timeframe_mas']);
      const index = stocks.findIndex(entry => entry.id === id);
      if (index < 0) stocks.push(row); else stocks[index] = row;
      data = [{ id }];
    }
    return route.fulfill({ json: { ok: true, data } });
  });
  return { stocks, writes, state };
}

const chips = (page: Page) => page.locator('.indicator-chip .indicator-name');
const defaultChip = (page: Page) => page.getByTestId('default-ma-chip');
async function loaded(page: Page) {
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('.chart-loading')).toHaveCount(0);
}
async function timeframe(page: Page, value: '1D' | '1W' | '1M' | '1H') {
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
async function removeSma(page: Page, label: string) {
  await openPanel(page, 'indicators');
  await page.locator('.indicator-panel').first().getByRole('button', { name: `移除 ${label}`, exact: true }).click();
  await closePanel(page);
}

test('daily SMAs are the stock parameters: add survives reload, delete removes both, and a fifth line is refused', async ({ page }) => {
  const cloud = await cloudParameters(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D'); await loaded(page);
  // Nothing configured: the display-only default EMA20 is drawn and nothing is written.
  await expect(defaultChip(page)).toContainText('EMA 20');
  await expect(chips(page)).toHaveCount(0);
  await addSma(page, 30); await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 30']);
  await expect(defaultChip(page)).toHaveCount(0);
  await expect.poll(() => cloud.stocks).toEqual([stock('AAPL', 100, [30])]);
  expect(cloud.writes).toEqual([expect.objectContaining({ action: 'stocks.save', ticker: 'AAPL', groupId: 'ungrouped', mas: [30], timeframeMas: null })]);
  await page.reload(); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 30']);
  expect(cloud.stocks).toEqual([stock('AAPL', 100, [30])]);

  for (const period of [5, 10, 60]) await addSma(page, period);
  const panel = await addSma(page, 120);
  await expect(panel.getByRole('alert')).toHaveText('個股均線最多 4 條，請先刪除一條');
  await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 30', 'SMA 5', 'SMA 10', 'SMA 60']);
  await expect.poll(() => cloud.stocks[0]).toMatchObject({ ma1: 5, ma2: 10, ma3: 30, ma4: 60 });

  for (const label of ['SMA 5', 'SMA 10', 'SMA 60', 'SMA 30']) await removeSma(page, label);
  await expect(chips(page)).toHaveCount(0);
  // Deleting every MA is an explicit empty choice: no default EMA20, also after a reload.
  await expect(defaultChip(page)).toHaveCount(0);
  await expect.poll(() => cloud.stocks).toEqual([stock('AAPL', 100, [], { empty: ['1D'] })]);
  await page.reload(); await loaded(page);
  await expect(chips(page)).toHaveCount(0);
  await expect(defaultChip(page)).toHaveCount(0);
});

test('reset restores display-only EMA20 and erases the saved moving averages for just that stock', async ({ page }) => {
  const cloud = await cloudParameters(page, [stock('AAPL', 1, [25], { '1W': [50], '1M': [10] }),
    stock('MSFT', 2, [30])]);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D'); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 25']);
  await openPanel(page, 'indicators');
  const panel = page.locator('.indicator-panel').first();
  await panel.getByRole('button', { name: '重設為預設 EMA20', exact: true }).click();
  await panel.getByRole('button', { name: '取消', exact: true }).click();
  expect(cloud.writes).toHaveLength(0);
  await panel.getByRole('button', { name: '重設為預設 EMA20', exact: true }).click();
  await panel.getByRole('button', { name: '確認重設', exact: true }).click();
  await expect.poll(() => cloud.stocks).toEqual([stock('AAPL', 1, [], { resetDaily: true }), stock('MSFT', 2, [30])]);
  await closePanel(page);
  await expect(defaultChip(page)).toContainText('EMA 20');
  await page.reload(); await loaded(page);
  await expect(defaultChip(page)).toContainText('EMA 20');
  await expect(chips(page)).toHaveCount(0);
  expect(cloud.writes).toHaveLength(1);
});

test('reset persists alert suppression for a saved EMA without a stock parameter row', async ({ page }) => {
  const cloud = await cloudParameters(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D'); await loaded(page);
  await openPanel(page, 'indicators');
  const panel = page.locator('.indicator-panel').first();
  await panel.getByRole('combobox', { name: '指標類型' }).selectOption('EMA');
  await panel.getByRole('spinbutton', { name: 'EMA 週期' }).fill('50');
  await panel.getByRole('button', { name: '新增 EMA', exact: true }).click();
  await closePanel(page);
  await expect(chips(page)).toHaveText(['EMA 50']);
  await page.reload(); await loaded(page);
  await expect(chips(page)).toHaveText(['EMA 50']);
  expect(cloud.stocks).toEqual([]);
  await openPanel(page, 'indicators');
  await panel.getByRole('button', { name: '重設為預設 EMA20', exact: true }).click();
  await panel.getByRole('button', { name: '確認重設', exact: true }).click();
  await expect.poll(() => cloud.stocks).toEqual([stock('AAPL', 100, [], { resetDaily: true })]);
  await expect(defaultChip(page)).toContainText('EMA 20');
  expect(cloud.writes).toHaveLength(1);
});

test('weekly SMAs are a separate parameter set and intraday charts stay independent', async ({ page }) => {
  const cloud = await cloudParameters(page, [stock('NVDA', 7, [20, 60])]);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D'); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await timeframe(page, '1W');
  await expect(chips(page)).toHaveCount(0);
  await inspectCandle(page);
  await expect(defaultChip(page)).toBeVisible();
  await addSma(page, 10); await closePanel(page);
  await expect.poll(() => cloud.stocks).toEqual([stock('NVDA', 7, [20, 60], { '1W': [10] })]);
  await timeframe(page, '1H');
  await addSma(page, 13); await closePanel(page);
  await expect(chips(page)).toHaveText(['SMA 13']);
  await timeframe(page, '1D');
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await page.waitForTimeout(1500);
  expect(cloud.writes).toHaveLength(1);
  // A change made elsewhere (another device or list) rewrites only that timeframe on the next load.
  cloud.stocks[0] = stock('NVDA', 7, [20, 60], { '1W': [26] });
  await page.reload(); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await timeframe(page, '1W');
  await expect(chips(page)).toHaveText(['SMA 26']);
  await timeframe(page, '1H');
  await expect(chips(page)).toHaveText(['SMA 13']);
  expect(cloud.writes).toHaveLength(1);
});

test('an existing chart that differs asks once; both choices are honoured and do not reappear', async ({ page }) => {
  const cloud = await cloudParameters(page, [stock('MSFT', 9, [20, 60])]);
  // Lines drawn while the parameters could not be loaded: the chart and the saved set now differ.
  cloud.state.failRead = true;
  await page.goto('./?page=chart&symbol=MSFT&tf=1D'); await loaded(page);
  await addSma(page, 13); await closePanel(page);
  await timeframe(page, '1W');
  await addSma(page, 30); await closePanel(page);
  await timeframe(page, '1D');
  cloud.state.failRead = false;
  await page.reload(); await loaded(page);
  const banner = page.getByTestId('ma-sync-align');
  await expect(banner).toContainText('1D 圖表均線（13）與個股均線（所有清單共用：20 / 60）不同');
  await page.waitForTimeout(1500);
  expect(cloud.writes).toHaveLength(0);
  await banner.getByRole('button', { name: '以參數為準', exact: true }).click();
  await expect(banner).toBeHidden();
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await timeframe(page, '1W');
  await expect(banner).toContainText('1W 圖表均線（30）與個股均線（所有清單共用：無）不同');
  await banner.getByRole('button', { name: '以圖表為準', exact: true }).click();
  await expect(banner).toBeHidden();
  await expect.poll(() => cloud.stocks).toEqual([stock('MSFT', 9, [20, 60], { '1W': [30] })]);
  await page.reload(); await loaded(page);
  await expect(chips(page)).toHaveText(['SMA 30']);
  await expect(banner).toHaveCount(0);
  await timeframe(page, '1D');
  await expect(chips(page)).toHaveText(['SMA 20', 'SMA 60']);
  await expect(banner).toHaveCount(0);
  expect(cloud.writes).toHaveLength(1);
});

test('a chart with nothing configured shows EMA20; deleting it keeps the chart empty after reload without saving', async ({ page }) => {
  const cloud = await cloudParameters(page);
  await page.goto('./?page=chart&symbol=AMZN&tf=1M'); await loaded(page);
  await expect(defaultChip(page)).toContainText('EMA 20');
  await expect(defaultChip(page).locator('[data-indicator-value]')).toHaveText(/\d/);
  await openPanel(page, 'indicators');
  await page.locator('.indicator-panel').first().getByRole('button', { name: '移除預設 EMA 20', exact: true }).click();
  await closePanel(page);
  await expect(defaultChip(page)).toHaveCount(0);
  await page.reload(); await loaded(page);
  await expect(defaultChip(page)).toHaveCount(0);
  await expect(chips(page)).toHaveCount(0);
  await timeframe(page, '1D');
  await inspectCandle(page);
  await expect(defaultChip(page)).toBeVisible();
  expect(cloud.writes).toHaveLength(0);
});
