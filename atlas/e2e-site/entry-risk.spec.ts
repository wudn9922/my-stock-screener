import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { archives, clock, live } from './archive-fixture';
import { researchFixtureBody } from './research-fixtures';
import { accessEnvelope, installLineAccount, mockEmptyCloudDrawings, mockMarketLogin } from './account-fixture';

const suggested: unknown = JSON.parse(readFileSync(new URL('../tests/fixtures/ma-selector/2330.TW.with-second.json', import.meta.url), 'utf8'));

const plan = (page: Page) => page.getByRole('region', { name: '進場計畫' });
const row = (page: Page, label: string) => plan(page).locator('dl > div').filter({ has: page.getByText(label, { exact: true }) });
const tool = (page: Page) => page.getByRole('dialog', { name: /進場模擬計算器/ });
const openWindow = async (page: Page) => {
  await page.getByRole('button', { name: '進場模擬計算器', exact: true }).click();
  await expect(tool(page)).toBeVisible();
};
async function openTool(page: Page, symbol: string) {
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D&view=research`);
  await openWindow(page);
}
const adjust = (page: Page) => tool(page).getByText('調整條件', { exact: true }).click();

test('訪客：打開就有進場價與停損價，只需填一次總資金；改過的數字可一鍵回到自動值', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
  await mockSite(page); await archives(page, ['AAPL']);
  await openTool(page, 'AAPL');
  await expect(row(page, '進場價')).toContainText('收盤價');
  await expect(row(page, '停損價')).toContainText(/−\d+\.\d+%/);
  const automatic = await row(page, '停損價').innerText();
  await page.getByLabel('總資金（USD）').fill('100000');
  await expect(row(page, '可買')).toContainText('股');
  await expect(row(page, '打到停損會虧')).toContainText('USD');
  await adjust(page);
  await page.getByLabel('進場價').fill('100');
  await page.getByLabel('停損價').fill('95');
  await expect(row(page, '可買')).toContainText('192 股');
  await expect(row(page, '投入金額')).toContainText('19,219.20 USD');
  await expect(row(page, '打到停損會虧')).toContainText('997.44 USD');
  await expect(row(page, '2R 參考價')).toContainText('110');
  await expect(tool(page)).toContainText('5,792.64 USD');
  await expect(page.getByRole('button',{name:/加碼|下單/})).toHaveCount(0);
  await page.getByLabel('停損價').fill('100');
  await expect(row(page, '可買')).toHaveCount(0);
  await expect(page.getByText('停損價必須大於零且低於預計進場價。')).toBeVisible();
  await page.getByRole('button', { name: '全部回到自動值' }).click();
  await expect(row(page, '停損價')).toHaveText(automatic.replace(/^停損價\s*/, '停損價').replace(/\n/g, ''));
  await expect(page.getByRole('button', { name: '全部回到自動值' })).toHaveCount(0);
  await expect(page.getByLabel('總資金（USD）')).toHaveValue('100000');
});

test('2330: closing the window by button, Esc or a tap outside keeps the draft; a guest reload keeps nothing', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await openTool(page, '2330.TW');
  const capital = page.getByLabel('總資金（TWD）'), entry = page.getByLabel('進場價');
  await capital.fill('10000000');
  await adjust(page);
  await entry.fill('2010');
  await page.getByLabel('停損方式').selectOption('ma');
  await page.getByLabel('均線價位').fill('2000');
  await expect(row(page, '停損價')).toContainText('1,970');
  await expect(row(page, '可買')).toContainText('1 張（1,000 股）');
  const close: (() => Promise<void>)[] = [
    () => tool(page).getByRole('button', { name: '關閉計算器' }).click(),
    () => page.keyboard.press('Escape'),
    () => page.mouse.click(5, 5),
  ];
  for (const leave of close) {
    await leave();
    await expect(plan(page)).toBeHidden();
    // Still the same stock page, with the keyboard back on the button that opened the window.
    await expect(page).toHaveURL(/symbol=2330\.TW.*view=research/);
    await expect(page.getByRole('button', { name: '進場模擬計算器', exact: true })).toBeFocused();
    await openWindow(page);
    await expect(capital).toHaveValue('10000000');
    await expect(entry).toHaveValue('2010');
  }
  await expect(row(page, '可買')).toContainText('1 張（1,000 股）');
  await page.reload();
  await openWindow(page);
  await expect(capital).toHaveValue('');
  await adjust(page);
  await expect(page.getByLabel('停損方式')).toHaveValue('auto');
  await expect(entry).not.toHaveValue('2010');
  await expect(row(page, '可買')).toHaveCount(0);
});

test('研究頁：收盤價自動帶入，整張買不起時改零股並說明', async ({ page }) => {
  const now = new Date('2026-10-08T05:40:00Z');
  const close = Date.parse('2026-10-08T05:30:00Z') / 1000;
  await page.clock.setFixedTime(now);
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.route('**/report/market-calendar.json', route => route.fulfill({ json: {
    version:1, generatedAt:now.toISOString(), validFrom:'2026-10-07', validTo:'2026-10-09',
    markets:{
      TW:{timezone:'Asia/Taipei',sessions:{'2026-10-08':{open:close - 4.5 * 3600,close,earlyClose:false}}},
      US:{timezone:'America/New_York',sessions:{'2026-10-07':{open:Date.parse('2026-10-07T13:30:00Z')/1000,close:Date.parse('2026-10-07T20:00:00Z')/1000,earlyClose:false}}},
    },
  }}));
  await page.route('**/report/ma-selector/2330.TW.json', route => route.fulfill({ json:suggested }));
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('symbol') !== '2330.TW' || url.searchParams.get('interval') !== '1d') return route.fallback();
    const packet = yahooChart('2330.TW', '1d');
    packet.chart.result[0]!.meta.regularMarketTime = close;
    return route.fulfill({ json:packet });
  });
  await openTool(page, '2330.TW');
  await expect(row(page, '進場價')).toContainText('10/08 收盤價');
  await expect(tool(page)).toContainText('日 K 到 10/08');
  await adjust(page);
  const ma = page.getByLabel('日均線');
  await expect(ma.locator('option:checked')).toHaveText(/EMA 20（圖表預設/);
  await expect(ma.getByRole('option',{name:/建議均線/})).not.toHaveCount(0);
  await expect(page.getByLabel('總資金來源')).toHaveCount(0);
  await page.getByLabel('總資金（TWD）').fill('1000000');
  await page.getByLabel('進場價').fill('3510');
  await page.getByLabel('停損方式').selectOption('ma');
  await page.getByLabel('均線價位').fill('3706.77');
  await expect(plan(page)).toContainText('目前價格在均線之下，均線進場不適用');
  // 自動選擇遇到同樣情況會換下一個停損規則，不會卡住。
  await page.getByLabel('停損方式').selectOption('auto');
  await expect(row(page, '停損價')).toContainText('%');
  await page.getByLabel('停損方式').selectOption('ma');
  await page.getByLabel('均線價位').fill('3400');
  await expect(row(page, '可買')).toContainText('53 股（零股）');
  await expect(row(page, '可買')).toContainText('買一張停損約虧 185,565 TWD（18.56%）');
  for (const [width,height] of [[1440,900], [1194,834], [834,1194], [390,844]]) {
    await page.setViewportSize({ width:width!, height:height! });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  }
});

test('盤中報價更新會帶動自動進場價，但不會蓋掉自己改過的數字', async ({ page }) => {
  await page.clock.install({ time: clock });
  await mockSite(page); await archives(page, ['AAPL']); await mockMarketLogin(page);
  await live(page);
  await openTool(page, 'AAPL');
  await expect(row(page, '進場價')).toContainText(/報價（/);
  const first = await row(page, '進場價').locator('dd').innerText();
  await page.clock.fastForward(61_000);
  await expect.poll(() => row(page, '進場價').locator('dd').innerText()).not.toBe(first);
  await adjust(page);
  await page.getByLabel('進場價').fill('100');
  await page.getByLabel('停損價').fill('95');
  const batches = page.waitForResponse(/market-chart\?.*quotes=/);
  await page.clock.fastForward(61_000);
  await batches;
  await expect(row(page, '進場價')).toHaveText('進場價100自己輸入');
  await expect(page.getByLabel('停損價')).toHaveValue('95');
});

const sinopacId = 'c6729953-265c-477b-a250-8a3fadeaab5d', otherId = '31d1a2af-9384-48fe-b4c4-55f315fba067';
async function owner(page: Page, accounts: unknown[], ledgers: unknown[], extra: Record<string, unknown> = {}) {
  await installLineAccount(page);
  await mockEmptyCloudDrawings(page);
  await page.route('**/functions/v1/user-settings', route => {
    const action = route.request().postDataJSON()?.action as string;
    if (action === 'access.get') return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
    if (action === 'holdings.list') return route.fulfill({json:{ok:true,data:{version:1,accounts}}});
    if (action === 'holdings.statement.cashLedger') return route.fulfill({json:{ok:true,data:{accounts:ledgers}}});
    if (action in extra) return route.fulfill({json:{ok:true,data:extra[action]}});
    return route.fulfill({status:503,json:{ok:false,error:'這項服務未納入試算測試。'}});
  });
}

test('擁有者的台股：不用輸入就用永豐總資金算出完整計畫，並記得改選的帳戶', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await owner(page, [
    { account:{id:otherId,name:'凱基證券',kind:'tw-broker',currency:'TWD',broker:'kgi',principal:'300000'}, holdings:[], revision:1 },
    { account:{id:sinopacId,name:'永豐證券',kind:'tw-broker',currency:'TWD',broker:'sinopac',
      principal:'1000000',principalSetAt:'2026-10-05T03:00:00.000Z',principalOpening:[['2330.TW','1000','100']]}, holdings:[], revision:7 },
  ], [{ accountId:sinopacId, revision:7, status:'ready', trades:[{
    id:'sinopac:TW:fixture-sale', accountId:sinopacId, symbol:'2330.TW', tradeDate:'2026-10-07', appliedAt:'2026-10-07T09:00:00Z',
    quantity:'1000', amount:'120000', side:'sell', currency:'TWD', before:'1000', after:'0',
  }] }]);
  await openTool(page, '2330.TW');
  await expect(row(page, '總資金')).toContainText('1,020,000 TWD');
  await expect(row(page, '總資金')).toContainText('永豐證券 · 已核對');
  await expect(row(page, '進場價')).toContainText('10/08 收盤價');
  for (const label of ['停損價', '可買', '投入金額', '打到停損會虧', '2R 參考價']) await expect(row(page, label)).toContainText(/\d/);
  await expect(page.getByLabel('總資金（TWD）')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '全部回到自動值' })).toHaveCount(0);
  await adjust(page);
  const sources = page.getByLabel('總資金來源');
  await sources.selectOption('account:' + otherId);
  await expect(row(page, '總資金')).toContainText('300,000 TWD');
  await expect(row(page, '總資金')).toContainText('凱基證券 · 估算（沒有連結對帳單');
  await page.reload();
  await openWindow(page);
  await expect(row(page, '總資金')).toContainText('300,000 TWD');
  await adjust(page);
  await sources.selectOption('manual');
  await page.getByLabel('總資金（TWD）').fill('500000');
  await page.reload();
  await openWindow(page);
  await expect(page.getByLabel('總資金（TWD）')).toHaveValue('500000');
  await page.getByRole('button', { name: '全部回到自動值' }).click();
  await expect(row(page, '總資金')).toContainText('1,020,000 TWD');
});

test('擁有者的美股：國泰沒有現金起點時說明原因，改用以匯率換算的 MEXC', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-09T06:00:00Z'));
  await mockSite(page);
  await archives(page, ['AAPL']);
  const usdt = { version:1, generatedAt:'2026-10-09T00:00:00Z', limitations:'', series:{} as Record<string, unknown> };
  await page.route('**/report/research/world-assets.json', route => {
    const body = JSON.parse(researchFixtureBody('world-assets.json').toString());
    body.series.usdttwd = { ...body.series.usdtwd, baseCurrency:'USDT', latest: body.series.usdtwd.latest * .99 };
    return route.fulfill({ json: { ...usdt, ...body } });
  });
  const mexcId = '1f0d9f5e-3d0a-4c56-8a44-0c3f7e5b2a11', at = '2026-10-09T05:55:00.000Z';
  await owner(page, [
    { account:{id:otherId,name:'國泰證券',kind:'us-broker',currency:'USD',broker:'cathay',principal:'20000'}, holdings:[], revision:1 },
    { account:{id:mexcId,name:'MEXC',kind:'crypto-exchange',currency:'USDT',broker:'mexc'}, holdings:[], revision:1 },
  ], [{ accountId:otherId, revision:1, status:'ready', trades:[] }], {
    'holdings.mexc.status': { configured:true, retryAt:null, connections:[{ accountId:mexcId, keyLast4:'ab12', connectedAt:at, syncedAt:at, snapshotId:sinopacId,
      holdingRevision:1, needsReview:false, balances:[{asset:'USDT',symbol:'USDT/USDT',free:'1000',locked:'0',quantity:'1000'}], quotes:{} }] },
    'holdings.mexc.futures': { fetchedAt:at, futures:{ status:'ok', account:{equity:'9000',available:'4000',positionMargin:'5000',unrealized:'0'}, positions:[], skippedPositions:0 } },
  });
  await openTool(page, 'AAPL');
  await expect(row(page, '總資金')).toContainText('9,900.00 USD');
  await expect(row(page, '總資金')).toContainText('MEXC · 估算（1 USDT ＝ 0.9900 USD');
  await expect(tool(page)).toContainText('國泰證券：尚未設定券商現金起點');
  await expect(row(page, '可買')).toContainText('股');
  await adjust(page);
  await expect(page.getByLabel('總資金來源').getByRole('option', { name: /國泰證券（無法使用）/ })).toHaveJSProperty('disabled', true);
});
