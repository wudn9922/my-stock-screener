import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { archives } from './archive-fixture';
import { accessEnvelope, installLineAccount, mockEmptyCloudDrawings } from './account-fixture';

const suggested: unknown = JSON.parse(readFileSync(new URL('../tests/fixtures/ma-selector/2330.TW.with-second.json', import.meta.url), 'utf8'));

test('初次進場：研究頁的純試算計入雙邊成本，不顯示虛構加碼', async ({ page }) => {
  await mockSite(page); await archives(page, ['AAPL']);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D&view=research');
  await page.getByText('進場模擬計算器', { exact:true }).click();
  await page.getByLabel('進場策略').selectOption('manual');
  await page.getByLabel('總資金（USD）').fill('100000');
  await page.getByLabel('預計進場價').fill('100');
  await page.getByLabel('手動停損價').fill('95');
  const result = page.getByRole('region',{name:'初次進場試算結果'});
  await expect(result).toContainText('可買 192 股');
  await expect(result).toContainText('5,792.64 USD');
  await expect(page.getByRole('button',{name:/加碼|下單/})).toHaveCount(0);
  await page.getByLabel('手動停損價').fill('100');
  await expect(result).toHaveCount(0);
  await expect(page.getByText('停損價必須大於零且低於預計進場價。')).toBeVisible();
});

test('2330: folding the entry calculator retains the manual draft and lot result only for this visit', async ({ page }) => {
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=research');
  const toggle = page.getByText('進場模擬計算器', { exact: true });
  const result = page.getByRole('region', { name: '初次進場試算結果' });
  const capital = page.getByLabel('總資金（TWD）');
  const entry = page.getByLabel('預計進場價');
  const average = page.getByLabel('手動指定前一交易日均線');
  await toggle.click();
  await capital.fill('10000000');
  await entry.fill('2010');
  await average.fill('2000');
  await expect(result).toContainText('可買 1,000 股');
  await toggle.click();
  await expect(result).toBeHidden();
  await toggle.click();
  await expect(capital).toHaveValue('10000000');
  await expect(entry).toHaveValue('2010');
  await expect(average).toHaveValue('2000');
  await expect(page.locator('.risk-entry')).toContainText('有效停損 1970');
  await expect(result).toContainText('可買 1,000 股');
  await page.reload();
  await toggle.click();
  await expect(capital).toHaveValue('');
  await expect(entry).toHaveValue('');
  await expect(average).toHaveValue('');
  await expect(result).toHaveCount(0);
});

test('研究頁：收盤參考價、圖表預設均線、整張不足與零股提示在四種尺寸可操作', async ({ page }) => {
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
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=research');
  await page.getByText('進場模擬計算器',{exact:true}).click();
  const form = page.locator('.risk-entry');
  const ma = form.getByLabel('指定日均線');
  await expect(form.getByText(/已收盤，參考價為 10\/08 收盤價/)).toBeVisible();
  await expect(form).not.toContainText('目前是否可交易或停牌無法確認');
  await expect(ma.locator('option:checked')).toHaveText(/EMA 20（圖表預設/);
  await expect(ma.getByRole('option',{name:/建議均線/})).not.toHaveCount(0);
  await expect(form.getByLabel('總資金來源')).toHaveCount(0);
  await form.getByLabel('總資金（TWD）').fill('1000000');
  await form.getByLabel('預計進場價').fill('10000');
  await expect(form.getByText(/有效停損 .*均線下方/)).toBeVisible();
  await form.getByLabel('預計進場價').fill('3510');
  await form.getByLabel('手動指定前一交易日均線').fill('3706.77');
  await expect(form).toContainText('目前價格在均線之下，均線進場不適用，可改用前低或手動停損');
  await form.getByLabel('手動指定前一交易日均線').fill('3400');
  const result = form.getByRole('region',{name:'初次進場試算結果'});
  await expect(result).toContainText('185,565 TWD');
  await expect(result).toContainText('最多可買 53 股');
  await expect(result).not.toContainText('0.00');
  const odd = result.getByRole('button',{name:'改用零股'});
  for (const [width,height] of [[1440,900], [1194,834], [834,1194], [390,844]]) {
    await page.setViewportSize({ width:width!, height:height! });
    await odd.scrollIntoViewIfNeeded();
    const bounds = await odd.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width!);
    expect(bounds!.height).toBeGreaterThanOrEqual(44);
  }
  await odd.click();
  await expect(form.getByLabel('交易單位')).toHaveValue('1');
  await expect(result).toContainText('可買 53 股');
});

test('研究頁：只開放同幣別且核對過現金帳的淨值，不將局部合計當全部', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-22T06:00:00Z'));
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await installLineAccount(page);
  await mockEmptyCloudDrawings(page);
  const accountId = 'c6729953-265c-477b-a250-8a3fadeaab5d';
  const unsupportedId = '31d1a2af-9384-48fe-b4c4-55f315fba067';
  const accounts = [
    { account:{id:accountId,name:'已核對台股',kind:'tw-broker',currency:'TWD',broker:'sinopac',
      principal:'1000000',principalSetAt:'2026-12-17T03:00:00.000Z',principalOpening:[['2330.TW','1000','100']]}, holdings:[], revision:7 },
    { account:{id:unsupportedId,name:'沒有對帳單',kind:'tw-broker',currency:'TWD',broker:'sinopac',
      principal:'300000'}, holdings:[], revision:1 },
  ];
  await page.route('**/functions/v1/user-settings', route => {
    const action = route.request().postDataJSON()?.action;
    if (action === 'access.get') return route.fulfill({json:accessEnvelope(undefined,'cloud',true)});
    if (action === 'holdings.list') return route.fulfill({json:{ok:true,data:{version:1,accounts}}});
    if (action === 'holdings.statement.cashLedger') return route.fulfill({json:{ok:true,data:{accounts:[{
      accountId, revision:7, status:'ready', trades:[{
        id:'sinopac:TW:fixture-sale', accountId, symbol:'2330.TW', tradeDate:'2026-12-21',
        appliedAt:'2026-12-21T09:00:00Z', quantity:'1000', amount:'120000',
        side:'sell', currency:'TWD', before:'1000', after:'0',
      }],
    }]}}});
    return route.fulfill({status:503,json:{ok:false,error:'這項服務未納入試算測試。'}});
  });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=research');
  await page.getByText('進場模擬計算器',{exact:true}).click();
  const form = page.locator('.risk-entry');
  const sources = form.getByLabel('總資金來源');
  await expect(sources.getByRole('option',{name:/沒有對帳單.*尚未支援/})).toHaveJSProperty('disabled', true);
  await expect(sources.getByRole('option',{name:'全部帳戶淨值'})).toHaveCount(0);
  await sources.selectOption('account:' + accountId);
  await expect(form).toContainText('1,020,000 TWD');
  await expect(form.getByLabel('總資金（TWD）')).toHaveCount(0);
  await sources.selectOption('manual');
  await expect(form.getByLabel('總資金（TWD）')).toBeVisible();
});
