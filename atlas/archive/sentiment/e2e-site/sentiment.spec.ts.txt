import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const weeklyAsset = '**/my-stock-screener/sentiment/sentiment-latest.json';
const marketNav = (page: Page) => page.getByRole('navigation', { name: '市場分頁' });

test('the weekly sentiment entry renders the real labelled seed without mixing daily-report data', async ({ page }, info) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/latest.json', route => route.fulfill({ status: 503 }));
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  await page.goto('./?page=markets&market=tw');
  const sentiment = marketNav(page).getByRole('link', { name: '股市情緒', exact: true });
  await expect(sentiment).toHaveAttribute('href', '?page=sentiment');
  await sentiment.click();
  await expect(page).toHaveURL(/\?page=sentiment$/);
  await expect(sentiment).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { level: 1, name: '股市情緒' })).toBeVisible();
  const body = page.locator('.sentiment-page');
  await expect(body.getByText('試跑範例 · 非正式報告', { exact: true })).toBeVisible();
  await expect(body.getByText('採樣期間 未提供', { exact: true })).toBeVisible();
  await expect(body.locator('time').first()).toHaveAttribute('datetime', '2026-12-14');
  await expect(body.getByText(/線上聲量占比，不代表實際部位.*不是投資建議/)).toBeVisible();
  const summary = body.getByRole('region', { name: '試跑重點' });
  await expect(summary).toContainText('散戶網路評論（6,765 則）：看空占比最高 42.5%');
  await expect(summary).not.toContainText('分析師評論（24 則）');
  await expect(summary).toContainText('分析師評論（19 則）：看空占比最高 68.4%');
  const tw = body.getByRole('table', { name: '台股看多看空比例' });
  const us = body.getByRole('table', { name: '美股看多看空比例' });
  expect(await summary.evaluate(node => !!(node.compareDocumentPosition(document.querySelector('.sentiment-table')!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
  for (const table of [tw, us]) await expect(table.getByRole('row')).toHaveCount(4);
  const taiwanRetail = tw.getByRole('row', { name: /散戶網路評論/ });
  await expect(taiwanRetail).toContainText('6,765 則');
  await expect(taiwanRetail).toContainText('含離題');
  await expect(taiwanRetail.getByText('看空 42.5%', { exact: true })).toBeVisible();
  await expect(us.getByRole('row', { name: /散戶網路評論/ })).toContainText('未提供');
  await expect(us.getByRole('row', { name: /散戶網路評論/ })).not.toContainText('0 則');
  await expect(us.getByRole('row', { name: /YouTube/ })).toContainText('13 支');
  await expect(body.locator('.sentiment-highlights').getByRole('link')).toHaveCount(0);
  await expect(body.getByText('未提供與上週比較。')).toHaveCount(2);
  await settleLayout(page);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  expect(await sentiment.evaluate(el => el.getBoundingClientRect().width)).toBeGreaterThanOrEqual(44);
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await page.screenshot({ path: info.outputPath('pwa-atlas-sentiment-390.png'), scale: 'css' });
  }
});

test('the direct sentiment summary prefers the largest available sample in each market', async ({ page }) => {
  await mockSite(page);
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  await page.goto('./?page=sentiment');
  const summary = page.getByRole('region', { name: '試跑重點' });
  await expect(summary.getByRole('listitem').first()).toContainText(
    '散戶網路評論（6,765 則）：看空占比最高 42.5%',
  );
  await expect(summary.getByRole('listitem').last()).toContainText('分析師評論（19 則）：看空占比最高 68.4%');
});

const sampleCohort = (bullish_pct: number, bearish_pct: number, neutral_pct: number, sample_size: number) => ({
  bullish_pct, bearish_pct, neutral_pct, sample_size,
  wow_change_pp: { bullish: 5, bearish: -3, neutral: -2 },
});
const syntheticReport = (week: '20' | '27') => ({
  schema_version: 1, kind: 'report', sample_date: null,
  generated_at: `2026-12-${week}T22:00:00+08:00`,
  period: { start: `2026-12-${week === '20' ? '14' : '21'}`, end: `2026-12-${week}` },
  markets: {
    tw: { retail: null, youtube: null, analysts: week === '20' ? sampleCohort(55, 25, 20, 20) : sampleCohort(20, 60, 20, 35) },
    us: { retail: null, youtube: null, analysts: sampleCohort(30, 30, 40, 10) },
  },
  summary: `自動化驗收用報告 ${week}`,
  highlights: [{
    market: 'tw', stance: 'bearish', summary: '合成測試論點', source_name: '驗收來源',
    date: `2026-12-${week}`, url: 'https://example.org/sentiment-fixture',
  }],
  excluded: { tw: { retail: null, youtube: null, analysts: 0 }, us: { retail: null, youtube: null, analysts: null } },
  notes: ['僅測試使用的合成資料。'],
});

test('one data path replaces the weekly report and recovers from invalid and unavailable data without a route change', async ({ page }) => {
  await mockSite(page);
  let version: 'invalid' | 'error' | '20' | '27' = 'invalid';
  await page.route(weeklyAsset, route => {
    if (version === 'invalid') return route.fulfill({ status: 200, body: '<html>not a sentiment report</html>' });
    if (version === 'error') return route.fulfill({ status: 503 });
    return route.fulfill({ json: syntheticReport(version) });
  });
  await page.goto('./?page=sentiment');
  const failure = page.getByRole('alert').filter({ hasText: '無法顯示股市情緒報告' });
  await expect(failure).toBeVisible();
  version = 'error';
  const rejects = page.waitForResponse(response => response.url().endsWith('/sentiment-latest.json') && response.status() === 503);
  await failure.getByRole('button', { name: '重新載入', exact: true }).click();
  await rejects;
  await expect(failure).toBeVisible();
  version = '20';
  await failure.getByRole('button', { name: '重新載入', exact: true }).click();
  const report = page.locator('.sentiment-page');
  await expect(report.getByText('自動化驗收用報告 20', { exact: true })).toBeVisible();
  await expect(report.getByText('最新一期報告', { exact: true })).toBeVisible();
  await expect(report.getByText(/產生時間 2026\/12\/20 22:00（台北）/)).toBeVisible();
  await expect(report.getByText('台股 · 分析師評論：0 則')).toBeVisible();
  const tw = report.getByRole('table', { name: '台股看多看空比例' });
  await expect(tw.getByRole('row', { name: /YouTube/ })).toContainText('未提供');
  await expect(tw.getByRole('row', { name: /YouTube/ })).not.toContainText('0 支');
  await expect(tw).toContainText('看多 +5');
  await expect(tw).toContainText('看空 −3');
  const source = report.getByRole('link', { name: '驗收來源（另開分頁）' });
  await expect(source).toHaveAttribute('href', 'https://example.org/sentiment-fixture');
  await expect(source).toHaveAttribute('rel', 'noopener noreferrer');
  expect((await source.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await source.focus();
  await expect(source).toBeFocused();

  version = '27';
  await report.getByRole('button', { name: '重新整理報告' }).click();
  await expect(report.getByText('自動化驗收用報告 27', { exact: true })).toBeVisible();
  await expect(report.getByText('自動化驗收用報告 20', { exact: true })).toHaveCount(0);
  await expect(tw).toContainText('35 則');
  await expect(tw).toContainText('看空 60.0%');
  await expect(report.locator('time[datetime="2026-12-27T22:00:00+08:00"]')).toHaveCount(1);
  await expect(page).toHaveURL(/\?page=sentiment$/);
  await page.reload();
  await expect(report.getByText('自動化驗收用報告 27', { exact: true })).toBeVisible();
});


test('500px and 390px sample descriptions open outside the narrow table column', async ({ page }, info) => {
  await mockSite(page);
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  await page.goto('./?page=sentiment');
  for (const width of [500, 390]) {
    await page.setViewportSize({ width, height: 844 });
    const panel = page.getByRole('region', { name: '台股', exact: true });
    const details = panel.locator('details');
    await expect(panel.locator('.sentiment-basis').first()).toBeHidden();
    await expect(details.getByText(/含離題/)).toBeHidden();
    await details.locator('summary').click();
    await expect(details.getByText(/含離題/)).toBeVisible();
    expect(await details.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await page.screenshot({ path: info.outputPath('batch20-sentiment-' + width + '.png') });
    await details.locator('summary').click();
  }
});
