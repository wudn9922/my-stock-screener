import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { openConsoleSection } from './console-nav';
import { openListActions } from './archive-fixture';
import { mockSite } from './mocks';
import { accessEnvelope, installLineAccount } from './account-fixture';
import type { ParameterStock } from '../src/cloud/settingsApi';
import type { SavedWatchlist } from '../src/watchlists/model';
import { closePanel, openPanel } from '../e2e/site-helpers';

const stock = (ticker: string, group_id: string, id: number, periods: number[]): ParameterStock => ({ id, ticker, group_id,
  ma1: periods[0] ?? 0, ma2: periods[1] ?? 0, ma3: periods[2] ?? 0, ma4: periods[3] ?? 0 });

async function cloudParameters(page: Page, initial: ParameterStock[]) {
  await mockSite(page); await installLineAccount(page);
  const stocks = [...initial];
  const writes: Record<string, unknown>[] = [];
  const state = { failSave: false, failDelete: false, failRead: false, version: 0 };
  const lists = new Map<string, { id: string; definition: SavedWatchlist; updated_at: string }>();
  await page.route('**/functions/v1/chart-drawings', route => route.fulfill({ json: { ok: true, records: [] } }));
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    const fail = () => route.fulfill({ status: 503, json: { ok: false, error: '測試連線失敗' } });
    let data: unknown = [];
    if (body.action === 'stocks.list') { if (state.failRead) return fail(); data = stocks; }
    if (body.action === 'stocks.save') {
      writes.push(body); if (state.failSave) return fail();
      const row = stock(String(body.ticker), String(body.groupId), Number(body.id ?? 100), body.mas as number[]);
      if (body.timeframeMas) row.timeframe_mas = body.timeframeMas as ParameterStock['timeframe_mas'];
      const index = stocks.findIndex(entry => entry.id === row.id);
      if (index < 0) stocks.push(row); else stocks[index] = row;
      data = [{ id: row.id }];
    }
    if (body.action === 'stocks.delete') {
      writes.push(body); if (state.failDelete) return fail();
      const index = stocks.findIndex(entry => entry.id === body.id);
      if (index >= 0) stocks.splice(index, 1);
    }
    if (body.action === 'watchlists.list') data = [...lists.values()];
    if (body.action === 'watchlists.save') {
      const definition = body.definition as SavedWatchlist;
      data = { id: definition.id, definition, updated_at: `2026-10-29T10:00:${String(++state.version).padStart(2, '0')}Z` };
      lists.set(definition.id, data as { id: string; definition: SavedWatchlist; updated_at: string });
    }
    return route.fulfill({ json: { ok: true, data } });
  });
  return { stocks, writes, state };
}
const chipNames = (page: Page) => page.locator('.indicator-chip .indicator-name');

async function movingAveragePixels(host: ReturnType<Page['locator']>) {
  return host.evaluate(element => [...element.querySelectorAll('canvas')].filter(canvas => canvas.clientHeight > 100).reduce((sum, canvas) => {
    const pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
    for (let i = 0; i < pixels.length; i += 4) if (pixels[i] === 240 && pixels[i + 1] === 179 && pixels[i + 2] === 91 && pixels[i + 3]! > 200) sum++;
    return sum;
  }, 0));
}

/** Changes one SMA period in the chart's indicator panel (a chart edit that auto-saves the stock parameters). */
async function changeSma(page: Page, from: number, to: number) {
  await openPanel(page, 'indicators');
  const panel = page.locator('.indicator-panel').first();
  await panel.getByRole('button', { name: `設定 SMA ${from}`, exact: true }).click();
  await panel.locator('.ma-settings input[name="period"]').fill(String(to));
  await panel.locator('.ma-settings').getByRole('button', { name: '儲存', exact: true }).click();
  await closePanel(page);
}

test('cloud grouped MAs render on a fresh chart; a chart edit updates the original row and consolidates the dormant duplicate', async ({ page }, testInfo) => {
  const cloud = await cloudParameters(page, [stock('2330.TW', 'ungrouped', 9, [20, 50]), stock('2330', 'tw_g1', 4, [29, 34, 73])]);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(chipNames(page)).toHaveText(['SMA 20', 'SMA 50']);
  await expect.poll(() => movingAveragePixels(page.getByTestId('chart'))).toBeGreaterThan(20);
  await page.screenshot({ path: testInfo.outputPath('effective-legacy-fixed-parameters.png') });
  // Opening the chart adopts the saved parameters without writing anything.
  await page.waitForTimeout(1500);
  expect(cloud.writes).toHaveLength(0); expect(cloud.stocks).toHaveLength(2);
  await changeSma(page, 20, 13);
  await expect(chipNames(page)).toHaveText(['SMA 13', 'SMA 50']);
  await expect.poll(() => cloud.stocks).toEqual([stock('2330', 'tw_g1', 4, [13, 50])]);
  expect(cloud.writes).toEqual([
    expect.objectContaining({ action: 'stocks.save', id: 4, ticker: '2330', groupId: 'tw_g1', mas: [13, 50], timeframeMas: null }),
    expect.objectContaining({ action: 'stocks.delete', id: 9 }),
  ]);
  await page.reload(); await page.getByTestId('stock-tab-chart').click();
  await expect(chipNames(page)).toHaveText(['SMA 13', 'SMA 50']);
  expect(cloud.writes).toHaveLength(2);
});

