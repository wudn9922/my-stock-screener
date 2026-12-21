import { expect, type Locator, type Page } from '@playwright/test';

/** Assert the user-facing compact value AND the original precise data. */
export async function expectInspectionVolume(page: Page, value: Locator, exact: string, compact: string) {
  const narrow = (page.viewportSize()?.width ?? Infinity) <= 480;
  await expect(value).toHaveText(narrow ? compact : exact);
  if (narrow && compact !== exact) {
    await expect(value).toHaveAttribute('title', new RegExp(exact.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  }
}

export async function expectInspectionDate(page: Page, node: Locator, date: string) {
  const sameYear = await page.evaluate(year => new Date().getFullYear() === year, Number(date.slice(0,4)));
  const narrow = (page.viewportSize()?.width ?? Infinity) <= 480;
  const shown = narrow ? (sameYear ? date.slice(5) : date).replaceAll('-', '/') : date;
  await expect(node.locator('.inspection-prices')).toContainText(shown + ' · O ');
  await expect(node).toHaveAttribute('title', new RegExp('^' + date + ' · O '));
}
