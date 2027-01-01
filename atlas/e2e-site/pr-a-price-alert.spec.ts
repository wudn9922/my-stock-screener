import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { accessEnvelope, installLineAccount, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { closePanel, closeStockMenu, openPanel, openStockMenu } from '../e2e/site-helpers';
import { archives } from './archive-fixture';
import { researchFixtureBody } from './research-fixtures';
import { researchDrawingSymbol } from '../src/market-data/researchIdentity';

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
  await expect(panel).toContainText('建立提醒：只在此圖表開啟時檢查，不會直接推播到手機');
  await expect(panel).toContainText('同步水平線後，伺服器依帳號設定發送 Discord 或手機通知');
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
  const button = panel.getByRole('button', { name: '同步水平線供推播', exact: true });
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


test('batch14 A4 A5 A6 A22 Taiwan backtest verifies today’s close and the action clears bottom navigation', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-12-15T14:00:00+08:00'));
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2330.TW';
  const raw = yahooChart(symbol, '1d'), row = raw.chart.result[0]!;
  row.timestamp = ['2026-12-11', '2026-12-14', '2026-12-15'].map(day => Date.parse(day + 'T09:00:00+08:00') / 1000);
  row.indicators.quote = [{ open: [2000, 2008, 2001], high: [2010, 2018, 2011],
    low: [1990, 1998, 1991], close: [2005, 2003, 2008], volume: [10_000, 20_000, 30_000] }];
  Object.assign(row.meta, { regularMarketTime: Date.parse('2026-12-15T13:30:00+08:00') / 1000, regularMarketPrice: 2008 });
  await page.route('**/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    return route.fulfill({ json: query.has('quotes') ? { results: { [symbol]: raw }, errors: {} } : raw });
  });
  for (const width of [600, 1440]) {
    await page.setViewportSize({ width, height: width === 600 ? 600 : 950 });
    await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
    await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C 2,008');
    await openPanel(page, 'backtest');
    const panel = page.locator('.backtest-panel');
    await expect(panel.getByLabel('初始資金')).toHaveValue('1000000');
    await expect(panel.getByLabel('手續費基點')).toHaveValue('14.25');
    await expect(panel.getByLabel('賣出證交稅基點')).toHaveValue('30');
    const run = panel.getByRole('button', { name: '執行回測', exact: true });
    await run.scrollIntoViewIfNeeded();
    expect(await run.evaluate(node => {
      const r = node.getBoundingClientRect();
      return node.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    })).toBe(true);
    await page.screenshot({ scale: 'css', path: info.outputPath(`pwa-atlas-b14-a-022-${width}.png`) });
    await run.click();
    await expect(panel.locator('.backtest-metrics dd').last()).toHaveText('2026-12-11 – 2026-12-15');
    await expect(panel).toContainText('手續費 14.25 bp');
    await expect(panel).toContainText('賣出證交稅 30 bp');
    await panel.getByLabel('賣出證交稅基點').fill('');
    await run.click();
    await expect(panel).toContainText('賣出證交稅 0 bp');
  }
});


