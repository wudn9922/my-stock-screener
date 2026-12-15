import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { buildReport, mockSite } from './mocks';
import { DEVICE_USER_ID, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { misOnlyChart, overlayMis, parseMisRow } from '../../supabase/functions/market-chart/twse-mis';
import { misRows, misYahoo } from '../tests/fixtures/twse-mis';
import { researchFixtureBody } from './research-fixtures';
import { isCompactConsole } from './console-nav';

test('Atlas 13 A: after-close Taiwan and OTC quotes and date-stamped report indicators coexist', async ({ page }, info) => {
  const now = Date.parse('2026-11-05T06:00:00Z');
  await page.clock.install({ time: new Date(now) });
  await mockMarketLogin(page);
  const report = buildReport(3);
  type Index = { symbol: string; asOf: string; maList: number[]; maValues: Record<string, number>; close: number };
  const tw = (report.markets as { key: string; indices: Index[] }[]).find(row => row.key === 'tw')!;
  for (const index of tw.indices) {
    index.asOf = '2026-11-04'; index.maList = [23, 29, 62]; index.maValues = { 23: 1000, 29: 1020, 62: 1040 }; index.close = 990;
  }
  report.worldIndices = (report.worldIndices as Index[]).filter(index => index.symbol === '^TWII').map(index => ({ ...index, asOf: '2026-11-04' }));
  await mockSite(page, { report });
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes');
    if (!symbols) return route.fallback();
    const results = Object.fromEntries(misRows().filter(s => s.c === 't00' || s.c === 'o00').map(raw => {
      const symbol = raw.c === 't00' ? '^TWII' : '^TWOII';
      const close = parseMisRow({ ...raw, t: '13:30:00' }, symbol, now)!;
      return [symbol, symbol === '^TWOII' ? misOnlyChart(close) : overlayMis(misYahoo(symbol, true), close)];
    }));
    return route.fulfill({ json: { asOf: now / 1000, results, errors: {} } });
  });
  await page.goto('./?page=markets&market=tw');
  const twii = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const otc = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true });
  await expect(twii.locator('.index-card-quote b')).toHaveText('42,306.23');
  await expect(otc.locator('.index-card-quote b')).toHaveText('329.65');
  await expect(twii.getByTestId('index-observation')).toHaveText('收盤 11/05（來源：交易所報價 13:30）');
  await expect(otc.getByTestId('index-observation')).toHaveText('收盤 11/05（來源：交易所報價 13:30）');
  await expect(twii.getByText('指標依 11/04 報告')).toBeVisible();
  await expect(otc.getByText('指標依 11/04 報告')).toBeVisible();
  await expect(twii.locator('.ma-chip').first()).toContainText('-1.0%');
  if (info.project.name === 'desktop-chromium') {
    for (const width of [600, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      for (const [ticker, card] of [['twii', twii], ['tpex', otc]] as const) {
        await card.evaluate(element => element.scrollIntoView({ block: 'center', behavior: 'instant' }));
        await expect.poll(() => card.evaluate(element => ['.index-card-name b', '.index-card-quote b', '[data-testid=index-observation]'].every(selector => {
          const rect = element.querySelector(selector)?.getBoundingClientRect();
          return !!rect && element.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
        }))).toBe(true);
        await card.screenshot({ path: info.outputPath(`b13-a-${width}-${ticker}/market-configured-ma-volume.png`) });
      }
    }
  }
  await page.clock.setFixedTime(new Date(now));
  await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => route.fulfill({ status: 404 }));
  await page.goto('./?page=world&view=indices');
  const row = page.getByRole('row', { name: /台灣加權指數/ }).first();
  await expect(row).toContainText('42,306.23');
  await expect(row).toContainText('收盤 2026-11-05');
  await expect(row.locator('td').first().locator('.index-price-stamp')).toHaveAttribute('title', /收盤報價 2026\/11\/05 13:30 · 更新 2026\/11\/05 14:00（台北）/);
});

