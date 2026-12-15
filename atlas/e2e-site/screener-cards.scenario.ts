import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { archives, clock } from './archive-fixture';
import { mockDeviceAccount } from './account-fixture';
import { resultScroller, settleLayout } from './layout';
import { buildReport, dailyBars, mockSite } from './mocks';

test('147 US results: sticky headings, viewport-only archive cards and device display density', async ({ page }) => {
  const report = buildReport();
  const group = (report.groups as { key: string; items: unknown[] }[]).find(row => row.key === 'us_all')!;
  const symbols = Array.from({ length: 147 }, (_, i) => 'Q' + String.fromCharCode(65 + Math.floor(i / 26), 65 + i % 26));
  group.items = symbols.map((symbol, i) => ({
    symbol, name: 'Example Company ' + i, asOf: report.reportDate, status: 'matched',
    close: 120 + i, changePct: i % 2 ? 3 : -2, maList: [20], maValues: { 20: 120 }, metrics: { rsRank: 99 - i % 99 },
  }));
  await page.clock.setFixedTime(clock);
  // Only an authorized device (not a guest) should retain display preferences on reload.
  await mockDeviceAccount(page);
  await mockSite(page, { report });
  const requests = await archives(page, symbols);
  const indices = () => requests.filter(path => path.startsWith('index/'));
  let proxy = 0;
  await page.route('**/functions/v1/market-chart**', route => { proxy++; return route.abort(); });
  await page.goto('./?page=screener&group=us_all');
  const first = page.locator('.screener-row').first();
  const simple = page.getByRole('button', { name: '精簡', exact: true });
  const detail = page.getByRole('button', { name: '詳細', exact: true });
  await expect(detail).toHaveAttribute('aria-pressed', 'true');
  await expect(first).toContainText('QAA');
  await settleLayout(page);
  const phone = page.viewportSize()!.width <= 600;
  if (phone) {
    await expect(first.locator('.screener-sparkline svg')).toHaveAccessibleName('封存近 60 個交易日收盤走勢');
    await expect(first.locator('.card-rs')).toHaveText('RS 百分位 99');
    await expect(first.locator('.ma-pill').first()).toContainText('距 MA20');
    await expect(first.locator('.card-pe-label')).toHaveText('本益比');
    await expect(first.locator('.card-pe-label')).toBeVisible();
    // QAA is absent from the valuation fixture. Wait for its resolved label;
    // otherwise the title can change between reading it and taking the AX snapshot.
    const pe = '暫無 EPS 資料';
    await expect(first.locator('.row-pe')).toHaveAttribute('title', pe);
    const tree = await first.ariaSnapshot();
    expect(tree.match(/MA20/g)).toHaveLength(1);
    expect(tree.split(pe)).toHaveLength(2);
    expect(await first.evaluate(el => {
      const owners: string[] = [];
      for (let node = el.parentElement; node; node = node.parentElement) {
        if (/^(auto|scroll)$/.test(getComputedStyle(node).overflowY) && node.scrollHeight > node.clientHeight) owners.push(node.id);
      }
      return owners;
    })).toEqual(['main']);
    expect(indices().length).toBeGreaterThan(0);
    expect(indices().length).toBeLessThan(15);
    expect(indices().join(',')).not.toContain('QCU');
  } else {
    await expect(page.locator('.screener-sparkline')).toHaveCount(0);
    expect(requests).toHaveLength(0);
  }
  const before = indices().length;
  console.info('147 symbols, initial index/CSV:', before, requests.length - before);
  const main = page.locator('#main');
  const owner = resultScroller(page);
  if (!phone) await main.evaluate(el => el.scrollTop = el.scrollHeight);
  await owner.evaluate(el => el.scrollTop = el.scrollHeight / 2);
  await expect(page.locator('.screener-row', { hasText: 'QCU' })).toBeVisible();
  if (phone) {
    await expect.poll(() => indices().length).toBeGreaterThan(before);
    await expect(page.locator('.screener-sparkline svg').first()).toBeVisible();
    expect(indices().length).toBeLessThan(32);
  }
  await settleLayout(page);
  console.info('147 symbols, cumulative midpoint index/CSV:', indices().length, requests.length - indices().length);
  const tools = (await page.locator('.screener-tools').boundingBox())!;
  const head = (await page.locator('.screener-head').boundingBox())!;
  expect(Math.abs(tools.y - (await main.boundingBox())!.y)).toBeLessThanOrEqual(1);
  expect(Math.abs(tools.y + tools.height - head.y)).toBeLessThanOrEqual(1);
  expect(proxy).toBe(0);
  await owner.evaluate(el => el.scrollTop = 0);
  await main.evaluate(el => el.scrollTop = 0);
  await simple.click();
  await expect(first.locator('.row-quote b, .row-pe, .screener-card-data')).toHaveCount(0);
  await expect(first.locator('.change-pill')).toBeVisible();
  await page.reload();
  await expect(simple).toHaveAttribute('aria-pressed', 'true');
  await expect(first).toContainText('QAA');
  await detail.click();
  await page.reload();
  await expect(detail).toHaveAttribute('aria-pressed', 'true');
  await expect(first.locator('.row-quote b')).toHaveText('120.00');
  expect(proxy).toBe(0);
});

test('the Taiwan screener card spark takes its color from the displayed daily change', async ({ page }) => {
  await page.setViewportSize({ width: 600, height: 900 });
  await page.clock.setFixedTime(clock);
  const report = buildReport();
  const group = (report.groups as { key: string; items: unknown[] }[]).find(row => row.key === 'tw_all')!;
  const symbol = '4916.TW';
  const bars = dailyBars(symbol).slice(-60);
  const archiveRise = bars.at(-1)!.close > bars[0]!.close;
  // Force the displayed day change to have the opposite sign of the archived path.
  group.items = [{
    symbol, name: '事欣科', close: 45, changePct: archiveRise ? -2.38 : 2.38, asOf: report.reportDate,
    maList: [20], maValues: { 20: 43 }, metrics: { rsRank: 95 },
  }];
  await mockSite(page, { report });
  await archives(page, [symbol]);
  await page.goto('./?page=screener&group=tw_all');
  const row = page.locator('.screener-row', { hasText: '事欣科' });
  const tone = archiveRise ? 'down' : 'up';
  await expect(row.locator('.row-quote')).toHaveClass(new RegExp(tone));
  await expect(row.locator('.change-pill')).toContainText('2.38%');
  await expect(row.locator('.screener-sparkline path')).toHaveAttribute('stroke', `var(--${tone})`);
});
