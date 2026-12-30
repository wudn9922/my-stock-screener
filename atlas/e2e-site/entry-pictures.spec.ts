import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { installLineAccount, mockEmptyCloudDrawings, mockMarketLogin } from './account-fixture';
import { researchFixtureBody } from './research-fixtures';
import { createMexcFixture, MEXC_USER, TEST_KEY, TEST_SECRET } from '../tests/fixtures/mexcHarness';
import {
  futuresResponses,
  detailPath,
  positionsPath,
} from '../tests/fixtures/mexc/futures';
const panel = (page: Page) => page.getByRole('region', { name: '持股', exact: true });
const mexc = (page: Page) => panel(page).getByRole('region', { name: 'MEXC 自動同步' });
async function setup(page: Page, mode: 'cloud' | 'device' | 'none' = 'cloud') {
  const fixture = createMexcFixture(mode),
    request = fixture.handler();
  await page.clock.install({ time: fixture.now() });
  await installLineAccount(page, MEXC_USER);
  if (mode === 'cloud') await mockEmptyCloudDrawings(page);
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/research/**', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString(),
    }),
  );
  const bodies: Record<string, unknown>[] = [],
    urls: string[] = [];
  page.on('request', (request) => urls.push(request.url()));
  await page.route('**/functions/v1/user-settings', async (route) => {
    const body = route.request().postDataJSON();
    bodies.push(body);
    const result = await request(body);
    await route.fulfill({
      status: result.status,
      headers: Object.fromEntries(result.headers.entries()),
      json: result.body,
    });
  });
  await page.goto('./?page=watchlist');
  await page
    .getByRole('group', { name: '自選檢視' })
    .getByRole('button', { name: '持股', exact: true })
    .click();
  await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
  await panel(page).getByRole('combobox', { name: '新增方式' }).selectOption('api');
  await panel(page).getByRole('combobox', { name: 'API 服務' }).selectOption('mexc');
  return { ...fixture, bodies, urls };
}
async function enterKeys(page: Page) {
  await panel(page).getByRole('button', { name: '使用 MEXC API 連線' }).click();
  await expect(mexc(page).getByLabel('MEXC API Key', { exact: true })).toHaveAttribute('type', 'password');
  await mexc(page).getByLabel('MEXC API Key', { exact: true }).fill(TEST_KEY);
  await mexc(page).getByLabel('MEXC Secret Key', { exact: true }).fill(TEST_SECRET);
  await expect(mexc(page).getByRole('button', { name: /^連接並讀取 MEXC/ })).toBeDisabled();
  await mexc(page)
    .getByRole('checkbox', { name: /我確認只開讀取權限/ })
    .check();
  await mexc(page)
    .getByRole('button', { name: /^連接並讀取 MEXC/ })
    .click();
}
async function confirmCosts(page: Page, extra: Record<string, string> = {}) {
  await expect(mexc(page)).toContainText('已連線');
  await mexc(page).getByRole('textbox', { name: 'BTC 平均成本', exact: true }).fill('50000');
  await mexc(page).getByRole('textbox', { name: 'ETH 平均成本', exact: true }).fill('3000');
  await mexc(page).getByRole('textbox', { name: 'USDT 平均成本', exact: true }).fill('1');
  for (const [asset, cost] of Object.entries(extra))
    await mexc(page).getByRole('textbox', { name: `${asset} 平均成本`, exact: true }).fill(cost);
  await mexc(page).getByRole('checkbox', { name: '已補上新增餘額的成本，並核對所有平均成本' }).check();
  await mexc(page).getByRole('button', { name: '確認成本並套用同步餘額' }).click();
  await expect(panel(page).locator('.holdings-position')).toHaveCount(3 + Object.keys(extra).length);
}

const sizes = [['desktop', 1440, 900], ['phone', 390, 844]] as const;
const before = process.env.PICTURE_VERSION === 'before';
const shot = async (page: Page, name: string) => { await settleLayout(page); await page.waitForTimeout(400); await page.screenshot({ path: test.info().outputPath(name + '.png'), animations: 'disabled' }); };
const calculator = (page: Page) => page.getByRole('dialog', { name: /進場模擬計算器/ });
const top = (page: Page, el: ReturnType<Page['locator']>, block = 'start') => el.evaluate((node, block) => node.scrollIntoView({ block: block as ScrollLogicalPosition }), block);