test('Atlas 13 A: FX keeps a verified intraday reference and a completed-data date apart', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-15T05:40:00Z') });
  await mockSite(page);
  await page.route('**/my-stock-screener/report/research/**', route => {
    const path = new URL(route.request().url()).pathname.split('/research/')[1]!;
    const body = JSON.parse(researchFixtureBody(path).toString());
    if (path === 'world-assets.json') body.series.usdtwd.referenceQuote = {
      price: 31.251, asOf: '2026-12-15', observedAt: '2026-12-15T13:29:00+08:00',
    };
    return route.fulfill({ json: body });
  });
  await page.goto('./?page=world&view=fx');
  const twd = page.getByRole('button').filter({ hasText: 'USD/TWD' });
  await expect(twd).toContainText('31.2510');
  await expect(twd).toContainText('參考報價');
  await expect(twd).toContainText('已完成日 K');
  await expect(page.locator('.site-topbar .report-date')).toHaveCount(0);
});

test('Atlas 13 A: current account key is masked in the layout and copy requires a click', async ({ page }) => {
  await mockSite(page);
  await mockDeviceAccount(page);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: (value: string) => { (window as Window & { copied?: string }).copied = value; return Promise.resolve(); } },
      configurable: true,
    });
  });
  await page.goto('./?page=console&view=status');
  const storage = page.getByRole('complementary', { name: '目前儲存權限' }).first();
  await expect(storage.getByText(`••••${DEVICE_USER_ID.slice(-4)}`)).toBeVisible();
  await expect(storage).not.toContainText(DEVICE_USER_ID);
  expect(await page.evaluate(() => (window as Window & { copied?: string }).copied)).toBeUndefined();
  await storage.getByRole('button', { name: '複製帳號 key' }).click();
  await expect(storage.getByRole('status')).toContainText('已複製');
  expect(await page.evaluate(() => (window as Window & { copied?: string }).copied)).toBe(DEVICE_USER_ID);
});

test('Atlas 13 A: My data status identifies the previous Taiwan trading day', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-15T06:00:00Z') });
  const report = buildReport(2);
  report.reportDate = '2026-12-14';
  report.markets = [
    { key: 'tw', name: '台股', indices: [{ symbol: '^TWII', close: 123, asOf: '2026-12-14' }] },
    { key: 'us', name: '美股', indices: [{ symbol: '^GSPC', close: 456, asOf: '2026-12-14' }] },
  ];
  await mockSite(page, { report });
  const calendar = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8');
  await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: calendar }));
  await page.goto(isCompactConsole(page) ? './?page=console' : './?page=console&view=status');
  await expect(page.getByLabel('各市場報告資料日')).toContainText('台股 12/14（上一交易日）');
});

