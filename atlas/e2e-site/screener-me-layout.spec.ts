import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { expectNoSideScroll, openScreenerMore, picturePage, settleLayout } from './layout';
import { buildLargeUniverse } from './largeUniverse';
import { buildReport, mockSite } from './mocks';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;
const box = async (target: Locator) => {
  const { x, y, width, height } = (await target.boundingBox())!;
  return { left: x, right: x + width, top: y, bottom: y + height };
};
/** How many items share the first row of a list. */
const columns = (list: Locator) => list.evaluate(node => {
  const tops = [...node.children].map(child => Math.round(child.getBoundingClientRect().top));
  return tops.filter(top => top === tops[0]).length;
});

const status = {
  version: 1, generatedAt: '2026-10-28T10:00:00Z', summary: { ok: 9, late: 0, stale: 0, missing: 0 },
  sources: Array.from({ length: 9 }, (_, i) => ({ id: `source-${i}`, name: `測試資料來源 ${i + 1}`, market: 'TW', status: 'ok',
    dataDate: '2026-10-27', generatedAt: '2026-10-28T01:23:00Z', expectedDate: '2026-10-28', lagTradingDays: 0, reason: '資料日期正常' })),
  workflows: Array.from({ length: 5 }, (_, i) => ({ file: `job-${i}.yml`, name: `測試工作 ${i + 1}`, status: 'completed', conclusion: 'success',
    startedAt: '2026-10-28T00:00:00Z', updatedAt: '2026-10-28T01:00:00Z', url: `https://github.com/wudn9922/my-stock-screener/actions/runs/${i + 1}` })),
  financialsAudit: { version: 1, checkedAt: '2026-10-28T10:00:00Z', lanes: ['us', 'foreign', 'tw'].map(id => ({
    id, status: 'ok', checkedOn: '2026-10-28', total: 3904, warnings: [], stuck: [],
    groups: { stuck: 0, queued: 2143, none: 312, complete: 1449 },
    reasons: { stuck: [], queued: [['測試原因', 2143]], none: [['測試原因', 312]] },
  })) },
  archiveStaleUS: { observedAt: '2026-10-28T03:00:00Z', count: 20, signalOnly: 0, unknownIndex: 0, scanSessions: 21,
    reasonCounts: { 'us-source-revision': 11, 'incomplete-history': 5, 'insufficient-budget': 3, unknown: 1 } },
};

