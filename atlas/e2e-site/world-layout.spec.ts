import { readFileSync } from 'node:fs';
import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { expectNoSideScroll, picturePage } from './layout';
import { mockSite } from './mocks';
import { researchFixtureBody } from './research-fixtures';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;
const rates = (name: string) => readFileSync(new URL(`../tests/fixtures/rates/${name}`, import.meta.url), 'utf8');
const boxes = (target: Locator) => target.evaluateAll(nodes => nodes.map(node => {
  const { x, y, width, height } = node.getBoundingClientRect();
  return { x, y, width, height };
}));

for (const [device, width, height] of sizes) test(`world bonds and commodities on ${device}`, async ({ page }, info) => {
  await page.setViewportSize({ width, height });
  await mockSite(page, { report: 'missing' });
  await page.route('**/my-stock-screener/report/rates.json', route => route.fulfill({ contentType: 'application/json', body: rates('rates.sample.json') }));
  await page.route('**/my-stock-screener/report/rates-history.json', route => route.fulfill({ contentType: 'application/json', body: rates('rates-history.sample.json') }));
  await page.route('**/my-stock-screener/report/research/**', route => route.fulfill({ contentType: 'application/json',
    body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!).toString() }));
  const picture = async (name: string) => {
    await expectNoSideScroll(page);
    const path = info.outputPath(`world-layout-${name}-${device}.png`);
    if (width >= 768) await picturePage(page, path); else await page.screenshot({ path, scale: 'css' });
    await page.setViewportSize({ width, height });
  };

  await page.goto('./?page=world');
  await expect(page.locator('.rates-key')).toHaveCount(3);
  await expect(page.locator('.rates-grid canvas').first()).toBeVisible();
  const [band, spread] = await boxes(page.locator('.rates-grid > .rates-card'));
  if (width >= 1100) {
    expect(spread!.x).toBeGreaterThanOrEqual(band!.x + band!.width);
    expect([spread!.y, spread!.height]).toEqual([band!.y, band!.height]);
  } else expect(spread!.y).toBeGreaterThanOrEqual(band!.y + band!.height);
  if (width >= 768) {
    const widths = (await boxes(page.locator('.rates-key'))).map(key => key.width);
    expect(Math.max(...widths) - Math.min(...widths)).toBeLessThan(1);
  }
  await picture('bonds');

  await page.getByRole('button', { name: '原物料', exact: true }).click();
  const list = page.getByRole('region', { name: '原物料清單' });
  await expect(list.locator('.asset-list-row')).toHaveCount(6);
  const rows = await boxes(list.locator('.asset-list-row'));
  expect(rows.filter(row => Math.abs(row.y - rows[0]!.y) < 1)).toHaveLength(width >= 1100 ? 3 : width >= 768 ? 2 : 1);
  await picture('commodities');
});
