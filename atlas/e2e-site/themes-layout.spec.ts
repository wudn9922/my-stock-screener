import { batch44G3Picture } from './batch44-g3-picture';
import { readFileSync } from 'node:fs';
import { expect, type Locator, type Page } from '@playwright/test';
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

const batch44Names = ['機器人與自動化', '散熱與機殼', '記憶體與儲存', '電商與平台經濟', '半導體設備與廠務', '汽車與電動車零組件'];
async function batch44TaiwanThemes(page: Page) {
  const fixture = JSON.parse(sample('themes-tw.sample.json'));
  const days = Date.parse('2026-12-29') - Date.parse(fixture.asOf);
  fixture.dates = fixture.dates.map((day: string) => new Date(Date.parse(day) + days).toISOString().slice(0, 10));
  fixture.asOf = '2026-12-29';
  fixture.generatedAt = '2026-12-29T09:30:00Z';
  for (const [i, name] of batch44Names.entries()) fixture.themes[i].name = name;
  await page.clock.setFixedTime(new Date('2026-12-30T09:00:00Z'));
  await mockSite(page);
  await page.route('**/report/themes-tw.json', route => route.fulfill({ json: fixture }));
  await page.goto('./?page=themes&market=tw');
}

for (const width of [390, 1440]) test(`batch 44 TW theme names and date at ${width}px`, async ({ page }, info) => {
  await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
  await batch44TaiwanThemes(page);
  const grid = page.getByRole('list', { name: '題材熱力圖' });
  await expect(grid.locator('.theme-tile')).toHaveCount(8);
  const date = page.getByTestId('tw-theme-data-date');
  await expect(date).toHaveText('台股題材資料日 2026/12/29 · 基準 加權指數');
  await expect(date.locator('time')).toHaveAttribute('datetime', '2026-12-29');
  await expect(page.getByTestId('us-theme-data-date')).toHaveCount(0);
  await expectNoSideScroll(page);
  for (const name of batch44Names) {
    const title = grid.getByRole('button', { name: new RegExp(`^${name}，`) }).locator('.tile-name');
    await expect(title).toHaveText(name);
    const contentLines = await title.evaluate(el => {
      const range = document.createRange();
      range.selectNodeContents(el);
      return new Set(Array.from(range.getClientRects(), rect => Math.round(rect.top))).size;
    });
    expect(contentLines, name).toBe(1);
    const titleBox = (await title.boundingBox())!;
    const rankBox = (await title.locator('xpath=../..').locator('.tile-rank').boundingBox())!;
    expect(rankBox.y).toBeGreaterThanOrEqual(titleBox.y + titleBox.height);
  }
  await batch44G3Picture(page, info, `g3-themes-after-${width}`);
  await page.clock.setFixedTime(new Date('2027-01-06T09:00:00Z'));
  await page.reload();
  await expect(date).toHaveText('台股題材資料日 2026/12/29（已 8 天未更新） · 基準 加權指數');
});
