import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { indexCharts } from '../e2e-support/index-chart-fixture';
import { mockMarketLogin } from './account-fixture';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const steps = [['1-landscape', 1180, 820], ['2-portrait', 820, 1180], ['3-narrow', 500, 900]] as const;
async function take(page: Page, path: (name: string) => string, name: string, host: string) {
  for (const [step, width, height] of steps) {
    await page.setViewportSize({ width, height });
    await page.waitForTimeout(600);
    await page.locator(host).first().evaluate(node => node.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await settleLayout(page); await page.waitForTimeout(600);
    await page.locator(host).first().screenshot({ path: path(`r4-${name}-${step}.png`) });
  }
}
test('pictures world', async ({ page }, info) => {
  await mockSite(page); await mockMarketLogin(page);
  await page.setViewportSize({ width: 1180, height: 820 });
  await page.goto('./?page=world&view=indices');
  await expect(page.locator('.overlay-chart canvas').first()).toBeVisible();
  await expect(page.locator('.overlay-loading')).toHaveCount(0);
  await take(page, name => info.outputPath(name), 'world', '.world-chart-card');
});
test('pictures small chart', async ({ page }, info) => {
  await indexCharts(page);
  await page.setViewportSize({ width: 1180, height: 820 });
  await page.goto('./?page=markets&market=tw');
  await expect(page.locator('article[aria-label="台灣加權指數"] .mini-chart')).toHaveAttribute('data-status', 'ready');
  await take(page, name => info.outputPath(name), 'small', 'article[aria-label="台灣加權指數"]');
});