for (const [device, width, height] of sizes) {
  test.describe(device, () => {
    test.use({ viewport: { width, height }, deviceScaleFactor: 2 });
    test(`stock ${device}`, async ({ page }) => {
      await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
      await mockMarketLogin(page); await mockSite(page);
      await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=research');
      await expect(page.getByTestId('relative-strength-result')).toContainText('大盤');
      await page.getByText('進場模擬計算器', { exact: true }).click();
      await page.getByLabel('總資金（TWD）').fill('3000000');
      await expect(page.locator('.risk-plan')).toContainText('打到停損會虧');
      if (before) await top(page, page.locator('.risk-entry').first());
      await shot(page, `stock-${device}`);
      await page.getByText('調整條件', { exact: true }).click();
      await shot(page, `stock-adjust-${device}`);
    });
    test(`holding ${device}`, async ({ page }) => {
      await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
      await mockMarketLogin(page); await mockSite(page, { fundamentals: true });
      await page.route('**/report/research/**', (route) => route.fulfill({ contentType: 'application/json',
        body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString() }));
      await page.goto('./?page=watchlist');
      if (width < 600) await page.locator('.watchlist-board .wb-toolbar').getByRole('button', { name: '持股', exact: true }).click();
      else await page.getByRole('group', { name: '自選檢視' }).getByRole('button', { name: '持股', exact: true }).click();
      await panel(page).getByRole('button', { name: '新增帳戶', exact: true }).click();
      await panel(page).getByRole('combobox', { name: '帳戶市場' }).selectOption('tw');
      await panel(page).getByRole('textbox', { name: '帳戶名稱' }).fill('示範帳戶');
      await panel(page).getByRole('button', { name: '繼續匯入', exact: true }).click();
      const importer = panel(page).getByRole('region', { name: '匯入持股', exact: true });
      await importer.getByRole('textbox', { name: '貼上庫存表格' }).fill('代號,股數,平均成本\n2330,1000,500\n2317,2000,100\n2454,1000,300');
      await importer.getByRole('button', { name: '辨識貼上內容' }).click();
      await importer.getByRole('button', { name: '用這份資料取代此帳戶持股' }).click();
      const row = panel(page).locator('.holdings-position').first();
      await row.locator('summary.holding-compact-row').click();
      await top(page, row, 'center');
      await shot(page, `holding-${device}`);
      if (before) return;
      await row.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
      await calculator(page).getByLabel('總資金（TWD）').fill('30000000');
      await expect(calculator(page)).toContainText('加碼後均價');
      await shot(page, `holding-window-${device}`);
    });
    test(`mexc ${device}`, async ({ page }) => {
      const f = await setup(page);
      const source = futuresResponses();
      (source[detailPath] as Record<string, unknown>[])[0]!.contractSize = '0.0001';
      const [btc, eth] = source[positionsPath] as Record<string, unknown>[];
      Object.assign(btc!, { holdVol: '50', im: '30', unRealizedPnl: '-5' });
      Object.assign(eth!, { holdVol: '20', im: '140', unRealizedPnl: '10' });
      f.setFutures(source);
      const today = Date.parse('2026-10-28T00:00:00Z') / 1000;
      await page.route((url) => url.pathname.endsWith('/market-chart') && url.searchParams.has('mexcMarket'), (route) => {
        const time = Array.from({ length: 60 }, (_, i) => today - (59 - i) * 86400), mid = time.map((_, i) => 58600 + 500 * Math.sin(i / 4) + i * 6);
        return route.fulfill({ json: { success: true, code: 0, data: { time, open: mid, high: mid.map(v => v + 600), low: mid.map(v => v - 600), close: mid, vol: mid.map(() => 1) } } });
      });
      await enterKeys(page); await confirmCosts(page);
      const region = panel(page).getByRole('region', { name: '合約部位', exact: true });
      await expect(region.getByRole('article')).toHaveCount(2);
      await top(page, region);
      await shot(page, `mexc-list-${device}`);
      await panel(page).screenshot({ path: test.info().outputPath(`mexc-panel-${device}.png`), animations: 'disabled' });
      const row = region.getByRole('article').first();
      await row.getByText('更多', { exact: true }).click();
      await top(page, row, 'center');
      await shot(page, `mexc-more-${device}`);
      if (before) return;
      await row.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
      await expect(calculator(page)).toContainText('整筆打到停損');
      await shot(page, `mexc-window-${device}`);
    });
  });
}
