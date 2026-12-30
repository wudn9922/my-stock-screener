import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, mockSite } from './mocks';

// Synthetic contract fixtures (not market data): rates.json / rates-history.json.
const fixtures = resolve(import.meta.dirname, '../tests/fixtures/rates');
const ratesBody = readFileSync(resolve(fixtures, 'rates.sample.json'), 'utf8');
const historyBody = readFileSync(resolve(fixtures, 'rates-history.sample.json'), 'utf8');

type Mode = 'ok' | 'missing' | 'broken' | 'history-down' | 'verified-fees';

async function mockRates(page: Page, mode: Mode = 'ok', report: 'missing' | ReturnType<typeof buildReport> = 'missing') {
  // Default to a missing daily report: the rates view must not depend on it.
  await mockSite(page, { report });
  const rows = JSON.parse(ratesBody);
  if (mode === 'verified-fees') {
    const tmf = rows.etfs.find((row: { symbol: string }) => row.symbol === 'TMF');
    Object.assign(tmf, {
      expenseRatio: 1.01, expenseNote: '交換合約的融資成本不含在內',
      expenseReview: { checkedOn: '2026-12-05', source: 'https://www.direxion.com/product/daily-20-year-treasury-bull-bear-3x-etfs', netRatio: 0.9 },
    });
  }
  await page.route('**/my-stock-screener/report/rates.json', (route) =>
    mode === 'missing'
      ? route.fulfill({ status: 404, body: 'not found' })
      : mode === 'broken'
        ? route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><title>x</title>' })
        : route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(rows) }),
  );
  await page.route('**/my-stock-screener/report/rates-history.json', (route) =>
    mode === 'history-down'
      ? route.fulfill({ status: 503, body: 'unavailable' })
      : route.fulfill({ status: 200, contentType: 'application/json', body: historyBody }),
  );
}

const card = (page: Page, title: string | RegExp) => page.locator('section.rates-card', { has: page.getByRole('heading', { name: title }) });

test.describe('US yield provenance outside Taiwan', () => {
  test.use({ timezoneId: 'America/New_York' });
  test('separates FRED observation date from the Taiwan snapshot clock', async ({ page }) => {
    await mockRates(page);
    await page.goto('./?page=world');
    const meta = page.locator('.rates-meta').first();
    await expect(meta).toContainText('美國 10 年期殖利率觀測日 2026/10/09');
    await expect(meta.locator('time')).toHaveAttribute('datetime', '2026-10-10T22:15:00Z');
    await expect(meta).toContainText('Atlas 快照 2026/10/11 06:15（台北時間）');
    await expect(page.getByRole('link', { name: '聯準會 H.15' })).toHaveAttribute('href', 'https://www.federalreserve.gov/releases/h15/current/');
    await expect(page.getByRole('link', { name: 'FRED 10 年期利率' })).toHaveAttribute('href', 'https://fred.stlouisfed.org/series/DGS10');
  });
});

