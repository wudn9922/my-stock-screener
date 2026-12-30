import { createHash } from 'node:crypto';
import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { mockMarketLogin } from './account-fixture';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';

const themesBody = readFileSync(resolve(import.meta.dirname, '../src/report/fixtures/themes.sample.json'), 'utf8');
const themesTwBody = readFileSync(resolve(import.meta.dirname, '../src/report/fixtures/themes-tw.sample.json'), 'utf8');

async function mockThemes(page: Page, status: 'ok' | 'missing' = 'ok', tw: 'ok' | 'missing' = 'ok') {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/themes.json', (route) =>
    status === 'ok'
      ? route.fulfill({ status: 200, contentType: 'application/json', body: themesBody })
      : route.fulfill({ status: 404, body: 'not found' }),
  );
  await page.route('**/my-stock-screener/report/themes-tw.json', (route) =>
    tw === 'ok'
      ? route.fulfill({ status: 200, contentType: 'application/json', body: themesTwBody })
      : route.fulfill({ status: 404, body: 'not found' }),
  );
}

test('tiles view: periods, relative mode and parent filter', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockThemes(page);
  await page.goto('./?page=themes');
  await expect(page.locator('.theme-tile')).toHaveCount(30);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await settleLayout(page);
  const offsets = await page.locator('.theme-tile').evaluateAll(tiles => tiles.map(tile =>
    tile.querySelector('.tile-value')!.getBoundingClientRect().top - tile.getBoundingClientRect().top));
  expect(Math.max(...offsets) - Math.min(...offsets)).toBeLessThanOrEqual(1);
  const first = await page.locator('.theme-tile .tile-value').first().textContent();
  await page.getByRole('group', { name: '期間' }).getByRole('button', { name: '63日' }).click();
  await expect(page.locator('.theme-tile .tile-value').first()).not.toHaveText(first ?? '');
  // AI applications are fifth by 3-month return; both views share that ordering, separately from momentum.
  await expect(page.locator('.theme-tile').nth(4)).toContainText('AI應用軟體');
  const rank = page.locator('.theme-tile').nth(4).locator('.tile-rank');
  await expect(rank).toHaveText('#5');
  await expect(page.locator('.theme-tile').nth(4)).toHaveAccessibleName(/63日相對SPY.*所選指標第 5 名/);
  await expect(rank).toHaveAttribute('title', '排序：63日相對報酬');
  await page.getByRole('group', { name: '指標' }).getByRole('button', { name: '絕對報酬' }).click();
  await expect(rank).toHaveText('#5');
  await expect(page.locator('.theme-tile').nth(4)).toHaveAccessibleName(/63日報酬.*所選指標第 5 名/);
  await expect(rank).toHaveAttribute('title', '排序：63日報酬');
  const tileName = await page.locator('.theme-tile .tile-name').first().innerText();
  await expect(page.locator('.themes-cards .card-title b').first()).toContainText(tileName);
  await page.getByRole('group', { name: '指標' }).getByRole('button', { name: '相對SPY' }).click();
  await expect(page.locator('.theme-tile').first()).toContainText('報酬');
  await page.getByRole('group', { name: '產業大類' }).getByRole('button', { name: /半導體/ }).click();
  await expect(page.locator('.theme-tile')).toHaveCount(5);
  expect(errors).toEqual([]);
});

test('a tile opens the detail sheet with description, constituents and an expandable chart', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockThemes(page);
  await page.goto('./?page=themes');
  await page.locator('.theme-tile', { hasText: '光通訊' }).click();
  await expect(page).toHaveURL(/page=themes&theme=optical/);
  const sheet = page.getByRole('dialog', { name: /光通訊/ });
  await expect(sheet).toBeVisible();
  await expect(sheet).toContainText('動能排名 #3');
  const introduction = sheet.locator('.detail-about .help-disclosure');
  await expect(introduction.locator('.help-disclosure-body')).toBeHidden();
  await introduction.locator('summary').click();
  await expect(introduction.locator('.help-disclosure-body')).toBeVisible();
  await expect(introduction.locator('.help-disclosure-body')).toContainText('光纖');
  await expect(sheet.getByTestId('research-candle-host').locator('canvas').first()).toBeVisible();
  await expect(sheet.locator('.constituent')).toHaveCount(6);
  await sheet.locator('.constituent-head').first().click();
  await sheet.locator('.mini-chart').scrollIntoViewIfNeeded();
  await expect(sheet.locator('.mini-chart[data-status="ready"]')).toBeVisible();
  await sheet.getByRole('button', { name: '開啟圖表' }).click();
  await expect(page).toHaveURL(/page=chart&symbol=/);
  await page.goBack();
  await expect(page.getByRole('dialog', { name: /光通訊/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page).toHaveURL(/page=themes$/);
});

test('deep link, unknown theme and missing data', async ({ page }) => {
  await mockThemes(page);
  await page.goto('./?page=themes&theme=nuclear');
  await expect(page.getByRole('dialog', { name: /核能/ })).toBeVisible();
  await page.goto('./?page=themes&theme=no-such-theme');
  await expect(page.locator('.theme-tile')).toHaveCount(30);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page).toHaveURL(/page=themes$/);
});