test('editing an original grouped stock remains effective even when legacy dormant duplicates exist', async ({ page }) => {
  const cloud = await cloudParameters(page, [stock('NVDA', 'us_g1', 4, [29, 34, 73]), stock('NVDA', 'ungrouped', 9, [20, 50])]);
  await page.goto('./?page=console');
  await openConsoleSection(page, 'parameters');
  const table = page.getByRole('table', { name: '個人股票參數' });
  await expect(table.locator('tbody tr')).toHaveCount(1);
  await table.locator('tbody tr').first().getByRole('button', { name: '編輯', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '編輯 NVDA 均線參數' });
  await expect(dialog.getByRole('textbox', { name: '編輯股票均線參數' })).toHaveValue('20, 50');
  await expect(dialog).toContainText('清除無分組重複筆');
  await dialog.getByRole('textbox', { name: '編輯股票均線參數' }).fill('17, 43');
  await dialog.getByRole('button', { name: '確認編輯' }).click();
  await expect(dialog).toBeHidden();
  await expect(table.locator('tbody tr')).toHaveCount(1);
  expect(cloud.stocks).toEqual([stock('NVDA', 'us_g1', 4, [17, 43])]);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(chipNames(page)).toHaveText(['SMA 17', 'SMA 43']);
});

test('moving out of a group and then joining another group reuses the same id and MAs', async ({ page }) => {
  const cloud = await cloudParameters(page, [stock('AAPL', 'us_g1', 4, [17, 43])]);
  await page.goto('./?page=console');
  await openConsoleSection(page, 'parameters');
  const table = page.getByRole('table', { name: '個人股票參數' });
  await expect(table.locator('tbody tr')).toHaveCount(1);
  await table.getByRole('button', { name: '移出分組' }).click();
  const removal = page.getByRole('dialog', { name: '移出分組（保留均線）？' });
  await expect(removal).toContainText('保留個股均線');
  await removal.getByRole('button', { name: '確認移出分組' }).click();
  await expect(removal).toBeHidden();
  expect(cloud.stocks).toEqual([stock('AAPL', 'ungrouped', 4, [17, 43])]);
  expect(cloud.writes.some(write => write.action === 'stocks.delete')).toBe(false);
  await page.getByRole('textbox', { name: '參數股票代號' }).fill('AAPL');
  await page.getByRole('combobox', { name: '參數股票分組' }).selectOption('us_g2');
  await page.getByRole('button', { name: '編輯已有參數' }).click();
  const editor = page.getByRole('dialog', { name: '編輯 AAPL 均線參數' });
  await expect(editor.getByRole('textbox', { name: '編輯股票均線參數' })).toHaveValue('17, 43');
  await expect(editor.getByRole('combobox', { name: '編輯股票組別' })).toHaveValue('us_g2');
  await editor.getByRole('button', { name: '確認編輯' }).click();
  await expect(editor).toBeHidden();
  expect(cloud.stocks).toEqual([stock('AAPL', 'us_g2', 4, [17, 43])]);
  expect(cloud.writes.filter(write => write.action === 'stocks.save')).toHaveLength(2);
});

test('duplicate cleanup failure reports partial success and supports a safe explicit retry', async ({ page }) => {
  const cloud = await cloudParameters(page, [stock('NVDA', 'us_g1', 4, [29, 73]), stock('NVDA', 'ungrouped', 9, [20, 50])]);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(chipNames(page)).toHaveText(['SMA 20', 'SMA 50']);
  cloud.state.failDelete = true;
  await changeSma(page, 20, 13);
  const notice = page.getByTestId('ma-sync-cleanup');
  await expect(notice).toContainText('均線已覆蓋，重複資料尚未清除');
  expect(cloud.stocks).toHaveLength(2);
  expect(cloud.stocks.find(row => row.id === 4)).toMatchObject({ ma1: 13, ma2: 50 });
  // The chart keeps the user's edit while the legacy duplicate is still there.
  await expect(chipNames(page)).toHaveText(['SMA 13', 'SMA 50']);
  cloud.state.failDelete = false;
  await notice.getByRole('button', { name: '重試清除重複資料' }).click();
  await expect(notice).toBeHidden();
  expect(cloud.stocks).toEqual([stock('NVDA', 'us_g1', 4, [13, 50])]);
  await expect(chipNames(page)).toHaveText(['SMA 13', 'SMA 50']);
});

