import { expect, type Page } from '@playwright/test';

/** Inspect the native canvas with a real pointer, including narrow fixtures
 * where only one or two candles exist and most of the plot is future space. */
export async function inspectCandle(page: Page, match?: string | RegExp, latest = false) {
  const host = page.locator('.chart-host'), readout = page.locator('.chart-overlay .ohlc-header');
  await expect(readout).toContainText('O ');
  const pane = host.locator('tr').first().locator('td').nth(1);
  await pane.scrollIntoViewIfNeeded();
  const b = (await pane.boundingBox())!;
  const fractions = [0.60, .965, .96, .97, .19, .23, .17, .1, .9, .5, .3];
  for (let i = 2; i < b.width; i += Math.max(3, b.width / 220)) fractions.push(1 - i / b.width);
  for (const f of fractions) {
    await page.mouse.move(b.x + f * b.width, b.y + b.height * .56);
    if (!await readout.isVisible()) continue;
    if (latest && !await page.locator('.chart-overlay .indicator-chips:not([data-historical-candle])').count()) continue;
    if (!match) return;
    const text = await readout.textContent() || '';
    if (typeof match === 'string' ? text.includes(match) : match.test(text)) return;
  }
  throw new Error('No matching visible candle on the interactive price canvas: ' + String(match ?? 'any'));
}
