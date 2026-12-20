import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { settleLayout } from './layout';
import { buildReport, mockSite } from './mocks';

async function expectTouchTargets(page: Page, scope = 'body') {
  await settleLayout(page);
  const undersized = await page.locator(scope).evaluate(root => {
    const controls = root.querySelectorAll<HTMLElement>(
      'button, a[href], summary, input, select, textarea, [role=button], [role=tab], [role=switch], .fs-handle',
    );
    return Array.from(controls).flatMap(control => {
      // Checkbox labels activate their input. Screen-reader-only file inputs have a visible trigger.
      if (control.classList.contains('sr-only') || !control.getClientRects().length ||
          getComputedStyle(control).visibility !== 'visible') return [];
      const label = control.matches('input[type=checkbox], input[type=radio]') && control.closest('label');
      const rect = (label || control).getBoundingClientRect();
      if (rect.width >= 44 && rect.height >= 44) return [];
      // Do not count an expanded pseudo-element unless it actually hits the same
      // control at all four corners, centre and edge midpoints.
      const pad = getComputedStyle(control, '::before');
      if (pad.content === '""' && pad.position === 'absolute') {
        const x = rect.left + parseFloat(pad.left), y = rect.top + parseFloat(pad.top);
        const w = parseFloat(pad.width), h = parseFloat(pad.height);
        if (w >= 44 && h >= 44 && [x + 1, x + w / 2, x + w - 1].every(left =>
          [y + 1, y + h / 2, y + h - 1].every(top => control.contains(document.elementFromPoint(left, top))),
        )) return [];
      }
      return [{ name: control.getAttribute('aria-label') || control.id || control.innerText.slice(0, 30),
        width: rect.width, height: rect.height }];
    });
  });
  expect(undersized).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
}

test('390px screener: groups, filters, draft and applied removal, and list actions have 44px targets', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-10-17T02:00:00.000Z'));
  await mockMarketLogin(page);
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  await page.goto('./?page=screener&group=universe-us&f=vol:700000');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(page.locator('.screener-why').first()).toBeVisible();
  await expectTouchTargets(page);
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('textbox', { name: /自訂20日平均成交量下限/ }).fill('10');
  await expect(sheet.locator('.fs-selection button').first()).toBeVisible();
  await expectTouchTargets(page, '.fs-sheet');
  await sheet.getByRole('button', { name: /^套用/ }).click();
  await expect(page.locator('.filter-chip')).toContainText('10 股');
  await expectTouchTargets(page);
  await page.getByRole('button', { name: /^移除條件：/ }).click();
  await expect(page.locator('.filter-chip')).toHaveCount(0);
});

test('390px chart: view, period, and indicator controls have 44px targets', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-10-17T02:00:00.000Z'));
  await mockMarketLogin(page);
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.getByTestId('valuation-help-toggle')).toBeVisible();
  await expect(page.getByRole('button', { name: '週期 5m' })).toBeInViewport({ ratio: 1 });
  await expectTouchTargets(page);
  await page.locator('.chart-toolbar').getByRole('button', { name: '管理指標', exact: true }).click();
  await expect(page.locator('.bottom-sheet .indicator-panel')).toBeVisible();
  await expectTouchTargets(page, '.bottom-sheet');
});

test('390px watchlist: both the list and its quote details have 44px targets', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-10-17T02:00:00.000Z'));
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/trending-stocks.json', route => route.fulfill({ json: {
    version: 1, source: 'line', fetchedAt: '2026-10-27T01:00:00+08:00', sentAt: '2026-10-27T01:05:00+08:00',
    symbols: ['NVDA', 'AAPL', 'MSFT'],
  } }));
  await page.goto('./?page=watchlist');
  await expect(page.locator('.wb-rows .wb-row')).toHaveCount(3);
  await expectTouchTargets(page);
  await page.getByRole('button', { name: '開啟行情明細' }).click();
  await expect(page.locator('.wb-detail')).toBeVisible();
  await expectTouchTargets(page);
});
