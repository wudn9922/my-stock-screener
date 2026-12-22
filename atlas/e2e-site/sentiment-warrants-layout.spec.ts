import { readFileSync } from 'node:fs';
import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const sizes = [['desktop', 1440, 900], ['ipad-landscape', 1194, 834], ['ipad-portrait', 834, 1194], ['phone', 390, 844]] as const;
const text = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8');
const boxes = (page: Page, selector: string) => page.locator(selector).evaluateAll(nodes => nodes.map(node => {
  const { left, right, top, bottom, width, height } = node.getBoundingClientRect(); return { left, right, top, bottom, width, height }; }));

/** The page scrolls inside #main, so the window is made as tall as the page to picture all of it. */
async function picture(page: Page, path: string) {
  const { width, height } = page.viewportSize()!;
  const content = await page.locator('#main').evaluate(main => main.scrollHeight - main.clientHeight);
  await page.setViewportSize({ width, height: height + content });
  await settleLayout(page);
  await page.screenshot({ path, scale: 'css' });
}
async function expectNoSideScroll(page: Page) {
  await settleLayout(page);
  expect(await page.locator('#main').evaluate(main => main.scrollWidth - main.clientWidth)).toBeLessThanOrEqual(0);
}
/** On desktop the strip behind the section tabs is as wide as the page and stays on top while it scrolls. */
async function expectTabStrip(page: Page) {
  const strip = await page.locator('#main').evaluate(main => {
    main.scrollTop = 200;
    const head = main.querySelector(':scope > .market-head')!.getBoundingClientRect(), box = main.getBoundingClientRect();
    const result = { width: head.width - main.clientWidth, top: head.top - box.top, scrolled: main.scrollTop > 0 };
    main.scrollTop = 0;
    return result;
  });
  expect(strip.scrolled).toBe(true);
  expect(Math.abs(strip.width)).toBeLessThanOrEqual(1);
  expect(Math.abs(strip.top)).toBeLessThanOrEqual(1);
}

for (const [device, width, height] of sizes) test(`sentiment page on ${device}`, async ({ page }, info) => {
  await page.setViewportSize({ width, height });
  await mockSite(page);
  const report = JSON.parse(text('../../docs/sentiment/sentiment-latest.json'));
  report.markets.tw.retail.basis_note = '含離題與重複留言，'.repeat(12);
  await page.route('**/my-stock-screener/sentiment/sentiment-latest.json', route => route.fulfill({ json: report }));
  await page.goto('./?page=sentiment');
  const row = page.getByRole('table', { name: '台股看多看空比例' }).getByRole('row', { name: /散戶網路評論/ });
  await expect(row).toBeVisible();
  await expectNoSideScroll(page);
  const note = row.locator('.sentiment-basis');
  if (width > 500) {
    const [line, noteBox, bar] = await Promise.all([row.boundingBox(), note.boundingBox(), row.locator('.sentiment-bar').boundingBox()]);
    expect(noteBox!.width).toBeGreaterThanOrEqual(line!.width - 1);
    expect(bar!.width).toBeGreaterThanOrEqual(line!.width - 1);
    for (const name of await boxes(page, '.sentiment-table tbody th')) expect(name.height).toBeLessThanOrEqual(30);
  } else await expect(note).toBeHidden();
  if (width >= 1100) await expectTabStrip(page);
  await picture(page, info.outputPath(`sentiment-layout-${device}.png`));
});