test('a failed save leaves both rows intact and keeps the chart edit; a load error never saves guessed values', async ({ page }) => {
  const original = [stock('2330.TW', 'tw_g1', 4, [29, 34]), stock('2330.TW', 'ungrouped', 9, [20, 50])];
  const cloud = await cloudParameters(page, original);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(chipNames(page)).toHaveText(['SMA 20', 'SMA 50']);
  cloud.state.failSave = true;
  await changeSma(page, 50, 13);
  const notice = page.getByTestId('ma-sync-error');
  await expect(notice).toContainText('測試連線失敗');
  await expect(notice).toContainText('圖表保留你的變更');
  expect(cloud.stocks).toEqual(original);
  expect(cloud.writes.filter(write => write.action === 'stocks.delete')).toHaveLength(0);
  await expect(chipNames(page)).toHaveText(['SMA 20', 'SMA 13']);
  // Retrying while the parameters cannot be read writes nothing.
  cloud.state.failSave = false; cloud.state.failRead = true;
  const attempts = cloud.writes.length;
  await notice.getByRole('button', { name: '重試同步' }).click();
  await expect(page.getByTestId('ma-sync-error')).toContainText('測試連線失敗');
  expect(cloud.writes).toHaveLength(attempts);
  expect(cloud.stocks).toEqual(original);
  cloud.state.failRead = false;
  await page.getByTestId('ma-sync-error').getByRole('button', { name: '重試同步' }).click();
  await expect(page.getByTestId('ma-sync-error')).toBeHidden();
  await expect.poll(() => cloud.stocks).toEqual([stock('2330.TW', 'tw_g1', 4, [13, 20])]);
  await expect(chipNames(page)).toHaveText(['SMA 20', 'SMA 13']);
});

test('continuous charts use saved stock MAs before group MAs and reset to six months; index strip is removed', async ({ page }, testInfo) => {
  await cloudParameters(page, [stock('AAPL', 'ungrouped', 4, [13, 34]), stock('NVDA', 'us_g1', 5, [29, 73])]);
  await page.goto('./?page=watchlist');
  await openListActions(page);
  await page.getByRole('button', { name: '建立手動清單', exact: true }).click();
  await page.getByRole('textbox', { name: '手動清單名稱' }).fill('六個月持續看圖');
  await page.getByRole('combobox', { name: '手動清單市場' }).selectOption('US');
  await page.getByRole('textbox', { name: '手動清單股票' }).fill('AAPL, NVDA, MSFT');
  await page.getByRole('button', { name: '儲存手動清單', exact: true }).click();
  const board = page.getByRole('region', { name: '自選行情' });
  await expect(board.getByRole('group', { name: '主要指數' })).toHaveCount(0);
  await board.getByRole('button', { name: '連續看全部股票圖表（3 檔）' }).click();
  const cards = board.locator('.stock-chart-card');
  for (const [index, periods] of [[0, '13 / 34'], [1, '29 / 73'], [2, '20 / 50 / 200']] as const) {
    const card = cards.nth(index); await card.scrollIntoViewIfNeeded();
    await expect(card.locator('.mini-chart')).toHaveAttribute('data-status', 'ready');
    await expect(card.locator('.stock-chart-date')).toContainText(`SMA ${periods}`);
    await expect.poll(() => movingAveragePixels(card)).toBeGreaterThan(20);
    await expect(card.locator('.stock-chart-date')).toContainText('近 6 個月');
    const count = card.getByRole('status', { name: '顯示 K 線根數' });
    await expect.poll(async () => Number(await count.textContent())).toBeGreaterThan(120);
    if (index === 0) await page.screenshot({ path: testInfo.outputPath('six-month-saved-ma.png') });
    const initial = Number(await count.textContent());
    expect(initial).toBeLessThan(140);
    await card.getByRole('button', { name: '放大圖表', exact: true }).click();
    await expect.poll(async () => Number(await count.textContent())).toBeLessThan(initial);
    await card.getByRole('button', { name: '重設', exact: true }).click();
    await expect(count).toHaveText(String(initial));
  }
  expect(await page.locator('#main').evaluate(element => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(0);
});

test('the Me summary waits for stock parameters and counts the same rows as the editor', async ({ page }) => {
  await page.setViewportSize({ width: 600, height: 900 });
  const first = stock('1101', 'tw_g1', 11, []);
  const resetOnly: ParameterStock = { ...stock('2317', 'ungrouped', 12, []), timeframe_mas: { resetDaily: true } };
  await cloudParameters(page, [first, resetOnly]);
  let pending = false;
  let release = () => {};
  const heldRead = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/functions/v1/user-settings', async route => {
    if (route.request().postDataJSON().action !== 'stocks.list') return route.fallback();
    pending = true;
    await heldRead;
    return route.fulfill({ json: { ok: true, data: [first, resetOnly] } });
  });
  try {
    await page.goto('./?page=console');
    await expect.poll(() => pending).toBe(true);
    const summary = page.getByRole('link', { name: /^個股均線參數/ });
    await expect(summary).toContainText('…');
    await expect(summary).not.toContainText('0 檔');
    release();
    await expect(summary).toContainText('1 檔');
    await summary.click();
    await expect(page.locator('.parameter-filters')).toContainText('1 筆');
    const table = page.getByRole('table', { name: '個人股票參數' });
    await expect(table).toContainText('1101');
    await expect(table).not.toContainText('2317');
  } finally { release(); }
});
