import { expect, type Page } from '@playwright/test';

/** Wait for font substitution and the following renders before reading geometry. */
export async function settleLayout(page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  });
}

/** The screener list scrolls with the page at every width: the shell is its only scroll owner. */
export function resultScroller(page: Page) {
  return page.locator('#main');
}

/** Tablets keep 精簡／詳細, 欄位, 篩選來源 and the notes about the source behind 更多. */
export async function openScreenerMore(page: Page): Promise<void> {
  const width = page.viewportSize()!.width;
  if (width <= 600 || width >= 1100) return;
  const more = page.locator('.screener-more-toggle');
  if (await more.getAttribute('aria-expanded') !== 'true') await more.click();
  await expect(page.locator('#screener-more')).toBeVisible();
}

/** The actual native canvas rows, not a projected fraction of the candle host. */
export async function expectForeignChartAboveDock(page: Page) {
  const chart = page.getByTestId('chart');
  const paneSelector = '.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)';
  const axisSelector = '.tv-lightweight-charts tr:last-child:has(td:nth-child(2) canvas)';
  await expect(page.getByRole('navigation', { name: '主要頁面' })).toBeVisible();
  await expect(chart.locator(paneSelector).nth(1)).toBeVisible();
  await expect.poll(() => chart.evaluate((host, { paneSelector, axisSelector }) => {
    const clip = host.closest('.site-main')!.getBoundingClientRect();
    const dock = document.querySelector('.site-tabbar')!.getBoundingClientRect();
    const foreign = host.querySelectorAll(paneSelector)[1]?.getBoundingClientRect();
    const axis = host.querySelector(axisSelector)?.getBoundingClientRect();
    const fullyVisible = (rect: DOMRect | undefined) => !!rect && rect.height > 0 &&
      rect.top >= Math.max(0, clip.top) - 1 && rect.bottom <= Math.min(clip.bottom, dock.top, window.innerHeight) + 1;
    return { foreign: fullyVisible(foreign), axis: fullyVisible(axis) };
  }, { paneSelector, axisSelector })).toEqual({ foreign: true, axis: true });
}

/** The page scrolls inside #main, so the window is made as tall as the page to picture all of it. */
export async function picturePage(page: Page, path: string): Promise<void> {
  const { width, height } = page.viewportSize()!;
  const content = await page.locator('#main').evaluate(main => main.scrollHeight - main.clientHeight);
  await page.setViewportSize({ width, height: height + content });
  await settleLayout(page);
  await page.screenshot({ path, scale: 'css' });
}

export async function expectNoSideScroll(page: Page): Promise<void> {
  await settleLayout(page);
  expect(await page.locator('#main').evaluate(main => main.scrollWidth - main.clientWidth)).toBeLessThanOrEqual(0);
}
