import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';

const days = { asOf: '2026-10-08', from: ['2026-09-30', '2026-09-07', '2026-07-10'] };
const stock = (points: number) => ({ pct: 32.1, trend: [30, null, 32.1], changes: [[points / 5, 3, 1], [points, 15, 4], [points * 2, 40, 12]] });
const foreign = { version: 1, horizons: [5, 21, 63], days: { twse: days, tpex: days },
  stocks: { '2330.TW': stock(1.25), '2303.TW': stock(3.5), '2308.TW': stock(0.4), '2317.TW': stock(-2) } };
const buyer = (name: string, title: string, amount: number) => ({ name, title, amount, lastDate: '2026-10-02' });
const insiders = { version: 1, source: 'SEC Form 4', asOf: '2026-10-08', stocks: {
  AAPL: { insiderCount: 1, totalAmount: 5_000_000, lastDate: '2026-10-02', clusterBuy: false, insiders: [buyer('A Example', 'Chief Executive Officer', 5_000_000)] },
  NVDA: { insiderCount: 3, totalAmount: 300_000, lastDate: '2026-10-02', clusterBuy: true,
    insiders: [buyer('B Example', '董事', 100_000), buyer('C Example', 'Chief Financial Officer', 100_000), buyer('D Example', '董事', 100_000)] },
  META: { insiderCount: 1, totalAmount: 9_000_000, lastDate: '2026-10-02', clusterBuy: false, insiders: [buyer('EXAMPLE CAPITAL LP', '持股逾一成股東', 9_000_000)] },
} };

async function open(page: Page, query: string, foreignStatus = 200) {
  await mockSite(page, { fundamentals: true });
  await page.route('**/report/tw-foreign-ranking.json', route => route.fulfill({ status: foreignStatus, json: foreignStatus === 200 ? foreign : null }));
  await page.route('**/report/insider-buys-us.json', route => route.fulfill({ json: insiders }));
  await page.goto(`./${query}`);
}
const names = (page: Page) => page.locator('.rankings-row .rk-name b');
const pressed = (page: Page, group: string, name: string) => page.getByRole('group', { name: group }).getByRole('button', { name, exact: true });
const fits = (page: Page) => expect.poll(() => page.evaluate(() => {
  const rows = [...document.querySelectorAll<HTMLElement>('.rankings-row')];
  return document.documentElement.scrollWidth <= innerWidth + 1 && rows.length > 0 && rows.every(row => row.scrollWidth <= row.clientWidth + 1);
})).toBe(true);

test('ranks foreign holdings in Taiwan by direction, period and amount, and opens a stock from the list', async ({ page }) => {
  await open(page, '?page=markets');
  await page.getByRole('navigation', { name: '市場分頁' }).getByRole('link', { name: '排行', exact: true }).click();
  await expect(page).toHaveURL(/\?page=rankings$/);
  await expect(names(page)).toHaveText(['聯電', '台積電', '台達電']);
  await expect(page.locator('.rankings-row').first()).toContainText('+3.50 點');
  await expect(page.locator('.rankings-row').first()).toContainText('21 日中 15 日增加');
  await expect(page.locator('.rankings-meta').first()).toContainText('資料到 10/08，從 09/07 算起');
  await fits(page);
  await pressed(page, '期間', '近 3 個月').click();
  await expect(page.locator('.rankings-row').first()).toContainText('+7.00 點');
  await pressed(page, '方向', '減碼').click();
  await expect(names(page)).toHaveText(['鴻海']);
  await page.locator('.rankings-row').first().click();
  await expect(page).toHaveURL(/page=chart&symbol=2317\.TW/);
  await page.goBack();
  await expect(names(page)).toHaveText(['鴻海']);
});

test('ranks US insider purchases by people, money and large holders, and hands the condition to the screener', async ({ page }) => {
  await open(page, '?page=rankings&market=us');
  await expect(names(page)).toHaveText(['NVDA']);
  await expect(page.locator('.rankings-row').first()).toContainText('3 人');
  await expect(page.locator('.rankings-row').first()).toContainText('財務長、董事');
  await fits(page);
  await pressed(page, '排行方式', '買最多錢').click();
  await expect(names(page)).toHaveText(['AAPL', 'NVDA']);
  await pressed(page, '排行方式', '大股東').click();
  await expect(names(page)).toHaveText(['META']);
  await pressed(page, '排行方式', '最多人買').click();
  await page.getByRole('button', { name: '用「董事或主管買進」去選股' }).click();
  await expect(page).toHaveURL(/page=screener.*f=ib(:|%3A)2/);
  await expect(page.locator('.screener-row')).toHaveCount(2);
});

test('says the foreign ranking is not published yet instead of showing an empty list', async ({ page }) => {
  await open(page, '?page=rankings', 404);
  await expect(page.getByText('外資排行尚未產生')).toBeVisible();
  await expect(page.locator('.rankings-row')).toHaveCount(0);
});

test('filters Taiwan rows by 13 weeks of foreign buying and never shows unfiltered rows', async ({ page }) => {
  const report = buildReport(3);
  const group = (report.groups as { market: string; key: string; items: unknown[] }[]).find(entry => entry.market === 'TW')!;
  group.items = [['9933.TW', '中鼎'], ['2330.TW', '台積電'], ['7777.TW', '新股']].map(([symbol, name]) => ({
    symbol, name, status: 'matched', close: 100, changePct: 1, maList: [20], maValues: { 20: 95 }, metrics: { turnover20: 1e9 }, asOf: report.reportDate,
  }));
  await mockSite(page, { report });
  let available = true;
  const buying = (figures: [number, number, number] | null) => ({ ...stock(1), buying: figures });
  await page.route('**/report/tw-foreign-ranking.json', route => available ? route.fulfill({ json: { ...foreign,
    stocks: { '9933.TW': buying([2.4, 0.95, 0.8]), '2330.TW': buying([0.3, 0.9, 0.1]), '7777.TW': buying(null) } } }) : route.fulfill({ status: 503 }));
  await page.goto(`./?page=screener&group=${group.key}`);
  await expect(page.locator('.screener-row')).toHaveCount(3);
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('button', { name: '籌碼', exact: true }).click();
  await expect(sheet).toContainText('1 檔未滿 13 週');
  await sheet.getByRole('group', { name: '外資買進' }).getByRole('button', { name: '外資 13 週持續買進', exact: true }).click();
  await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('中鼎');
  await expect(page.locator('.screener-row')).toContainText('外資 +2.40 點');
  expect(new URL(page.url()).searchParams.get('f')).toBe('fb:13');
  available = false;
  await page.reload();
  const alert = page.getByRole('alert').filter({ hasText: '外資持股資料尚未產生或暫時無法取得' });
  await expect(alert).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
  available = true;
  await alert.getByRole('button', { name: '重新載入' }).click();
  await expect(page.locator('.screener-row')).toHaveCount(1);
});
