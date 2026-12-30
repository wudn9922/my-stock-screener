import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, type Locator, type Page } from '@playwright/test';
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
  let count = 0;
  await page.route('**/my-stock-screener/report/' + file, async route => {
    count++;
    requested.release();
    await response.pending;
    await route.fulfill({ json });
  });
  return { requested: requested.pending, release: response.release, count: () => count };
}

for (const outcome of ['populated', 'no records', 'invalid payload'] as const) {
  test('Taiwan financial report layout after delayed responses: ' + outcome, async ({ page }) => {
    const populated = outcome === 'populated';
    await mockSite(page);
    await mockMissingTaiwanArchiveIndex(page);
    await page.route('**/my-stock-screener/report/financials/2330.TW.json', route => route.fulfill({
      contentType: 'application/json', body: readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/tsmc-twd.json')),
    }));
    const chipsFile = JSON.parse(readFileSync(resolve(researchFixtureRoot, 'tw-chips.json'), 'utf8'));
    if (!populated) chipsFile.stocks = { '2317.TW': chipsFile.stocks['2330.TW'] };
    const chips = await holdJson(page, 'tw-chips.json', outcome === 'invalid payload' ? ['invalid'] : chipsFile);
    const month = '2026-10';
    const monthly = await holdJson(page, 'tw-monthly-revenue.json', outcome === 'invalid payload' ? {} : {
      version: 1, unit: 'TWD', asOf: month, generatedAt: '2026-11-10',
      items: populated ? { '2330.TW': { yoy3: null, rows: [{ month, revenue: 100000000, reported: true,
        priorMonthRevenue: null, priorYearRevenue: null, mom: null, yoy: null }] } } : {},
    });
    const target = page.locator('.financials-page-body > .fin-foot');
    const getY = async () => {
      await settleLayout(page);
      // Page coordinates: WebKit scroll anchoring must not conceal a change in layout.
      return target.evaluate(el => el.getBoundingClientRect().top + window.scrollY);
    };
    const expectCompact = async (card: Locator) => {
      const height = await card.evaluate(el => el.getBoundingClientRect().height);
      expect(height).toBeGreaterThan(0);
      expect(height).toBeLessThanOrEqual(120);
      test.info().annotations.push({ type: 'compact-height', description: String(height) });
    };
    try {
      await page.goto('./?page=financials&symbol=2330.TW&part=overview&p=a', { waitUntil: 'domcontentloaded' });
      await monthly.requested;
      await expect(target).toBeAttached();
      await expect(page.locator('.fin-quarter')).toBeVisible();
      // The footer is the real trailing anchor after the duplicate volume fold was removed.
      await expect(page.locator('.financials-page-body summary').filter({ hasText: '價量分析' })).toHaveCount(0);
      await expect(page.getByText('載入月營收資料中…')).toBeAttached();
      const before = await getY();
      monthly.release();
      const monthCard = page.getByRole('region', { name: '台股月營收' });
      await expect(monthCard).toContainText(populated ? '2026-10：1 億元' : outcome === 'no records' ? '目前沒有這檔股票的月營收紀錄' : '月營收資料暫時無法取得');
      const afterMonth = await getY();
      test.info().annotations.push({ type: 'layout', description: JSON.stringify({ before, afterMonth }) });
      if (populated) {
        expect(Math.abs(afterMonth - before)).toBeLessThanOrEqual(2);
      } else {
        await expectCompact(monthCard);
        expect(afterMonth).toBeLessThan(before);
        if (outcome === 'invalid payload') {
          await page.route('**/report/tw-monthly-revenue.json', route => route.fulfill({ json: {
            version: 1, unit: 'TWD', asOf: month, generatedAt: '2026-11-10', items: {},
          } }));
          await monthCard.getByRole('button', { name: '重試' }).click();
          await expect(monthCard).toContainText('目前沒有這檔股票的月營收紀錄');
        }
        await expect(monthCard.getByRole('button', { name: '重試' })).toHaveCount(0);
      }

      // 籌碼 is a view of the chart page; the next card there is the trailing anchor of the delayed report.
      await page.goto('./?page=chart&symbol=2330.TW&tf=1D&view=chips', { waitUntil: 'domcontentloaded' });
      await chips.requested;
      const chipView = page.getByRole('region', { name: '籌碼', exact: true });
      const chipSection = chipView.locator('.fin-chips-section');
      await expect(chipView.getByText('載入籌碼資料中…')).toBeAttached();
      const nextCard = chipView.getByRole('region', { name: '法人買賣超', exact: true });
      await expect(nextCard).toBeAttached();
      // Relative to the view itself, so a late quote in the stock header above cannot count as a shift.
      const getChipsY = async () => {
        await settleLayout(page);
        return nextCard.evaluate(el => el.getBoundingClientRect().top - el.closest('.stock-view')!.getBoundingClientRect().top);
      };
      const beforeChips = await getChipsY();
      chips.release();
      await expect(chipSection).toHaveAttribute('aria-busy', 'false');
      await expect(chipSection).toContainText(populated ? '資料日' : outcome === 'no records' ? '這檔股票目前沒有外資持股資料' : '無法辨識');
      const afterChips = await getChipsY();
      test.info().annotations.push({ type: 'chips-layout', description: JSON.stringify({ beforeChips, afterChips }) });
      if (populated) {
        expect(Math.abs(afterChips - beforeChips)).toBeLessThanOrEqual(2);
      } else {
        await expectCompact(chipSection.locator('.chip-report-slot'));
        expect(afterChips).toBeLessThan(beforeChips);
      }
      await page.getByTestId('chips-part-holders').click();
      await expect(chipSection).toContainText(populated ? '資料日' : outcome === 'no records' ? '這檔股票目前沒有股東人數資料' : '無法辨識');
    } finally {
      monthly.release(); chips.release();
    }
  });
}


test('0050.TW starts without company report slots or requests', async ({ page }) => {
  await mockSite(page);
  await mockMissingTaiwanArchiveIndex(page);
  const chips = await holdJson(page, 'tw-chips.json', {});
  const monthly = await holdJson(page, 'tw-monthly-revenue.json', {});
  try {
    await page.goto('./?page=financials&symbol=0050.TW', { waitUntil: 'load' });
    const target = page.locator('.financials-page-body > .fin-foot');
    await expect(target).toBeAttached();
    await settleLayout(page);
    const y = () => target.evaluate(el => el.getBoundingClientRect().top + window.scrollY);
    const before = await y();
    for (const name of ['台股月營收', '籌碼']) {
      await expect(page.getByRole('region', { name, exact: true })).toHaveCount(0);
    }
    monthly.release(); chips.release();
    await settleLayout(page);
    expect([monthly.count(), chips.count()]).toEqual([0, 0]);
    expect(Math.abs(await y() - before)).toBeLessThanOrEqual(2);
  } finally {
    monthly.release(); chips.release();
  }
});
