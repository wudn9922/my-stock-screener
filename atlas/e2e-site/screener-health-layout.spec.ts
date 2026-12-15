import './screener-cards.scenario';
import { resultScroller, settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { isCompactConsole } from './console-nav';
import { buildReport, mockSite } from './mocks';

for (const short of [false, true]) test(`screener data health follows the virtual list without overlap${short ? ' on a short 390px phone' : ''}`, async ({ page }) => {
  await mockSite(page);
  if (short) await page.setViewportSize({ width: 390, height: 520 });
  await page.goto('./?page=screener&group=tw_all');
  const list = resultScroller(page); await expect(list).toBeVisible();
  await expect(page.locator('.screener-row').first()).toBeVisible();
  if (page.viewportSize()!.width <= 600) {
    expect(await page.locator('.screener-list').evaluate(el => el.scrollHeight - el.clientHeight)).toBe(0);
  }
  // The virtualized rows must remain reachable via their actual scroll owner.
  expect(await list.evaluate(el => el.scrollHeight)).toBeGreaterThan(await list.evaluate(el => el.clientHeight));
  await list.evaluate(el => { el.scrollTop = 2000; });
  await expect.poll(() => list.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
  if (isCompactConsole(page)) {
    // Phones and tablets show data health under 我的 › 資料狀態, so nothing follows the list here any more.
    await expect(page.locator('.data-health')).toHaveCount(0);
    expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    return;
  }
  const health = page.locator('.data-health'); const summary = health.locator(':scope > summary');
  await summary.scrollIntoViewIfNeeded(); await expect(summary).toBeVisible();
  await settleLayout(page);
  const separation = await page.evaluate(() => ({
    health: document.querySelector('.data-health')!.getBoundingClientRect().top,
    list: document.querySelector('.screener-list')!.getBoundingClientRect().bottom,
  }));
  expect(separation.health).toBeGreaterThanOrEqual(separation.list);
  await summary.click(); await expect(health).toHaveAttribute('open', '');
  const retry = health.getByRole('button', { name: /重新檢查|檢查中/ }); await retry.scrollIntoViewIfNeeded();
  await expect(retry).toBeVisible();
  const last = health.locator('.health-entries > li').last(); await last.scrollIntoViewIfNeeded(); await expect(last).toBeVisible();
  await settleLayout(page);
  const main = await page.locator('#main').boundingBox(); const lastBox = await last.boundingBox();
  expect(lastBox!.y + lastBox!.height).toBeLessThanOrEqual(main!.y + main!.height + 1);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: `test-results/site/screener-health-${short ? 'short' : 'normal'}.png` });
});

test('[b14-b] detailed desktop rows add RS, compact remains simpler', async ({ page }, testInfo) => {
  if (testInfo.project.name === 'mobile-chromium') await page.setViewportSize({ width: 600, height: 900 });
  const report = buildReport(20) as ReturnType<typeof buildReport> & {
    groups: { key: string; items: { metrics: { rsRank?: number } }[] }[];
  };
  const group = report.groups.find(candidate => candidate.key === 'tw_all')!;
  for (const item of group.items) item.metrics.rsRank = 73;
  await mockSite(page, { report });
  await page.goto('./?page=screener&group=tw_all');
  const row = page.locator('.screener-row').first();
  await expect(row).toBeVisible();
  await expect(page.getByText('篩選來源：市場／策略群組')).toBeVisible();
  await expect(page.getByRole('combobox', { name: '自選清單篩選來源' })).toHaveCount(0);
  const width = page.viewportSize()!.width;
  if (width >= 1100) {
    await expect(page.locator('.screener-head')).toContainText('RS 百分位');
    await expect(page.locator('.screener-head')).toContainText('MA20 乖離');
    await expect(page.locator('.screener-head')).not.toContainText('備註');
    await expect(row.locator('.row-rs')).toHaveText('73');
  }
  if (width === 600 || width === 1440)
    await page.screenshot({ scale: "css", path: testInfo.outputPath(`pwa-atlas-b14-b-040-${width}.png`) });
  await page.getByRole('button', { name: '精簡', exact: true }).click();
  await expect(row.locator('.row-rs')).toHaveCount(0);
});

