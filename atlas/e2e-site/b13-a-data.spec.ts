import { mockTwForecast } from './volume-forecast-fixture';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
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
    index.asOf = '2026-11-04'; index.maList = [23, 29, 62]; index.maValues = { 23: 45200, 29: 46100, 62: 47800 }; index.close = 990;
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
  await expect(twii.locator('.ma-chip').first()).toContainText(/[-−]6\.4%/);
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

test('Atlas 13 A: My data status shows separate Taipei and New York trading dates', async ({ page }) => {
  await page.clock.install({ time: new Date('2026-12-15T15:42:00Z') });
  const report = buildReport(2);
  report.reportDate = '2026-12-15';
  report.markets = [
    { key: 'tw', indices: [{ symbol: '^TWII', name: '加權', asOf: '2026-12-15' }] },
    { key: 'us', indices: [{ symbol: '^GSPC', name: '標普', asOf: '2026-12-14' }] },
  ];
  await mockSite(page, { report });
  const calendar = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url), 'utf8');
  await page.route('**/report/market-calendar.json', route => route.fulfill({ contentType: 'application/json', body: calendar }));
  await page.goto(isCompactConsole(page) ? './?page=console' : './?page=console&view=status');
  await expect(page.getByText('台股 12/15（今日）／美股 12/14（上一交易日）', { exact: true }))
    .toBeVisible();
  await expect(page.getByText('報告日 12/15（上一交易日）', { exact: true })).toHaveCount(0);
});

test('Atlas 13 A: stock volume and relative strength include a verified same-day close', async ({ page }, info) => {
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
  await mockTwForecast(page, '2330.TW', '2026-11-05', now / 1000, 54, 40_000, 20_000);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  const chip = page.getByTestId('stock-volume-forecast');
  await expect(chip).toHaveAttribute('data-status','post_close');
  await expect(chip).toContainText('收盤量較昨 +100.0%');
  await page.getByTestId('stock-tab-volume').click();
  const volume = page.getByRole('region', { name: '價量', exact: true });
  await expect(volume).toContainText('日 K 資料日 2026-11-05（已確認收盤）');
  await expect(volume).toContainText('6.17');
  const allDay = volume.getByRole('region', { name: '盤中收盤成交量', exact: true });
  await expect(allDay).toContainText('收盤量較昨 +100.0%');
  await expect(allDay).toContainText('實際收盤量2,160 張（2,160,000 股）');
  await expect(allDay).toContainText('不混用日 K 成交量');
  await expect(allDay).toContainText('累計至 13:30（台北）');
  await expect(allDay).not.toContainText('預估全日量');
  const anomaly = volume.getByRole('region', { name: '異常量' });
  await expect(anomaly).toBeVisible();
  await expect(anomaly.getByLabel('異常放量門檻')).toBeVisible();
  const widths = await anomaly.evaluate(el => ({ own: el.clientWidth, parent: el.parentElement!.clientWidth, overflow: el.scrollWidth - el.clientWidth }));
  expect(widths.own).toBeGreaterThan(widths.parent * 0.8);
  expect(widths.overflow).toBeLessThanOrEqual(1);
  await info.attach('volume-controls-responsive.png', { body: await anomaly.screenshot(), contentType: 'image/png' });

  await page.getByTestId('stock-tab-research').click();
  await expect(page.getByTestId('research-return-range')).toHaveText('起點 2026/11/03 · 至 2026/11/05');
  await expect(page.locator('.analysis-caption')).toContainText('2 個共同交易日 · 藍：台積電／金：加權指數');
  const ranks = page.getByTestId('stock-rs');
  await expect(ranks.locator('b')).toHaveText('80');
  await expect(ranks).toContainText('RS 百分位資料日 2026/11/04（全市場每晚更新）');
  await expect(ranks).toContainText('走勢至 2026/11/05');
  await expect(ranks.locator('time')).toHaveText(['2026/11/04', '2026/11/05']);
  for (const locator of await ranks.locator('time').all()) await expect(locator).toHaveCSS('white-space', 'nowrap');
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

test('[B18 R1 R2] prior overseas session and same-day official TPEx close reach the world comparison', async ({ page }) => {
  const now = Date.parse('2026-12-16T07:11:00Z');
  await page.clock.install({ time: new Date(now) });
  await mockMarketLogin(page);
  const report = buildReport(3);
  type Index = { symbol: string; name: string; asOf?: string; close: number; changePct: number };
  const sample = (report.worldIndices as Index[]).find(index => index.symbol === '^TWII')!;
  const symbols = ['^GSPC', '^FCHI', '^GSPTSE', '^BVSP', '^TWOII'];
  report.worldIndices = symbols.map(symbol => ({ ...sample, symbol, name: symbol, asOf: symbol === '^TWOII' ? '2026-12-15' : '2026-12-14', close: 100, changePct: -2 }));
  const tw = (report.markets as { key: string; indices: Index[] }[]).find(row => row.key === 'tw')!;
  const otc = tw.indices.find(row => row.symbol === '^TWOII')!;
  Object.assign(otc, { asOf: '2026-12-15', close: 280.77, changePct: -2.16 });
  await mockSite(page, { report });
  const official = {
    atlasTpexIndexDaily: [
      { day: '2026-12-15', open: 283, high: 284, low: 279, close: 280.77 },
      { day: '2026-12-16', open: 282, high: 289, low: 280, close: 286.55 },
    ],
  };
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams.get('quotes');
    if (!query) return route.fallback();
    const results = Object.fromEntries(query.split(',').map(symbol => {
      if (symbol === '^TWOII') return [symbol, official];
      const utcHour = symbol === '^FCHI' ? '08:00' : symbol === '^BVSP' ? '13:00' : '14:30';
      const stamp = (day: string) => Date.parse(`${day}T${utcHour}:00Z`) / 1000;
      const timezone = ({ '^FCHI': 'Europe/Paris', '^GSPTSE': 'America/Toronto', '^BVSP': 'America/Sao_Paulo' } as Record<string, string>)[symbol] ?? 'America/New_York';
      return [symbol, { chart: { result: [{
        meta: { symbol, exchangeTimezoneName: timezone, regularMarketTime: stamp('2026-12-15') + 6 * 3600, regularMarketPrice: 110 },
        timestamp: [stamp('2026-12-14'), stamp('2026-12-15')],
        indicators: { quote: [{ open: [99, 109], high: [102, 111], low: [98, 108], close: [100, 110], volume: [0, 0] }] },
      }] } }];
    }));
    return route.fulfill({ json: { asOf: now / 1000, results, errors: {} } });
  });
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true });
  await expect(card.locator('.index-card-quote b')).toHaveText('286.55');
  await expect(card.getByTestId('index-observation')).toHaveText('收盤 12/16（來源：櫃買中心官方日 K）');
  await page.goto('./?page=world&view=indices');
  for (const symbol of symbols) {
    const index = page.getByRole('row').filter({ has: page.getByRole('rowheader').filter({ hasText: symbol }) });
    const date = symbol === '^TWOII' ? '2026-12-16' : '2026-12-15';
    await expect(index.getByText(`收盤 ${date}`, { exact: true })).toHaveAttribute('title', new RegExp(`完成日 K 資料日 ${date}`));
    await expect(index).toContainText(symbol === '^TWOII' ? '286.55' : '110.00');
    await expect(index.locator('td').nth(1)).toContainText(symbol === '^TWOII' ? '2.06%' : '10.00%');
  }
});