test('Atlas 13 A: stock volume and relative strength include a verified same-day close', async ({ page }) => {
  const now = Date.parse('2026-11-05T06:00:00Z');
  await page.clock.install({ time: new Date(now) });
  await mockMarketLogin(page);
  await mockSite(page, { universe: {
    reportDate: '2026-11-04', fields: ['symbol', 'name', 'asOf', 'rsRank'],
    markets: { TW: { scope: 'full', asOf: '2026-11-04', benchmark: '^TWII', rows: [['2330.TW', '台積電', '2026-11-04', 80]] } },
  } });
  const calendar = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8');
  await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: calendar }));
  await page.route('**/functions/v1/market-chart**', route => {
    const url = new URL(route.request().url());
    const quotes = url.searchParams.get('quotes');
    const symbol = url.searchParams.get('symbol') ?? '';
    const make = (ticker: string) => {
      const raw = misRows()[ticker === '^TWII' ? 0 : 1]!;
      const close = parseMisRow({ ...raw, t: '13:30:00', ...(ticker === '^TWII' ? {} : { z: '1828' }) }, ticker, now)!;
      return overlayMis(misYahoo(ticker, true), close);
    };
    if (quotes) return route.fulfill({ json: { asOf: now / 1000, errors: {}, results: Object.fromEntries(
      quotes.split(',').filter(ticker => ticker === '2330.TW' || ticker === '^TWII').map(ticker => [ticker, make(ticker)]),
    ) } });
    if (url.searchParams.get('interval') !== '1d' || (symbol !== '2330.TW' && symbol !== '^TWII')) return route.fallback();
    return route.fulfill({ json: make(symbol) });
  });
  const feature = {
    date: '2026-11-04', close: 1818, volume: 200000, valid: true, returnPct: 1, priorAvg20: 200000,
    rvol: 1, amount: 363600000, amountBasis: 'close-times-volume-proxy', rangePct: 1, missingReason: null,
  };
  const packedFeature = ['feature', ...Object.values(feature)];
  const record = {
    methodVersion: 'research-v1', source: 'fixture', sourceUrl: 'https://example.com/official',
    asOf: '2026-11-04', status: 'ok', publishedAt: null, missingReason: null, symbol: '2330.TW', market: 'TW',
    currency: 'TWD', priceBasis: 'fixture', latest: packedFeature, features: [null, ...Array(20).fill(packedFeature)],
    volumeAverages: {}, amountAverages: {}, volumeTotals: {}, amountTotals: {}, volumePercentile: null, maxVolumeDate: null,
    zeroVolumeDays: 0, validDayRatio: 1, amihud20: null, amihudObservations: 0, amihudUnit: 'fixture',
    upShrinkStreak: 0, downExpandStreak: 0, lastAbnormalDate: null, risks: [null],
  };
  const packed = JSON.stringify(['stock', ...Object.values(record)]);
  await page.route('**/report/research/volume.json', route => route.fulfill({ json: {
    generatedAt: '2026-11-04T14:00:00+08:00',
    storage: { format: 'research-market-v1', markets: { TW: { path: 'volume/TW.json', records: { '2330.TW': [0, Buffer.byteLength(packed), 0] },
      shapes: { stock: Object.keys(record), feature: Object.keys(feature) } } } },
  } }));
  await page.route('**/report/research/volume/TW.json', route =>
    route.fulfill({ status: 206, contentType: 'application/json', body: packed }));
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const chip = page.getByTestId('same-time-volume');
  await expect(chip).toContainText('量比（全日）');
  const chartRatio = (await chip.locator('.indicator-value').innerText()).replace('×', '');
  expect(Number(chartRatio)).toBeGreaterThan(0);
  await page.getByTestId('stock-tab-volume').click();
  const volume = page.getByRole('region', { name: '價量', exact: true });
  await expect(volume).toContainText('日 K 資料日 2026-11-05（已確認收盤）');
  await expect(volume).toContainText('6.17');
  const allDay = volume.getByRole('region', { name: '全日量比', exact: true });
  await expect(allDay).toContainText(chartRatio + ' 倍');
  await expect(allDay).toContainText('含收盤集合競價');
  await expect(allDay).not.toContainText('累計至');
  await page.getByTestId('stock-tab-research').click();
  await expect(page.getByTestId('research-return-range')).toHaveText('起點 2026-11-03 · 至 2026-11-05');
  await expect(page.locator('.analysis-caption')).toContainText('2 個共同交易日 · 藍：台積電／金：加權指數');
  const ranks = page.getByTestId('stock-rs');
  await expect(ranks.locator('b')).toHaveText('80');
  await expect(ranks).toContainText('RS 百分位資料日 2026-11-04（全市場每晚更新）');
  await expect(ranks).toContainText('走勢至 2026-11-05');
});

test('Atlas 13 A: Japan separates observation, policy effective day and waiting monthly fit', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-15T06:00:00Z') });
  await mockSite(page);
  const data = { dates: ['2026-12-11'], series: { JGB10: [2.586], BOJ_TARGET: [.75] } };
  await page.route('**/report/jp-rates.json', route => route.fulfill({ json: {
    version: 1, generatedAt: '2026-12-14T09:34:00Z', asOf: '2026-12-11',
    tenYear: { date: '2026-12-11', value: 2.586, source: 'MOF' },
    policy: { date: '2026-10-01', value: .75, source: 'BOJ' },
    monthlyFit: { asOf: '2026-11-17', reason: 'waiting' }, daily: data, weekly: data, missing: [],
  } }));
  await page.goto('./?page=world&view=jp-bonds');
  await expect(page.getByText(/日本 10 年期殖利率觀測日/)).toContainText('2026/12/11');
  await expect(page.getByText(/日本 10 年期殖利率觀測日/)).toContainText('日銀政策目標生效日 2026/10/01');
  await expect(page.getByText(/來源尚未公布新的完整月/)).toBeVisible();
  await expect(page.locator('.site-topbar .report-date')).toHaveCount(0);
});
