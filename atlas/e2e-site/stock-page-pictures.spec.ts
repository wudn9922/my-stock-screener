// Temporary, on this branch only and never merged: pictures of the stock page before and after the regrouping (test data).
import { readFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { settleLayout } from './layout';
import { mockSite } from './mocks';
import { researchFixtureBody } from './research-fixtures';
import { mockForecastCalendar, mockTwForecast } from './volume-forecast-fixture';

const before = process.env.PICTURE_VERSION === 'before';
const sizes = [['desktop', 1440, 900], ['ipad', 834, 1194], ['phone', 390, 844]] as const;
const file = (name: string) => readFileSync(new URL(`../tests/fixtures/financials/${name}`, import.meta.url), 'utf8');
const iso = (d: Date) => d.toISOString().slice(0, 10);
function dates(count: number, step: (d: Date) => boolean) {
  const out: string[] = [], d = new Date();
  while (out.length < count) { if (step(d)) out.unshift(iso(d)); d.setUTCDate(d.getUTCDate() - 1); }
  return out;
}
const days = dates(25, d => d.getUTCDay() % 6 !== 0), weeks = dates(10, d => d.getUTCDay() === 5);
const pct = days.map((_, i) => Number((72 + i * 0.05).toFixed(2))), people = weeks.map((_, i) => 1_210_000 - i * 700);
const chips = { version: 1, generatedAt: new Date().toISOString(),
  sources: { twse: { label: '證交所', asOf: days.at(-1), status: 'ok', message: null }, tpex: { label: '櫃買中心', asOf: null, status: 'ok', message: null }, tdcc: { label: '集保結算所', asOf: weeks.at(-1), status: 'ok', message: null } },
  axes: { foreign: { twse: days, tpex: [] }, holders: weeks },
  stocks: { '2330.TW': {
    foreign: { pct: pct.at(-1), asOf: days.at(-1), d1: 0.05, d1Date: days.at(-2), m1: 1.2, m1Date: days[2], series: pct },
    holders: { count: people.at(-1), asOf: weeks.at(-1), wow: -700, wowDate: weeks.at(-2), series: people } } } };
const months = Array.from({ length: 13 }, (_, i) => iso(new Date(Date.UTC(2025, 10 + i, 1))).slice(0, 7));
const revenue = { version: 1, unit: 'TWD', asOf: months.at(-1), generatedAt: '2026-12-10', items: { '2330.TW': { yoy3: 30,
  rows: months.map((month, i) => ({ month, revenue: 260_000_000_000 + i * 5_000_000_000, reported: true, priorMonthRevenue: null, priorYearRevenue: null, mom: 2, yoy: 30 })) } } };
const seen = days.at(-1)!;
const insiders = { version: 1, source: 'SEC Form 4', asOf: seen, stocks: { AAPL: { insiderCount: 3, totalAmount: 1_842_500, lastDate: seen, clusterBuy: true, insiders: [
  { name: 'Alex Example', title: 'CEO', amount: 1_200_000, lastDate: seen }, { name: 'Bailey Example', title: 'CFO', amount: 442_500, lastDate: days.at(-6) }, { name: 'Casey Example', title: 'Director', amount: 200_000, lastDate: days.at(-9) }] } } };

async function site(page: Page) {
  await mockMarketLogin(page);
  await mockSite(page, { fundamentals: true });
  await page.route('**/my-stock-screener/report/research/**', route => {
    try {
      const body = researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!);
      const range = /^bytes=(\d+)-(\d+)$/.exec(route.request().headers().range ?? '');
      return route.fulfill({ status: range ? 206 : 200, contentType: 'application/json', body: range ? body.subarray(Number(range[1]), Number(range[2]) + 1) : body });
    } catch { return route.fulfill({ status: 404 }); }
  });
  await page.route('**/my-stock-screener/report/financials/*.json', route => {
    const url = route.request().url();
    const name = url.endsWith('/AAPL.json') ? 'us-full.json' : url.endsWith('/2330.TW.json') ? 'tsmc-twd.json' : null;
    return name ? route.fulfill({ contentType: 'application/json', body: file(name) }) : route.fulfill({ status: 404, body: 'not found' });
  });
  await page.route('**/my-stock-screener/report/tw-chips.json', route => route.fulfill({ json: chips }));
  await page.route('**/my-stock-screener/report/tw-monthly-revenue.json', route => route.fulfill({ json: revenue }));
  await page.route('**/report/insider-buys-us.json', route => route.fulfill({ json: insiders }));
}

for (const [device, width, height] of sizes) {
  const open = async (page: Page, url: string) => {
    await page.setViewportSize({ width, height });
    await page.goto('./?' + url);
    await page.waitForTimeout(3500);
  };
  const shot = async (page: Page, name: string) => {
    const tall = await page.locator('#main').evaluate(main => main.scrollHeight - main.clientHeight);
    await page.setViewportSize({ width, height: Math.min(height + tall, 7000) });
    await settleLayout(page);
    await page.waitForTimeout(900);
    await page.screenshot({ path: test.info().outputPath(`${name}-${device}-${before ? 'before' : 'after'}.png`), scale: 'css', animations: 'disabled' });
    await page.setViewportSize({ width, height });
  };

  test(`Taiwan ${device}`, async ({ page }) => {
    test.setTimeout(150_000);
    await site(page);
    if (before) {
      await open(page, 'page=financials&symbol=2330.TW'); await shot(page, 'tw-financials');
      await open(page, 'page=chart&symbol=2330.TW&tf=1D&view=research'); await shot(page, 'tw-research');
      return;
    }
    for (const part of ['overview', 'reports', 'valuation']) { await open(page, `page=financials&symbol=2330.TW&part=${part}`); await shot(page, `tw-financials-${part}`); }
    await open(page, 'page=chart&symbol=2330.TW&tf=1D&view=chips'); await shot(page, 'tw-chips-institutions');
    await page.getByTestId('chips-part-holders').click(); await shot(page, 'tw-chips-holders');
    await open(page, 'page=chart&symbol=2330.TW&tf=1D&view=research'); await shot(page, 'tw-research');
    await open(page, 'page=chart&symbol=2330.TW&tf=1D&view=notices'); await shot(page, 'tw-notices');
  });

  test(`US ${device}`, async ({ page }) => {
    test.setTimeout(90_000);
    await site(page);
    if (before) { await open(page, 'page=financials&symbol=AAPL'); await shot(page, 'us-financials'); return; }
    await open(page, 'page=financials&symbol=AAPL'); await shot(page, 'us-financials-overview');
    await open(page, 'page=chart&symbol=AAPL&tf=1D&view=chips'); await shot(page, 'us-chips');
    await open(page, 'page=chart&symbol=NVDA&tf=1D&view=chips'); await shot(page, 'us-chips-none');
  });

  test(`Volume ${device}`, async ({ page }) => {
    const now = new Date('2026-10-08T02:32:00Z');
    await page.clock.install({ time: now });
    await site(page);
    await mockForecastCalendar(page);
    await mockTwForecast(page, '2330.TW', '2026-10-08', now.getTime() / 1000, 18, 27_000);
    await open(page, 'page=chart&symbol=2330.TW&tf=1D&view=volume'); await shot(page, 'tw-volume');
  });
}
