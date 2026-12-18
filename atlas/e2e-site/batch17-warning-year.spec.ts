import { readFileSync } from 'node:fs';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockSite } from './mocks';

test('Atlas XVII: warning charts fit full year ticks at audited widths', async ({ page }, info) => {
  await mockSite(page);
  const fixture = JSON.parse(readFileSync(new URL('../tests/fixtures/market-warnings.sample.json', import.meta.url), 'utf8'));
  await page.route('**/report/market-warnings.json', route => route.fulfill({ json: fixture }));
  await page.addInitScript(() => {
    const overwrite = CanvasRenderingContext2D.prototype.fillRect;
    CanvasRenderingContext2D.prototype.fillRect = function (x, y, width, height) {
      // The base time axis is repainted with a full bitmap overwrite. Discard
      // the prior frame's ink before measuring the labels now on screen.
      if (this.globalCompositeOperation === 'copy' && x === 0 && y === 0 &&
          width === this.canvas.width && height === this.canvas.height)
        delete this.canvas.dataset.yearBounds;
      overwrite.call(this, x, y, width, height);
    };
    const original = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, x, y, width) {
      if (/^20\d{2}$/.test(text.trim()) && this.canvas.closest('.mw-plot')) {
        // Canvas metrics already account for textAlign; map actual ink to bitmap pixels
        // (the chart draws axis text in media coordinates even at mobile device scale).
        const ink = this.measureText(text);
        const transform = this.getTransform();
        const left = (x - ink.actualBoundingBoxLeft) * transform.a + transform.e;
        const right = (x + ink.actualBoundingBoxRight) * transform.a + transform.e;
        const match = this.canvas.dataset.yearBounds?.split(':').map(Number);
        if (!match || match[2] !== this.canvas.width || match[3] !== this.canvas.height || left < match[0]!)
          this.canvas.dataset.yearBounds = `${left}:${right}:${this.canvas.width}:${this.canvas.height}`;
      }
      original.call(this, text, x, y, width);
    };
  });
  const layouts = info.project.name.startsWith('desktop')
    ? [[1440, 900], [1194, 834]] : info.project.name.startsWith('ipad')
      ? [[834, 1194], [820, 1180], [1194, 834]] : [[390, 844]];
  for (const [width, height] of layouts) {
    await page.setViewportSize({ width: width!, height: height! });
    await page.goto('./?page=markets&market=tw');
    const card = page.getByRole('region', { name: '多頭末期警示', exact: true });
    await expect(card.locator('.mw-score, .mw-summary')).not.toHaveCount(0);
    const expand = card.locator('.mw-summary[aria-expanded=false]');
    if (await expand.isVisible()) await expand.click();
    await expect(card.locator('.mw-plot')).toHaveCount(3);
    for (const plot of await card.locator('.mw-plot').all()) {
      await plot.scrollIntoViewIfNeeded();
      await expect.poll(() => plot.locator('canvas[data-year-bounds]').evaluateAll(canvases => canvases.some(canvas => {
        const bitmap = canvas as HTMLCanvasElement;
        const [left, right, paintedWidth, paintedHeight] = bitmap.dataset.yearBounds?.split(':').map(Number) ?? [];
        return left !== undefined && right !== undefined && paintedWidth === bitmap.width && paintedHeight === bitmap.height &&
          left >= 0 && right > left && right <= bitmap.width;
      }))).toBe(true);
    }
    if (info.project.name === 'iphone-webkit' && width === 390)
      await page.screenshot({ path: info.outputPath('pwa-b17-warning-year-390.png'), scale: 'css' });
  }
});
