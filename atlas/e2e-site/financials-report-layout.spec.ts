import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockSite } from './mocks';
import { mockMissingTaiwanArchiveIndex } from './financials-fixture';
import { settleLayout } from './layout';
import { researchFixtureRoot } from './research-fixtures';

function gate() {
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  return { pending, release };
}

async function holdJson(page: Page, file: string, json: unknown) {
  const requested = gate(), response = gate();
  await page.route('**/my-stock-screener/report/' + file, async route => {
    requested.release();
    await response.pending;
    await route.fulfill({ json });
  });
  return { requested: requested.pending, release: response.release };
}

for (const populated of [true, false]) {
  test('price/volume summary stays in place when Taiwan reports resolve: ' + (populated ? 'populated' : 'no records'), async ({ page }) => {
    await mockSite(page);
    await mockMissingTaiwanArchiveIndex(page);
    await page.route('**/my-stock-screener/report/financials/2330.TW.json', route => route.fulfill({
      contentType: 'application/json', body: readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/tsmc-twd.json')),
    }));
    const chipsFile = JSON.parse(readFileSync(resolve(researchFixtureRoot, 'tw-chips.json'), 'utf8'));
    if (!populated) chipsFile.stocks = { '2317.TW': chipsFile.stocks['2330.TW'] };
    const chips = await holdJson(page, 'tw-chips.json', chipsFile);
    const month = '2026-10';
    const monthly = await holdJson(page, 'tw-monthly-revenue.json', {
      version: 1, unit: 'TWD', asOf: month, generatedAt: '2026-11-10',
      items: populated ? { '2330.TW': { yoy3: null, rows: [{ month, revenue: 100000000, reported: true,
        priorMonthRevenue: null, priorYearRevenue: null, mom: null, yoy: null }] } } : {},
    });
    const target = page.locator('summary').filter({ hasText: '價量分析' }).first();
    const getY = async () => {
      await settleLayout(page);
      // Page coordinates: WebKit scroll anchoring must not conceal a change in layout.
      return target.evaluate(el => el.getBoundingClientRect().top + window.scrollY);
    };
    try {
      await page.goto('./?page=financials&symbol=2330.TW&p=a', { waitUntil: 'domcontentloaded' });
      await Promise.all([monthly.requested, chips.requested]);
      await expect(target).toBeAttached();
      await expect(page.getByText('載入籌碼資料中…')).toBeAttached();
      await expect(page.getByText('載入月營收資料中…')).toBeAttached();
      const before = await getY();
      monthly.release();
      const monthCard = page.getByRole('region', { name: '台股月營收' });
      await expect(monthCard).toContainText(populated ? '2026-10：1 億元' : '目前沒有這檔股票的月營收紀錄');
      const afterMonth = await getY();
      chips.release();
      const chipSection = page.getByRole('region', { name: '籌碼', exact: true });
      await expect(chipSection).toHaveAttribute('aria-busy', 'false');
      await expect(chipSection).toContainText(populated ? '資料日' : '這檔股票目前沒有籌碼資料');
      const afterChips = await getY();
      test.info().annotations.push({ type: 'layout', description: JSON.stringify({ before, afterMonth, afterChips }) });
      expect(Math.max(before, afterMonth, afterChips) - Math.min(before, afterMonth, afterChips),
        JSON.stringify({ before, afterMonth, afterChips })).toBeLessThanOrEqual(2);
    } finally {
      monthly.release(); chips.release();
    }
  });
}