test('rates view renders every section without the daily report', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockRates(page);
  await page.goto('./?page=rates');
  await expect(page).toHaveURL(/page=world$/);
  await expect(page.locator('.rates-key')).toHaveCount(3);
  await expect(page.locator('.world-page-head')).toContainText('美債資料日 2026/10/09');
  await expect(page.locator('.world-page-head')).not.toContainText('每日報告日');
  await expect(page.locator('.rates-key').first()).toContainText('%');
  for (const title of [/^利差/, /存續期間情境分析/, /長天期美債 ETF 比較/])
    await expect(card(page, title)).toBeVisible();
  for (const title of ['殖利率曲線', '實質利率與通膨預期', '白話說明'])
    await expect(card(page, title)).toHaveCount(0);
  // History-driven charts render (lightweight-charts canvases).
  await expect(card(page, '利差').locator('canvas').first()).toBeVisible();
  const sources = page.locator('footer.rates-sources');
  await expect(sources.getByText('來源：', { exact: false })).not.toBeVisible();
  await sources.getByText('資料來源與備註').click();
  await expect(sources.getByText('來源：', { exact: false })).toBeVisible();
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('spreads, scenario slider and ETF comparison respond to controls', async ({ page }) => {
  await mockRates(page);
  await page.goto('./?page=world');
  const spread = card(page, '利差');
  const selectors = spread.getByRole('group', { name: '選擇利差' });
  await expect(selectors.getByRole('button')).toHaveCount(2);
  await expect(selectors.getByRole('button', { name: '10Y−Fed' })).toHaveAttribute('aria-pressed', 'true');
  await expect(spread).toContainText('Fed 目標區間上限');
  const target = spread.getByRole('group', { name: 'Fed 目標利率基準' });
  await expect(target.getByRole('button', { name: '上限（預設）' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.rates-key').nth(1)).toContainText('上限');
  await expect(spread.locator('.rates-headline > b')).toContainText('%');
  const upperText = await spread.locator('.rates-headline > b').textContent();
  await target.getByRole('button', { name: '下限' }).click();
  await expect(page.locator('.rates-key').nth(1)).toContainText('下限');
  await expect(spread.locator('.rates-headline > b')).not.toHaveText(upperText ?? '');
  await expect(spread.locator('.rates-headline > b')).toContainText('%');
  await expect(spread.locator('canvas').first()).toBeVisible();
  await target.getByRole('button', { name: '上限（預設）' }).click();
  await selectors.getByRole('button', { name: '10Y−3M' }).click();
  await expect(selectors.getByRole('button', { name: '10Y−3M' })).toHaveAttribute('aria-pressed', 'true');
  await expect(spread.locator('.card-head small')).toContainText('10 年殖利率 − 3 個月殖利率');

  const scenario = card(page, '存續期間情境分析');
  // TMF borrows TLT's duration, so its label also contains "TLT": match the symbol itself.
  const tlt = scenario.locator('.rates-bar-row', { has: page.locator('.rates-bar-label > b', { hasText: /^TLT$/ }) });
  const before = await tlt.locator('.rates-bar-value').textContent();
  await scenario.getByRole('button', { name: '-2.00%' }).click();
  await expect(tlt.locator('.rates-bar-value')).not.toHaveText(before ?? '');
  await expect(tlt.locator('.rates-bar-value')).toContainText('+');
  await expect(scenario.locator('.rates-note.warn')).toHaveCount(0);
  await expect(scenario.locator('tbody tr', { hasText: 'TMF' })).toContainText('單日');
  await expect(scenario.locator('table tbody tr')).toHaveCount(5);
  await expect(scenario.locator('.rates-formula')).not.toBeVisible();
  await scenario.getByText('情境計算說明與公式').click();
  await expect(scenario.locator('.rates-formula')).toContainText('½');
  await expect(scenario.locator('.rates-static-line')).toContainText('EDV 為平均存續期間，各檔資料日見下方 ETF 比較表');

  const etf = card(page, '長天期美債 ETF 比較');
  const etfTable = etf.getByRole('region', { name: '長天期美債 ETF 比較表' });
  await expect(etfTable.getByRole('row')).toHaveCount(6);
  await expect(etfTable.getByRole('columnheader')).toHaveCount(9);
  await expect(etf.getByRole('group', { name: '比較項目' })).toHaveCount(0);
  await expect(etf.getByRole('button', { name: '利率敏感度' })).toHaveCount(0);
  await expect(etf.getByRole('heading', { name: '總報酬走勢' })).toHaveCount(0);
  await expect(etfTable.locator('tbody tr').first()).toContainText('待核對');
  await expect(etfTable.getByText('0.15%', { exact: true })).toHaveCount(0);
  await expect(etf.getByText('費用率只顯示核對過的發行商資料')).not.toBeVisible();
  await etf.getByText('ETF 資料說明').click();
  await expect(etf.locator('.rates-note')).toBeVisible();
  await expect(etf.locator('.rates-static').first()).toContainText('待核對');
  await etf.getByRole('button', { name: '開啟 TLT 圖表' }).click();
  await expect(page).toHaveURL(/page=chart&symbol=TLT/);
});

test('checked ETF expenses show gross and net without certifying older profile fields', async ({ page }) => {
  await mockRates(page, 'verified-fees');
  await page.goto('./?page=world');
  const etf = card(page, '長天期美債 ETF 比較');
  const tmf = etf.getByRole('row', { name: /TMF/ });
  await expect(tmf.getByText('總 1.01% · 淨 0.90%', { exact: true })).toBeVisible();
  await expect(tmf.getByRole('link', { name: /發行商.*核對 2026\/12\/05/ })).toHaveAttribute('href', /^https:\/\/www\.direxion\.com\//);
  await expect(etf.getByRole('row', { name: /EDV/ })).toContainText('待核對');
});

test('history failure leaves the summary sections usable', async ({ page }) => {
  await mockRates(page, 'history-down');
  await page.goto('./?page=world');
  await expect(page.locator('.rates-key')).toHaveCount(3);
  await expect(card(page, '利差').locator('.rates-section-state')).toContainText('暫時無法顯示');
  await expect(card(page, '存續期間情境分析').locator('.rates-bar-row')).toHaveCount(5);
});

test('missing and unreadable rates.json show friendly states', async ({ page }) => {
  await mockRates(page, 'missing');
  await page.goto('./?page=world');
  await expect(page.getByText('資料尚未產生')).toBeVisible();
  await mockRates(page, 'broken');
  await page.goto('./?page=world');
  await expect(page.getByText('美債利率資料暫時無法顯示')).toBeVisible();
});

test('duration checks show each issuer date separately from the expense review', async ({ page }) => {
  await mockRates(page);
  await page.clock.setFixedTime(new Date('2026-12-14T05:00:00Z'));
  const body = readFileSync(resolve(fixtures, 'backend-sample-rates.json'), 'utf8');
  await page.route('**/my-stock-screener/report/rates.json', route => route.fulfill({ contentType: 'application/json', body }));
  await page.goto('./?page=world');
  const etf = card(page, '長天期美債 ETF 比較');
  for (const [symbol, day] of [['TLT', '12/10'], ['EDV', '10/31'], ['GOVZ', '12/10'], ['ZROZ', '11/30']]) {
    const row = etf.getByRole('row', { name: new RegExp(symbol) });
    await expect(row.getByRole('link', { name: /資料日/ })).toHaveText('資料日 2026/' + day + (symbol === 'EDV' ? '、資料較舊' : ''));
    await expect(row.getByRole('link', { name: /發行商/ })).toContainText('2026/12/05');
  }
  await expect(etf.getByRole('row', { name: /TMF/ })).toContainText('未提供');
});

test('batch17 G4 keeps the daily report date distinct from the Treasury observation date', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-10-12T09:00:00Z'));
  const report = { ...buildReport(20), reportDate: '2026-10-12' };
  await mockRates(page, 'ok', report);
  await page.goto('./?page=world');
  const header = page.locator('.world-page-head');
  await expect(header).toContainText('美債資料日 2026/10/09');
  await expect(header.locator('time[datetime="2026-10-09"]')).toBeVisible();
  await expect(header).toContainText('每日報告日 2026/10/12');
  await expect(header.locator('time[datetime="2026-10-12"]')).toBeVisible();
  await expect(page.locator('.rates-meta').first()).toContainText('美國 10 年期殖利率觀測日 2026/10/09');
  if (info.project.name === 'mobile-chromium') {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await expect(page.locator('.rates-key')).toHaveCount(3);
    await header.evaluate(node => node.scrollIntoView({ block: 'start', behavior: 'instant' }));
    const png = await page.screenshot({ path: info.outputPath('world-layout-b44-treasury-390.png'), scale: 'css', animations: 'disabled' });
    if (process.env.CI) {
      const encoded = png.toString('base64');
      console.log('B44G2:world-layout-b44-treasury-390:sha256=' + createHash('sha256').update(png).digest('hex'));
      for (let offset = 0; offset < encoded.length; offset += 2048)
        console.log('B44G2:world-layout-b44-treasury-390:' + offset + ':' + encoded.slice(offset, offset + 2048));
    }
    await info.attach('group2-us-treasury-390.png', { body: png, contentType: 'image/png' });
  }
});

test('one summary request supplies both the Treasury date and cards on load and retry', async ({ page }) => {
  await mockRates(page);
  let calls = 0;
  await page.route('**/my-stock-screener/report/rates.json', route => ++calls === 1
    ? route.fulfill({ status: 503, body: 'unavailable' })
    : route.fulfill({ contentType: 'application/json', body: ratesBody }));
  await page.goto('./?page=world');
  await expect(page.getByText('美債利率資料暫時無法顯示')).toBeVisible();
  const header = page.locator('.world-page-head');
  await expect(header).not.toContainText('美債資料日');
  expect(calls).toBe(1);
  await page.getByRole('button', { name: '重新載入', exact: true }).click();
  await expect(header).toContainText('美債資料日 2026/10/09');
  await expect(page.locator('.rates-key')).toHaveCount(3);
  expect(calls).toBe(2);
  await page.getByRole('group', { name: '世界頁面' }).getByRole('button', { name: '指數' }).click();
  await expect(header).not.toContainText('美債資料日');
  expect(calls).toBe(2);
});