for (const access of ['guest', 'signed-in'] as const) for (const [device, width, height] of sizes)
  test(`warrants page for ${access} on ${device}`, async ({ page }, info) => {
    const now = Date.parse('2026-11-27T14:00:00+08:00'), close = Date.parse('2026-11-27T13:30:00+08:00') / 1000;
    await page.setViewportSize({ width, height });
    await page.clock.install({ time: now });
    if (access === 'signed-in') await mockMarketLogin(page);
    await mockSite(page, { failingSymbols: ['2330.TW'], report: { generatedAt: '2026-11-27T05:50:00Z', reportDate: '2026-11-27',
      groups: [{ key: 'tw_demo', market: 'TW', items: [{ symbol: '2330.TW', asOf: '2026-11-27', close: 1285 }] }] } });
    await page.route('**/report/market-calendar.json', route => route.fulfill({
      contentType: 'application/json', body: text('../tests/fixtures/market-calendar.json') }));
    const warrants = Array.from({ length: 24 }, (_, i) => {
      const code = String(66186 + i).padStart(6, '0');
      return { code, symbol: `${code}.TW`, name: `台積電元大${code.slice(-2)}購01`, type: i % 4 ? 'call' : 'put', strikePrice: 1110 + i * 15.5,
        exerciseRatio: .01, expiryDate: '2027-01-22', lastTradingDate: '2027-01-20', issuer: '元大證券股份有限公司', market: 'TWSE' };
    });
    await page.route('**/report/warrants/2330.TW.json', route => route.fulfill({ json: {
      version: 1, underlying: '2330.TW', asOf: { TWSE: '2026-11-26', TPEx: '2026-11-26' }, warrants } }));
    await page.route('**/functions/v1/market-chart**', route => {
      const query = new URL(route.request().url()).searchParams.get('warrantQuotes');
      if (query === null) return route.fallback();
      return route.fulfill({ json: { asOf: now / 1000, source: 'twse-mis', session: 'closed', results: Object.fromEntries(query.split(',').map((symbol, i) => [
        symbol, i % 7 === 6 ? { status: 'source_unavailable', bid: null, ask: null, bidSize: null, askSize: null, quoteTime: null, reason: 'timeout' }
          : { status: 'available', bid: .6 + i / 100, ask: .62 + i / 50, bidSize: 1200, askSize: 35, quoteTime: close }])) } });
    });
    await page.goto('./?page=warrants&symbol=2330.TW');
    const rows = page.getByLabel('權證清單').getByRole('article');
    await expect(rows).toHaveCount(20);
    if (access === 'signed-in') await expect(page.getByText(/已查 24／24/)).toBeVisible();
    await expectNoSideScroll(page);

    const names = page.locator('.warrant-columns > span');
    if (width >= 1280) {
      // One table: every figure sits right under its column name, in every row.
      await expect(names).toHaveCount(access === 'guest' ? 7 : 12);
      const columns = await boxes(page, '.warrant-columns > span');
      const labels = await names.allTextContents();
      for (const index of [0, 6, 19]) {
        const cells = await rows.nth(index).locator('dl > div').evaluateAll(nodes => nodes.map(node => ({
          name: node.querySelector('dt')!.textContent!.trim(), right: node.getBoundingClientRect().right,
          overflow: node.scrollWidth - node.clientWidth })));
        expect(cells.map(cell => cell.name)).toEqual(labels.slice(1));
        cells.forEach((cell, i) => {
          expect(Math.abs(cell.right - columns[i + 1]!.right)).toBeLessThanOrEqual(1);
          expect(cell.overflow).toBeLessThanOrEqual(0);
        });
      }
      expect(Math.max(...(await boxes(page, '.warrant-row')).map(box => box.height))).toBeLessThanOrEqual(80);
    } else await expect(names.first()).toBeHidden();
    if (width >= 1100) {
      const [target] = await boxes(page, '.warrants-controls > p:first-child'), [search] = await boxes(page, '.warrants-controls > .symbol-search-box');
      expect(search!.left).toBeGreaterThanOrEqual(target!.right);
      expect(search!.width).toBeLessThanOrEqual(420);
      const [counts] = await boxes(page, '.warrant-result'), [source] = await boxes(page, '.warrant-source');
      expect(source!.left).toBeGreaterThanOrEqual(counts!.right);
      await expectTabStrip(page);
    }
    const guestNote = rows.first().getByText('買賣報價需登入');
    if (access === 'signed-in') await expect(guestNote).toHaveCount(0);
    else if (width >= 768) await expect(guestNote).toBeHidden();
    else await expect(guestNote).toBeVisible();
    await picture(page, info.outputPath(`warrants-layout-${access}-${device}.png`));
  });