test('missing themes.json shows the not-generated state', async ({ page }) => {
  await mockThemes(page, 'missing');
  await page.goto('./?page=themes');
  await expect(page.getByText('題材資料尚未產生')).toBeVisible();
});

test('phone tab bar keeps five primary destinations on one row', async ({ page }) => {
  await mockThemes(page);
  await page.goto('./?page=themes');
  const bar = page.locator('.site-tabbar');
  if (!(await bar.isVisible())) test.skip(true, 'desktop layout has the side rail instead');
  await settleLayout(page);
  const boxes = await bar.locator('button').evaluateAll((nodes) => nodes.map((n) => n.getBoundingClientRect().toJSON()));
  expect(boxes).toHaveLength(5);
  expect(new Set(boxes.map((b) => Math.round(b.top))).size).toBe(1);
  for (const box of boxes) expect(box.width).toBeGreaterThanOrEqual(44);
});

test('market tabs switch between the US and Taiwan themes and reset the view', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockThemes(page);
  await page.goto('./?page=themes');
  const tabs = page.getByRole('tablist', { name: '市場' });
  await expect(tabs.getByRole('tab', { name: /美股/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.locator('.theme-tile')).toHaveCount(30);
  await page.getByRole('group', { name: '產業大類' }).getByRole('button', { name: /半導體/ }).click();
  await expect(page.locator('.theme-tile')).toHaveCount(5);
  await tabs.getByRole('tab', { name: /台股/ }).click();
  await expect(page).toHaveURL(/page=themes&market=tw$/);
  await expect(page.locator('.theme-tile')).toHaveCount(8);
  await expect(page.getByTestId('tw-theme-data-date')).toContainText('基準 加權指數');
  await expect(page.locator('.site-data-footer .page-sub')).toHaveText('台股 8 個題材');
  await expect(page.locator('.themes-legend')).toContainText('大盤 加權指數');
  await expect(page.getByRole('group', { name: '產業大類' }).getByRole('button', { name: /全部/ })).toHaveAttribute('aria-pressed', 'true');
  await page.getByRole('group', { name: '指標' }).getByRole('button', { name: '相對加權指數' }).click();
  await expect(page.locator('.theme-tile').first()).toContainText('報酬');
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await tabs.getByRole('tab', { name: /美股/ }).click();
  await expect(page).toHaveURL(/page=themes$/);
  await expect(page.locator('.theme-tile')).toHaveCount(30);
  expect(errors).toEqual([]);
});

test('theme market tabs follow arrow, Home and End keys with one tab stop', async ({ page }) => {
  await mockThemes(page);
  await page.goto('./?page=themes');
  const tabs = page.getByRole('tablist', { name: '市場' });
  const us = tabs.getByRole('tab', { name: '美股' });
  const tw = tabs.getByRole('tab', { name: '台股' });

  await expect(us).toHaveAttribute('tabindex', '0');
  await expect(tw).toHaveAttribute('tabindex', '-1');
  await us.focus();

  async function confirmMarket(market: 'us' | 'tw') {
    const [selected, inactive] = market === 'tw' ? [tw, us] : [us, tw];
    await expect(selected).toBeFocused();
    await expect(selected).toHaveAttribute('aria-selected', 'true');
    await expect(selected).toHaveAttribute('tabindex', '0');
    await expect(inactive).toHaveAttribute('aria-selected', 'false');
    await expect(inactive).toHaveAttribute('tabindex', '-1');
    await expect(page).toHaveURL(market === 'tw' ? /page=themes&market=tw$/ : /page=themes$/);
    const panel = page.getByRole('tabpanel', { name: market === 'tw' ? '台股' : '美股' });
    await expect(panel).toHaveAttribute('id', 'themes-market-panel');
    await expect(panel.locator('.theme-tile')).toHaveCount(market === 'tw' ? 8 : 30);
  }

  await page.keyboard.press('ArrowRight');
  await confirmMarket('tw');
  await page.keyboard.press('ArrowRight');
  await confirmMarket('us');
  await page.keyboard.press('End');
  await confirmMarket('tw');
  await page.keyboard.press('Home');
  await confirmMarket('us');
  await page.keyboard.press('ArrowLeft');
  await confirmMarket('tw');
});

test('Taiwan deep link opens a theme sheet whose constituents chart with .TW symbols', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockThemes(page);
  await page.goto('./?page=themes&market=tw&theme=cooling');
  const sheet = page.getByRole('dialog', { name: /散熱/ });
  await expect(sheet).toBeVisible();
  await expect(sheet.locator('.constituent')).toHaveCount(5);
  await expect(sheet.locator('.stat-row.head').locator('..')).toContainText('加權指數');
  await sheet.locator('.constituent-head').first().click();
  await sheet.locator('.mini-chart').scrollIntoViewIfNeeded();
  await expect(sheet.locator('.mini-chart[data-status="ready"]')).toBeVisible();
  await sheet.getByRole('button', { name: '開啟圖表' }).click();
  await expect(page).toHaveURL(/page=chart&symbol=\d{4}\.(TW|TWO)/);
  await page.goBack();
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(/page=themes&market=tw$/);
  await page.goto('./?page=themes&market=tw&theme=ai-chips');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page).toHaveURL(/page=themes&market=tw$/);
});