test('batch14 A17 A18 A19 A20 A24 A25 panel and alert controls describe scope without changing saved alerts', async ({ page }) => {
  await page.setViewportSize({ width: 600, height: 850 });
  await mockDeviceAccount(page); await mockSite(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText(/\d/);
  await openStockMenu(page);
  await expect(page.locator('.ws-more-status .status-counts')).toContainText(/畫線 0 條 · 指標 0 個 · /);
  await closeStockMenu(page);
  await openPanel(page, 'indicators');
  const panel = page.locator('.bottom-sheet');
  await expect(panel.locator('.sheet-heading b')).toHaveText('圖表面板');
  await expect(panel.locator('.indicator-panel .section-heading')).toContainText('預設 EMA 20');
  const excursion = panel.getByTestId('ma-return-excursion-toggle');
  await expect(excursion).toHaveAttribute('aria-pressed', 'false');
  await excursion.click();
  await expect(excursion).toHaveAttribute('aria-pressed', 'true');
  await expect(excursion).toContainText('開啟');
  await panel.getByRole('tab', { name: '工作區設定' }).click();
  await expect(panel.getByRole('tab', { name: '工作區設定' })).toHaveAttribute('aria-selected', 'true');
  await closePanel(page);
  await openPanel(page, 'alerts');
  const alerts = page.locator('.alert-panel');
  const price = alerts.getByLabel('提醒價格');
  await expect(price).toHaveValue('');
  await expect(price).toHaveAttribute('placeholder', /\d/);
  await expect(alerts).toContainText('不會直接推播到手機');
  await expect(alerts).toContainText('Discord 或手機通知');
});

test('batch17 C4/C5 use the displayed price explicitly and identify each empty alert group', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  for (const tf of ['1D', '5m'] as const) {
    await page.goto(`./?page=chart&symbol=ORCL&tf=${tf}`);
    const header = page.getByTestId('header-quote').locator('b');
    await expect(header).toHaveText(/^\d+[,.\d]*\.\d{2}$/);
    const displayed = (await header.innerText()).replaceAll(',', '');
    await openPanel(page, 'alerts');
    const panel = page.locator('.alert-panel').filter({ visible: true });
    const priceGroup = panel.getByRole('region', { name: 'ORCL 的價格提醒' });
    const scopedGroup = panel.getByRole('region', { name: `${tf} 的均線／畫線提醒` });
    await expect(priceGroup).toContainText('此股票尚無價格提醒。');
    await expect(scopedGroup).toContainText('此週期尚無均線或畫線提醒。');
    const priceInput = panel.getByRole('spinbutton', { name: '提醒價格' });
    const create = panel.getByRole('button', { name: '建立提醒', exact: true });
    await expect(priceInput).toHaveValue('');
    await expect(create).toBeDisabled();
    await expect(priceInput).toHaveAttribute('placeholder', displayed);
    await panel.getByRole('button', { name: /^使用目前價格 / }).click();
    await expect(priceInput).toHaveValue(displayed);
    await expect(create).toBeEnabled();
    await expect(panel.locator('.alert-card')).toHaveCount(0);
    if (tf === '5m') {
      await create.click();
      await expect(priceGroup.locator('.alert-card')).toContainText(String(Number(displayed)));
      await expect(priceGroup.getByText('此股票尚無價格提醒。')).toHaveCount(0);
      await expect(scopedGroup).toContainText('此週期尚無均線或畫線提醒。');
    }
  }
});

test('batch17 C4 use current price preserves all four EUR/USD digits without creating an alert', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-11T09:10:00Z'));
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    if (path === 'candles/eurusd.json') return route.fulfill({ json: { version: 1, symbol: 'FX-EURUSD', interval: '1D', bars: [
      ['2026-12-09', 1.0851, 1.0866, 1.0831, 1.0841, null],
      ['2026-12-10', 1.0841, 1.0855, 1.0829, 1.0834, null],
    ] } });
    const body = JSON.parse(researchFixtureBody(path).toString());
    if (path === 'world-assets.json') Object.assign(body.series.eurusd, { status: 'ok', asOf: '2026-12-10', latest: 1.0834 });
    return route.fulfill({ json: body });
  });
  await page.goto('./?page=chart&symbol=' + encodeURIComponent(researchDrawingSymbol('world:FX-EURUSD')) + '&tf=1D');
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('1.0834');
  await openPanel(page, 'alerts');
  const panel = page.locator('.alert-panel').filter({ visible: true });
  const price = panel.getByRole('spinbutton', { name: '提醒價格' });
  const create = panel.getByRole('button', { name: '建立提醒', exact: true });
  await expect(price).toHaveValue('');
  await expect(create).toBeDisabled();
  await expect(price).toHaveAttribute('placeholder', '1.0834');
  await panel.getByRole('button', { name: '使用目前價格 1.0834', exact: true }).click();
  await expect(price).toHaveValue('1.0834');
  await expect(create).toBeEnabled();
  await expect(panel.locator('.alert-card')).toHaveCount(0);
});
