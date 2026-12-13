import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite } from './mocks';
import { accessEnvelope, installLineAccount, mockMarketLogin } from './account-fixture';
import { openPanel } from '../e2e/site-helpers';
import { archives } from './archive-fixture';

for (const mode of ['guest', 'none', 'device', 'cloud'] as const) test(`A5 ${mode}: price alert offers Discord only through the existing cloud horizontal drawing`, async ({ page }, info) => {
  await mockSite(page);
  if (mode !== 'guest') await installLineAccount(page);
  // Signed out, market-chart is never called: the guest chart comes from the published static archive.
  else await archives(page, ['AAPL']);
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON();
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, mode === 'none' ? 'none' : mode === 'cloud' ? 'cloud' : 'device') });
    return route.fulfill({ json: { ok: true, data: [] } });
  });
  const saves: { symbol: string; drawings: { id: string; type: string; visible: boolean; points: { price: number; timeframe: string }[] }[] }[] = [];
  await page.route('**/functions/v1/chart-drawings', route => {
    const body = route.request().postDataJSON();
    if (mode !== 'cloud') throw new Error('Non-cloud account attempted a drawing request');
    if (body.action === 'atlas.list') return route.fulfill({ json: { ok: true, records: [] } });
    expect(body.action).toBe('atlas.save'); saves.push(body);
    return route.fulfill({ json: { ok: true, updatedAt: body.updatedAt } });
  });
  const notifications: string[] = [];
  await page.route(/https:\/\/(?:[^/]*discord[^/]*|api\.line\.me)\//, route => { notifications.push(route.request().url()); return route.abort(); });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'alerts');
  const panel = page.locator('.alert-panel').filter({ visible: true });
  await expect(panel).toContainText('瀏覽器提醒：只在開著此圖表時檢查');
  await expect(panel).toContainText('Discord 推播：由伺服器監控');
  const priceInput = panel.getByLabel('提醒價格', { exact: true });
  const create = panel.getByRole('button', { name: '建立提醒', exact: true });
  await expect(create).toBeDisabled();
  for (const invalid of ['-10', '0']) {
    await priceInput.fill(invalid);
    await expect(create).toBeDisabled();
    await expect(priceInput).toHaveAttribute('aria-invalid', 'true');
    await expect(priceInput).toHaveAccessibleDescription('請輸入大於零的有效提醒價格。');
    expect(await priceInput.evaluate(node => (node as HTMLInputElement).checkValidity())).toBe(false);
    await priceInput.press('Enter');
    await expect(panel.locator('.alert-card')).toHaveCount(0);
  }
  await panel.getByLabel('提醒條件').selectOption('ma');
  await expect(create).toBeEnabled();
  await panel.getByLabel('提醒條件').selectOption('level');
  await priceInput.fill('0.000001');
  await expect(create).toBeEnabled();
  expect(await priceInput.evaluate(node => (node as HTMLInputElement).checkValidity())).toBe(true);
  await priceInput.fill('123.45');
  await panel.getByRole('button', { name: '建立提醒', exact: true }).click();
  const button = panel.getByRole('button', { name: '推播到 Discord', exact: true });
  if (mode === 'cloud') {
    await expect(button).toBeEnabled(); await button.click();
    await expect(panel).toContainText('已建立水平線；同步完成後由伺服器監控突破／跌破。');
    await expect.poll(() => saves.length).toBe(1);
    expect(saves[0]).toMatchObject({ symbol: 'AAPL', drawings: [{ type: 'horizontal', visible: true, points: [{ price: 123.45, timeframe: '1D' }] }] });
    await expect(button).toBeEnabled(); await button.click();
    await expect(panel).toContainText('此價格已有水平線');
    expect(saves).toHaveLength(1);
  } else {
    await expect(button).toBeDisabled();
    await expect(panel).toContainText('需具有 Supabase 雲端保存授權');
    expect(saves).toHaveLength(0);
  }
  expect(notifications).toEqual([]);
  expect(await panel.evaluate(el => el.scrollWidth - el.clientWidth)).toBe(0);
  await button.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath(`a5-${mode}-price-alert.png`) });
});

test.describe('chart display in a non-Taipei locale', () => {
  test.use({ locale: 'en-US', timezoneId: 'America/Los_Angeles' });
  test('chart panels localize errors, identify the last checked bar and show date-only daily backtests', async ({ page }, info) => {
    await mockMarketLogin(page);
    await mockSite(page);
    await page.goto('./?page=chart&symbol=AAPL&tf=1D');
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await openPanel(page, 'watchlist');
    await page.getByRole('button', { name: '新增收藏股票' }).click();
    await page.getByLabel('收藏股票代號').fill('999999');
    await page.locator('.watchlist-add').getByRole('button', { name: '加入' }).click();
    await expect(page.getByRole('alert').filter({ hasText: '查無台股代號' })).toHaveText('查無台股代號 999999，請加上 .TW 或 .TWO 後綴。');
    await page.screenshot({ path: info.outputPath('chart-favorites.png') });
    await openPanel(page, 'alerts');
    const alerts = page.locator('.alert-panel').filter({ visible: true });
    await alerts.getByLabel('提醒價格', { exact: true }).fill('123.45');
    await alerts.getByRole('button', { name: '建立提醒', exact: true }).click();
    await expect(alerts.locator('.alert-card')).toContainText('最近檢查的 K 棒');
    await alerts.locator('.alert-card').scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('alert-panel.png') });
    await openPanel(page, 'backtest');
    const panel = page.locator('.backtest-panel').filter({ visible: true });
    await panel.getByLabel('參考均線週期').fill('2');
    await panel.getByRole('button', { name: '執行回測', exact: true }).click();
    const range = panel.locator('.backtest-metrics dd').last();
    await expect(range).toHaveText(/^\d{4}-\d{2}-\d{2} – \d{4}-\d{2}-\d{2}$/);
    await range.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('backtest-panel.png') });
  });
});
