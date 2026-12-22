import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { touchSequence } from '../e2e-support/candle-touch';
import { indexCharts } from '../e2e-support/index-chart-fixture';
import { settleLayout } from './layout';

async function hold(page: Page, host: string) {
  const canvas = page.locator(host + ' tr:first-child td:nth-child(2) canvas').last();
  const plot = (await canvas.boundingBox())!;
  const gesture = await touchSequence(page, false, canvas);
  const at = gesture.point({ x: Math.round(plot.x + plot.width * .6), y: Math.round(plot.y + plot.height * .55) }, 1);
  await gesture.send('touchStart', [at]);
  await page.waitForTimeout(700);
  await gesture.send('touchEnd', [], [at]);
  await page.waitForTimeout(400);
}
for (const [name, symbol] of [['twii', '^TWII'], ['twoii', '^TWOII'], ['gspc', '^GSPC']] as const) test('pictures ' + name, async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await indexCharts(page);
  await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await settleLayout(page); await page.waitForTimeout(1000);
  await page.screenshot({ path: info.outputPath(`r3-${name}-idle.png`) });
  console.log(name, 'legend', JSON.stringify(await page.locator('.chart-plot-frame > .chart-overlay').boundingBox()),
    'axis', JSON.stringify(await page.locator('.chart-host tr').first().locator('td').last().boundingBox()));
  await hold(page, '.chart-host');
  await page.screenshot({ path: info.outputPath(`r3-${name}-held.png`) });
});
test('pictures small chart', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await indexCharts(page);
  await page.goto('./?page=markets&market=tw');
  const chart = page.getByRole('article', { name: '台灣加權指數', exact: true }).locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await chart.scrollIntoViewIfNeeded(); await settleLayout(page); await page.waitForTimeout(800);
  await hold(page, 'article[aria-label="台灣加權指數"] .mini-chart-canvas');
  await page.screenshot({ path: info.outputPath('r3-small-held.png') });
});