test('大盤卡片分清楚當天收盤與前一天的日報評分', async ({ page }, info) => {
  const now = Date.parse('2026-12-30T09:20:00Z');
  await page.clock.setFixedTime(new Date(now));
  await page.setViewportSize({ width: 390, height: 844 });
  await mockMarketLogin(page);
  const report = buildReport(3);
  const tw = (report.markets as { key: string; indices: Record<string, unknown>[]; lineText: string }[]).find(row => row.key === 'tw')!;
  const index = tw.indices.find(row => row.symbol === '^TWII')!;
  Object.assign(index, { asOf: '2026-12-29', close: 38773.48, maList: [23, 29, 62],
    maValues: { 23: 38881.50, 29: 38765.78, 62: 42520.03 }, score: -2, scoreMax: 3, scoreLabel: '偏空' });
  tw.lineText = '💡 台灣加權指數\n   ├ 均線: 偏空 (-2/3MA - 23/29/62)\n   └  多頭趨勢中的空頭走勢';
  await mockSite(page, { report });
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    if (!new URL(route.request().url()).searchParams.get('quotes')?.split(',').includes('^TWII')) return route.fallback();
    const row = parseMisRow({ c: 't00', ex: 'tse', n: '加權指數', z: '39075.91', o: '38800', h: '39100',
      l: '38700', y: '38773.48', v: '-', d: '20261230', t: '13:30:00' }, '^TWII', now)!;
    return route.fulfill({ json: { asOf: now / 1000, results: { '^TWII': misOnlyChart(row) }, errors: {} } });
  });
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  await expect(card.locator('.index-card-quote b')).toHaveText('39,075.91');
  await expect(card.getByTestId('index-observation')).toContainText('收盤 12/30');
  await expect(card.locator('.index-score')).toContainText('偏空');
  await expect(card.locator('.ma-chip').first()).toContainText('+0.5%');
  await expect(card.locator('.index-score')).toHaveText(/偏空\s*-2\/3\s*（12\/29 收盤）/);
  await expect(page.locator('.line-card')).toContainText('偏空，3 條均線合計 -2 分（MA23、MA29、MA62）');
  await expect(card.getByText('指標依 12/29 報告')).toBeVisible();
  if (info.project.name === 'desktop-chromium') {
    await card.scrollIntoViewIfNeeded();
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    const shot = await card.screenshot({ path: info.outputPath('g4-index-score-after-390.png'), animations: 'disabled' });
    await info.attach('g4-index-score-after-390.png', { body: shot, contentType: 'image/png' });
    // Temporary transfer of this synthetic review screenshot; removed after it is committed.
    console.log('B44G4_AFTER_SHA ' + createHash('sha256').update(shot).digest('hex'));
    const encoded = shot.toString('base64');
    for (let i = 0; i < encoded.length; i += 1500) console.log('B44G4_AFTER_' + i + ' ' + encoded.slice(i, i + 1500));
  }
});
