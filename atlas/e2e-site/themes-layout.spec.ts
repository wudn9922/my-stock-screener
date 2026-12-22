import { readFileSync } from 'node:fs';
import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { expectNoSideScroll, picturePage } from './layout';
import { mockSite } from './mocks';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;
const sample = (name: string) => readFileSync(new URL(`../src/report/fixtures/${name}`, import.meta.url), 'utf8');
const middle = async (target: Locator) => { const box = (await target.boundingBox())!; return box.y + box.height / 2; };

for (const market of ['us', 'tw'] as const) for (const [device, width, height] of sizes)
  test(`${market} themes page on ${device}`, async ({ page }, info) => {
    await page.setViewportSize({ width, height });
    await mockSite(page);
    await page.route('**/my-stock-screener/report/themes.json', route => route.fulfill({ contentType: 'application/json', body: sample('themes.sample.json') }));
    await page.route('**/my-stock-screener/report/themes-tw.json', route => route.fulfill({ contentType: 'application/json', body: sample('themes-tw.sample.json') }));
    await page.goto(market === 'us' ? './?page=themes' : './?page=themes&market=tw');
    await expect(page.locator('.theme-tile').first()).toBeVisible();
    // The detail table is the widest part: it must fit a portrait tablet too.
    await expectNoSideScroll(page);
    const view = page.getByRole('group', { name: '檢視' }), period = page.getByRole('group', { name: '期間' });
    const measure = page.getByRole('group', { name: '指標' }), help = page.locator('.themes-help'), summary = help.locator('summary');
    const top = await page.locator('#main').evaluate(main => main.getBoundingClientRect().top);
    if (width >= 768) {
      // One row of buttons with the help at its end, and the first tiles high on the first screen.
      const row = await middle(view);
      for (const item of [period, measure, summary]) expect(Math.abs(await middle(item) - row)).toBeLessThanOrEqual(6);
      expect((await page.locator('.theme-tile').first().boundingBox())!.y - top).toBeLessThanOrEqual(340);
      expect(Math.abs(await middle(page.getByRole('tablist', { name: '市場' })) - await middle(page.locator('.themes-page > .page-head')))).toBeLessThanOrEqual(12);
    } else expect(await middle(measure)).toBeGreaterThan(await middle(period) + 20);
    await picturePage(page, info.outputPath(`themes-layout-${market}-${device}.png`));
    await page.setViewportSize({ width, height });

    // Opening the help pushes the buttons down; it never covers them.
    await summary.click();
    await expect(help).toHaveAttribute('open', '');
    await expectNoSideScroll(page);
    const [text, buttons] = [(await help.boundingBox())!, (await view.boundingBox())!];
    expect(buttons.y).toBeGreaterThanOrEqual(text.y + text.height);
  });