for (const [device, width, height] of sizes) {
  for (const group of ['tw_all', 'universe-tw']) test(`screener ${group} on ${device}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page, { report: buildReport(60), universe: buildLargeUniverse() });
    await page.goto(`./?page=screener&group=${group}`);
    const row = page.locator('.screener-row').first();
    await expect(row).toBeVisible();
    await expectNoSideScroll(page);
    if (width > 600) {
      const [head, list] = [page.locator('.screener-head'), page.locator('.screener-list')];
      if (width >= 1100) {
        // Each label ends where its numbers end.
        const [label, price] = [await box(head.getByRole('button', { name: /收盤／漲跌/ })), await box(row.locator('.row-quote'))];
        expect(Math.abs(label.right - price.right)).toBeLessThanOrEqual(2);
      }
      if (group === 'universe-tw' && width >= 1100) {
        const [meta, note] = [await box(page.locator('.screener-meta')), await box(page.locator('.screener-note'))];
        const left = (await box(list)).left;
        expect(Math.abs(meta.left - left)).toBeLessThanOrEqual(1);
        expect(Math.abs((await box(page.locator('.screener-scope'))).left - left)).toBeLessThanOrEqual(1);
        // Never a line each: the list starts right under them.
        expect((await box(head)).top - Math.max(meta.bottom, note.bottom)).toBeLessThanOrEqual(12);
        await page.locator('.screener-note').click();
        await expect(page.locator('.screener-note > span')).toBeVisible();
        await expectNoSideScroll(page);
        await page.locator('.screener-note').click();
      }
    }
    await page.locator('#main').evaluate(main => { main.scrollTop = 0; });
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath(`screener-layout-${group}-${device}.png`), scale: 'css' });
    // A wheel turn over the list scrolls the page: the search stays, everything above it leaves.
    await page.locator('#main').evaluate(main => { main.scrollTop = 600; });
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath(`screener-layout-${group}-${device}-scrolled.png`), scale: 'css' });
  });

  test(`data status on ${device}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page);
    await page.route('**/report/data-status.json', route => route.fulfill({ json: status }));
    await page.goto('./?page=console&view=status');
    const sources = page.getByRole('region', { name: '台股資料狀態' }).locator('.data-status-list');
    const jobs = page.getByRole('region', { name: '工作流程執行結果' }).locator('.data-status-list');
    await expect(sources.locator(':scope > li')).toHaveCount(9);
    await expectNoSideScroll(page);
    for (const list of [sources, jobs]) {
      if (width >= 1100) expect(await columns(list)).toBeGreaterThanOrEqual(2);
      else expect(await columns(list)).toBe(1);
    }
    if (width >= 1100) {
      // A label that wraps must not push its number below the others.
      const numbers = page.locator('.financials-audit-counts').first().locator('dd');
      await expect(numbers).toHaveCount(4);
      const tops = await numbers.evaluateAll(nodes => nodes.map(node => Math.round(node.getBoundingClientRect().top)));
      expect(Math.max(...tops) - Math.min(...tops)).toBeLessThanOrEqual(1);
      const line = await box(page.locator('.data-status-line').first());
      expect(line.bottom - line.top).toBeGreaterThanOrEqual(36);
    }
    await sources.locator('summary').first().click();
    await expect(sources.locator('.data-status-reason').first()).toBeVisible();
    await expectNoSideScroll(page);
    await picturePage(page, info.outputPath(`data-status-layout-${device}.png`));
  });

  test(`lists, app and parameters on ${device}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page);
    await page.goto('./?page=console&view=lists');
    const lists = page.locator('.list-manager-lists');
    await expect(lists.locator(':scope > li').first()).toBeVisible();
    await expectNoSideScroll(page);
    if (width >= 1100 && await lists.locator(':scope > li').count() > 1) expect(await columns(lists)).toBe(2);
    await picturePage(page, info.outputPath(`lists-layout-${device}.png`));
    await page.setViewportSize({ width, height });
    await page.goto('./?page=console&view=app');
    await expect(page.getByRole('region', { name: '版本更新' })).toBeVisible();
    await expectNoSideScroll(page);
    if (width >= 1100) {
      const [update, facts] = [await box(page.getByRole('region', { name: '版本更新' })), page.locator('.console-page .dialog-facts > div')];
      expect((await box(facts.first())).top - update.bottom).toBeGreaterThanOrEqual(12);
      // Each date stays beside its name.
      for (const fact of await facts.all())
        expect((await box(fact.locator('dd'))).left - (await box(fact.locator('dt'))).right).toBeLessThanOrEqual(24);
    }
    await picturePage(page, info.outputPath(`app-layout-${device}.png`));
    if (width < 1100) return;
    await page.setViewportSize({ width, height });
    await page.goto('./?page=console&view=parameters');
    await expect(page.getByRole('searchbox', { name: '搜尋已有參數股票' })).toBeVisible();
    // Both in one frame: the page slides in by 4px while it opens.
    const apart = await page.locator('.parameter-filters').evaluate(row => {
      const [search, count] = ['input[type="search"]', ':scope > .muted'].map(selector => row.querySelector(selector)!.getBoundingClientRect());
      return Math.abs((search!.top + search!.bottom) / 2 - (count!.top + count!.bottom) / 2);
    });
    expect(apart).toBeLessThanOrEqual(2);
    await picturePage(page, info.outputPath(`parameters-layout-${device}.png`));
  });
}

test('a portrait tablet starts the list high and keeps every setting under 更多', async ({ page }, info) => {
  await page.setViewportSize({ width: 834, height: 1194 });
  await mockSite(page, { report: buildReport(60), universe: buildLargeUniverse() });
  await page.goto('./?page=screener&group=universe-tw');
  const row = page.locator('.screener-row').first(), more = page.getByRole('button', { name: '更多', exact: true });
  await expect(row).toBeVisible();
  const settings = [page.getByRole('group', { name: '選股結果顯示方式' }), page.getByRole('combobox', { name: '選股結果欄位' }),
    page.getByRole('button', { name: '管理自選清單' }), page.locator('.screener-scope'), page.locator('.screener-meta'), page.locator('.screener-note')];
  for (const setting of settings) await expect(setting).toHaveCount(0);
  await expect(more).toHaveAttribute('aria-expanded', 'false');
  const closed = (await row.boundingBox())!.y - (await page.locator('#main').boundingBox())!.y;
  await info.attach('first-row', { body: String(closed) });
  expect(closed).toBeLessThanOrEqual(300);
  // The result count and the market switch stay in sight.
  await expect(page.locator('.screener-result-scope .result-count')).toBeVisible();
  await more.click();
  await expect(more).toHaveAttribute('aria-expanded', 'true');
  for (const setting of settings) await expect(setting).toBeVisible();
  await expectNoSideScroll(page);
  await page.screenshot({ path: info.outputPath('screener-layout-more-ipad-portrait.png'), scale: 'css' });
  await page.getByRole('button', { name: '精簡', exact: true }).click();
  await expect(page.locator('.screener-body')).toHaveAttribute('data-density', 'compact');
  await page.locator('.screener-note').click();
  await expect(page.locator('.screener-note > span')).toBeVisible();
  await expectNoSideScroll(page);
  await more.click();
  await expect(page.locator('#screener-more')).toHaveCount(0);
  // Phones and desktops have no such button: their settings stay where they were.
  for (const [width, height] of [[390, 844], [1440, 900]] as const) {
    await page.setViewportSize({ width, height });
    await expect(more).toHaveCount(0);
    for (const index of [0, 2, 3, 4, 5]) await expect(settings[index]!).toHaveCount(1);
  }
  await page.setViewportSize({ width: 834, height: 1194 });
  await openScreenerMore(page);
});

test('a MEXC link without a pair keeps the page margins and a normal button', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockSite(page);
  await page.goto('./?page=mexc');
  const state = page.locator('.page-state').filter({ hasText: '這個連結沒有有效的 MEXC 交易對' });
  await expect(state).toBeVisible();
  const back = await box(state.getByRole('button', { name: '返回', exact: true }));
  expect(back.right - back.left).toBeLessThan(200);
});