test('a missing Taiwan file shows the not-generated state while the US tab still works', async ({ page }) => {
  await mockThemes(page, 'ok', 'missing');
  await page.goto('./?page=themes&market=tw');
  await expect(page.getByText('題材資料尚未產生')).toBeVisible();
  await expect(page.locator('.theme-tile')).toHaveCount(0);
  await page.getByRole('tablist', { name: '市場' }).getByRole('tab', { name: /美股/ }).click();
  await expect(page.locator('.theme-tile')).toHaveCount(30);
});

test('the US theme header names its own data date and the SPY return-ratio rule', async ({ page }) => {
  await mockThemes(page);
  const source = JSON.parse(themesBody) as { asOf: string };
  await page.goto('./?page=themes');
  const freshness = page.getByTestId('us-theme-data-date');
  await expect(freshness).toBeVisible();
  await expect(freshness).toContainText('美股題材資料日');
  await expect(freshness.locator('time')).toHaveAttribute('datetime', source.asOf);
  await expect(page.locator('.themes-table button[title*="同期間相對報酬"]')).toHaveAttribute('title', /同期間相對報酬.*÷/);
  await page.getByText('這頁怎麼看？', { exact: true }).click();
  await expect(page.getByText(/63 個交易日相對強弱用同期間資產比值計算/)).toBeVisible();
  const rotation = page.locator('details.theme-rotation');
  await rotation.locator(':scope > summary').click();
  await expect(rotation.locator('th[title*="同期間相對報酬"]')).toHaveAttribute('title', /÷.*21 個交易日/);
});