test('US market and optional group deep links keep the observed New York date and full signed candidate reasons', async ({ page }) => {
  const report = buildReport(45);
  report.reportDate = '2026-12-15';
  report.generatedAt = '2026-12-15T08:30:00+08:00';
  const groups = report.groups as { key: string; market: string; items: unknown[] }[];
  const us = groups.find(g => g.market === 'US')!;
  us.items = [{ symbol: 'AAPL', name: 'Apple', asOf: '2026-12-14', close: 39.51, status: 'matched',
    note: '均線潛伏 | 現價:39.51 | 近MA22(-2.56%) / 近MA64(+0.72%) | MA22:40.55' }];
  await mockSite(page, { report });
  await page.goto('./?page=screener&market=us');
  await expect(page).toHaveURL(/page=screener&market=us$/);
  await expect(page.locator('.screener-row').first()).toContainText('AAPL');
  await expect(page.locator('.screener-row').first()).toHaveAttribute('title', /接近 MA22（-2.6%）、MA64（\+0.7%）/);
  await expect(page.locator('.screener-row').first()).not.toHaveAttribute('title', /現價:39/);
  const dataDate = page.getByText('資料日 2026/12/14（美東）', { exact: true });
  await expect(dataDate).toBeVisible();
  await expect(dataDate).toHaveAttribute('title', '報告產生時間 2026/12/15 08:30（台北）');
  await dataDate.click();
  await expect(page.locator('.screener-generated-date[data-show="true"]')).toBeVisible();
  await dataDate.press('Escape');
  await expect(page.locator('.report-date')).toBeHidden();
  await page.getByRole('button', { name: '查看 AAPL 名單原因' }).click();
  const dialog = page.getByRole('dialog', { name: /AAPL.*名單原因/ });
  await expect(dialog).toContainText('接近 MA22（-2.6%）、MA64（+0.7%）');
  await dialog.locator('summary').getByText('完整判定資料').press('Enter');
  await expect(dialog.getByText(/均線潛伏 \| 現價:39.51/)).toBeVisible();
  await page.goto(`./?page=screener&market=us&group=${us.key}`);
  await expect(page).toHaveURL(new RegExp(`page=screener&market=us&group=${us.key}$`));
  await expect(page.locator('.screener-row').first()).toContainText('AAPL');
});

test('screener comparison preserves usable portrait tablet list and the existing phone scroll owner', async ({ page }, info) => {
  await mockSite(page, { report: buildReport(200) });
  await page.route('**/report/screener-history/index.json', route =>
    route.fulfill({ json: { version: 1, markets: { TW: ['2026-10-07', '2026-10-08'], US: [] } } }));
  await page.goto('./?page=screener&group=tw_all');
  for (const [width, height] of [[1440, 900], [1194, 834], [834, 1194], [820, 1180], [390, 844]] as const) {
    await page.setViewportSize({ width, height });
    await expect(page.locator('.screener-delta')).toBeVisible();
    await expect(page.locator('.screener-row').first()).toBeVisible();
    await settleLayout(page);
    const result = await page.locator('.screener-list').evaluate(node => ({
      height: Math.round(node.getBoundingClientRect().height), overflow: node.scrollHeight - node.clientHeight,
    }));
    if (width > 600 && width < 1100) {
      expect(result.height).toBeGreaterThan(500);
      expect(result.overflow).toBeGreaterThan(0);
    }
    if (width <= 600) expect(result.overflow).toBe(0);
    await info.attach(`screener-${width}x${height}-dimensions`, { body: JSON.stringify(result), contentType: 'application/json' });
  }
});
