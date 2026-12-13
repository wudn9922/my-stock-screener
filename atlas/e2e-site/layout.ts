import type { Page } from '@playwright/test';

/** Wait for font substitution and the following renders before reading geometry. */
export async function settleLayout(page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  });
}

/** Cards share the shell's scroll owner; wider tables retain a bounded virtual list. */
export function resultScroller(page: Page) {
  return page.locator(page.viewportSize()!.width <= 600 ? '#main' : '.screener-list');
}