test('batch 13 themes share the selected metric order, accessible controls and one data date', async ({ page }, info) => {
  await mockThemes(page);
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({ width: 600, height: 958 });
  await page.goto('./?page=themes&market=tw');
  const rankList = page.locator('.themes-grid .tile-name');
  await expect(rankList.first()).toBeVisible();
  const help = page.locator('.themes-help summary');
  expect((await help.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  const parents = page.getByRole('group', { name: '產業大類' });
  expect(await parents.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  await page.getByRole('group', { name: '指標' }).getByRole('button', { name: '相對加權指數' }).click();
  const tile = await rankList.first().innerText();
  await expect(page.locator('.themes-cards .card-title b').first()).toHaveText(tile);
  await expect(page.locator('.themes-table tbody th b').first()).toHaveText(tile);
  await expect(page.locator('.tile-rank').first()).toHaveText('#1');
  await expect(page.locator('.tile-rank').first()).toHaveAttribute('title', '排序：21日相對報酬');
  await expect(page.locator('.theme-tile').first()).toHaveAccessibleName(/21日相對加權指數.*所選指標第 1 名/);
  await expect(page.locator('.themes-page .page-foot')).not.toContainText('資料日');
  await expect(page.locator('.market-head-date, .site-topbar .report-date')).toBeHidden();
  if (info.project.name === 'desktop-chromium') {
    for (const width of [600, 1440]) {
      await page.setViewportSize({ width, height: 958 });
      await page.locator('.themes-bar').scrollIntoViewIfNeeded();
      await settleLayout(page);
      await page.screenshot({ path: info.outputPath(`pwa-atlas-b13-c-073-${width}.png`), scale: 'css' });
    }
  }
  await page.locator('.theme-rotation > summary').click();
  const rotation = page.locator('.theme-rotation');
  await expect(rotation.getByRole('group', { name: '輪動狀態' }).getByRole('button')).toHaveText(['全部', /^領先 /, /^轉強 /, /^轉弱 /, /^落後 /]);
  await expect(rotation.locator('thead th').nth(1)).toHaveText('狀態');
  await expect(rotation.getByRole('columnheader', { name: '近 21 交易日相對報酬' })).toBeVisible();
});

test('batch17 T2 reports relative return and accessible sorting for the selected period', async ({ page }, info) => {
  await mockThemes(page);
  await page.goto('./?page=themes');
  const period = page.getByRole('group', { name: '期間' });
  await period.getByRole('button', { name: '21日', exact: true }).click();
  // Trading-day windows are not the calendar month of the world index page.
  await expect(page.locator('.themes-legend')).toContainText('大盤 SPY 近 21 個交易日');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  const list = page.getByRole('region', { name: '題材明細' });
  const sort = list.getByRole('combobox', { name: '排序' });
  await expect(sort).toHaveValue('current');
  const tile = page.locator('.theme-tile').first();
  const firstName = await tile.locator('.tile-name').innerText();
  const firstValue = await tile.locator('.tile-value').innerText();
  if (info.project.name === 'desktop-chromium') {
    const table = list.getByRole('table');
    const col = table.getByRole('columnheader', { name: '21 個交易日相對SPY' });
    await expect(col).toHaveAttribute('aria-sort', 'descending');
    const first = table.locator('tbody tr').first();
    await expect(first.getByRole('rowheader')).toContainText(firstName);
    await expect(first.locator('.col-rank')).toHaveText('1');
    await expect(first.getByRole('cell').nth(7)).toHaveText(firstValue);
    await col.getByRole('button').click();
    await expect(col).toHaveAttribute('aria-sort', 'ascending');
    await expect(first.getByRole('rowheader')).not.toContainText(firstName);
  } else {
    const cards = list.locator('.themes-cards .theme-card');
    await expect(cards.first().locator('.card-rank')).toHaveText('21日相對 #1');
    await expect(cards.first().locator('.card-foot')).toContainText(`21日相對SPY ${firstValue}`);
    await expect(cards.first().locator('.card-title b')).toHaveText(firstName);
  }
  await period.getByRole('button', { name: '63日', exact: true }).click();
  await expect(sort).toHaveValue('current');
  await expect(sort.locator('option[value=current]')).toHaveText('同磚格：63日相對報酬');
  await expect(sort.locator('option[value=relative]')).toHaveCount(0);
  await expect(list.locator('.themes-table thead th').filter({ hasText: '63 個交易日相對SPY' })).toHaveCount(1);
});

async function captureBatch45(page: Page, tag: string) {
  if (test.info().project.name !== 'mobile-chromium' || page.viewportSize()?.width !== 390) return;
  const png = await page.screenshot({ scale: "css", animations: "disabled" });
  const encoded = png.toString("base64");
  const chunks = encoded.match(/.{1,16000}/g)!;
  for (const [index, chunk] of chunks.entries()) {
    console.log(`B45G3_PNG ${tag} ${index + 1}/${chunks.length} ${chunk}`);
  }
  console.log(`B45G3_SHA256 ${tag} ${createHash("sha256").update(png).digest("hex")}`);
}

test("batch45 theme sort shows each indicator only once", async ({ page }) => {
  await mockThemes(page);
  await page.goto('./?page=themes&market=us');
  const period = page.getByRole('group', { name: '期間' });
  await period.getByRole('button', { name: '21日', exact: true }).click();
  const list = page.getByRole('region', { name: '題材明細' });
  const sort = list.getByRole('combobox', { name: '排序' });
  await expect(sort.locator('option')).toHaveCount(10);
  await expect(sort.locator('option[value=current]')).toHaveText('同磚格：21日相對報酬');
  await expect(sort.locator('option[value=relative], option[value=momentum]')).toHaveCount(0);
  await expect(sort.locator('option[value=m1]')).toHaveText('21 個交易日');
  await sort.selectOption('rank');
  await expect(sort.locator('option:checked')).toHaveText('動能（分數高→低）');
  await expect(list.locator('.theme-card .card-rank').first()).toHaveText('動能 #1');
  await list.locator('.section-bar').scrollIntoViewIfNeeded();
  await settleLayout(page);
  await captureBatch45(page, 'themes-after');

  await page.getByRole('group', { name: '指標' }).getByRole('button', { name: '絕對報酬' }).click();
  await expect(sort.locator('option[value=current]')).toHaveText('同磚格：21日報酬');
  await expect(sort.locator('option[value=m1]')).toHaveCount(0);
  await expect(sort.locator('option[value=relative]')).toHaveText('21 個交易日相對SPY');
  await period.getByRole('button', { name: '63日', exact: true }).click();
  await expect(sort.locator('option[value=current]')).toHaveText('同磚格：63日報酬');
  await expect(sort.locator('option[value=m3]')).toHaveCount(0);
  await expect(sort.locator('option[value=m1]')).toHaveText('21 個交易日');
  await expect(sort.locator('option[value=relative]')).toHaveText('63 個交易日相對SPY');
});
