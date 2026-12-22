import { expect, type Page } from '@playwright/test';

/** Inspect the native canvas with a real pointer, including narrow fixtures
 * where only one or two candles exist and most of the plot is future space. */
export async function inspectCandle(page: Page, match?: string | RegExp, latest = false) {
  const host = page.locator('.chart-host'), readout = page.locator('.chart-overlay .ohlc-header');
  await expect(readout).toContainText('O ');
  const pane = host.locator('tr').first().locator('td').nth(1);
  await pane.scrollIntoViewIfNeeded();
  const b = (await pane.boundingBox())!;
  const offsets = [0.60, .965, .96, .97, .19, .23, .17, .1, .9, .5, .3].map(f => f * b.width);
  // A compressed candle can be narrower than 3 CSS px (e.g. 375 -> 600
  // resize with the same history). Probe every pixel from the right rather
  // than jumping from the previous candle straight into future whitespace.
  for (let i = 1; i < b.width; i++) offsets.push(b.width - i);
  for (const x of offsets) {
    await page.mouse.move(b.x + x, b.y + b.height * .56);
    // The chart coalesces pointer-driven readouts into an animation frame.
    // Read the selected candle, not the text left over from the prior probe.
    await page.evaluate(() => new Promise<void>(resolve =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    // Batch 23: the legend is always visible; require the chart's own cursor.
    if (!await readout.isVisible() || await host.first().getAttribute('data-inspecting') === null) continue;
    if (latest && !await page.locator('.chart-overlay .indicator-chips:not([data-historical-candle])').count()) continue;
    if (!match) return;
    const text = await readout.textContent() || '';
    if (typeof match === 'string' ? text.includes(match) : match.test(text)) return;
  }
  throw new Error('No matching visible candle on the interactive price canvas: ' + String(match ?? 'any'));
}
