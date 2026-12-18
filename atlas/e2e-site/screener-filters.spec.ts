import './screener-display-group.scenario';
import { accessEnvelope, accountPreference, installLineAccount, mockDeviceAccount } from './account-fixture';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, mockSite, NO_LIVE_QUOTES, screenerFixtures, yahooChart } from './mocks';
import './screener-volatility-filters.scenario';

// Set SCREENSHOT_DIR to keep a picture of the sheet (used for manual visual checks, not by CI).
const shotDir = process.env.SCREENSHOT_DIR;

test('saving a rule watchlist explains that a quick keyword is not saved', async ({ page }) => {
  await mockDeviceAccount(page);
  const universe = screenerFixtures.universe();
  const us = universe.markets.US;
  us.rows = us.rows.slice(0, 3); // AAPL and MSFT meet the rule; NVDA does not.
  us.rows[2][universe.fields.indexOf('volumeAvg20')] = 600_000;
  await mockSite(page, { universe });
  await page.goto('./?page=screener&group=universe-us&f=vol:700000');
  const rows = page.locator('.screener-row .row-id b');
  await expect(rows).toHaveText(['AAPL', 'MSFT']);
  await page.getByRole('searchbox', { name: '在群組內篩選' }).fill('AAPL');
  await expect(rows).toHaveText(['AAPL']);

  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  const notice = '搜尋關鍵字不會儲存。清單會依「篩選條件」更新。';
  await expect(page.getByText(notice, { exact: true })).toBeVisible();
  const submit = page.getByRole('button', { name: '儲存並追蹤清單' });
  await expect(submit).toHaveAccessibleDescription(notice);
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('美股成交量測試');
  await submit.click();
  const result = page.getByRole('region', { name: '清單追蹤結果' });
  await expect(result).toContainText('美股成交量測試');
  await expect(result).toContainText('AAPL');
  await expect(result).toContainText('MSFT');
  await expect(result).not.toContainText('NVDA');
});

test('growth grades and sources can be read by tapping a growth value', async ({ page }, info) => {
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  const growth = screenerFixtures.growth() as { fields: string[]; rows: unknown[][] };
  growth.fields.push('gQ');
  const rivian = growth.rows.find((row) => row[0] === 'RIVN')!;
  rivian[growth.fields.indexOf('lv')] = 'partial';
  rivian[growth.fields.indexOf('epsQ')] = [45, null, 25];
  rivian[growth.fields.indexOf('gQ')] = 0b10;
  await page.route('**/my-stock-screener/report/growth.json', (route) => route.fulfill({ json: growth }));
  await page.goto('./?page=screener&group=universe-us&f=eps:4:20');
  await page.getByRole('searchbox', { name: '在群組內篩選' }).fill('RIVN');

  const row = page.locator('.screener-row', { hasText: 'RIVN' });
  const details = row.getByRole('button', { name: /EPS .*推 低 部分缺漏 資料說明/ });
  await expect(details).toBeVisible();
  await expect(details.locator('.growth-pill-marks')).toHaveText('推低部分缺漏');
  await expect(page.getByText('推＝含推算第 4 季', { exact: false })).toBeVisible();
  if (process.env.GROWTH_GRADE_SCREENSHOT && info.project.name === 'iphone-webkit') {
    expect(page.viewportSize()?.width).toBe(390);
    await page.screenshot({ path: process.env.GROWTH_GRADE_SCREENSHOT, scale: 'css' });
  }

  if (info.project.use.hasTouch) await details.tap();
  else await details.click();
  const dialog = page.getByRole('dialog', { name: 'RIVN 成長率資料' });
  await expect(dialog).toContainText('低信心排除 1 季、缺資料 1 季');
  await expect(dialog).toContainText('含以全年減前三季推算的第 4 季');
  await expect(dialog).toContainText('財報品質：部分缺漏');
  await expect(dialog).toContainText('來源：季度 SEC XBRL frames');
  await dialog.getByRole('button', { name: '關閉' }).click();
  await expect(dialog).toHaveCount(0);
  await row.getByRole('link', { name: /RIVN.*圖表/ }).click();
  await expect(page).toHaveURL(/page=chart&symbol=RIVN/);
});

test('temporary filters reset across groups and markets, start from the URL on fresh visits, survive a nav round trip and reset on a repeated nav tap', async ({ page }) => {
  await mockDeviceAccount(page);
  const key = accountPreference('atlas-screener-filters-v1');
  const legacy = JSON.stringify({ TW: 'vol:999999999', US: 'vol:888888888' });
  await page.addInitScript(({ key, legacy }) => localStorage.setItem(key, legacy), { key, legacy });
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  await page.goto('./?page=screener&group=tw_g1&f=vol:1000000');
  const chips = page.getByRole('group', { name: '已套用的篩選條件' });
  await expect(chips).toBeVisible();
  await page.getByRole('button', { name: '台股全市場篩選', exact: true }).click();
  await expect(chips).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('textbox', { name: '自訂20日平均成交量下限（張）' }).fill('1000');
  await sheet.getByRole('button', { name: /^套用/ }).click();
  await expect(chips).toBeVisible();
  // Phone and tablet show one market's chips at a time; the 台股｜美股 switch brings up the US row.
  if (page.viewportSize()!.width < 1100) await page.getByRole('group', { name: '市場', exact: true }).getByRole('button', { name: '美股', exact: true }).click();
  await page.getByRole('button', { name: '美股全市場篩選', exact: true }).click();
  await expect(chips).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await page.getByRole('button', { name: /篩選條件/ }).click();
  await sheet.getByRole('textbox', { name: '自訂20日平均成交量下限（股）' }).fill('100000');
  await sheet.getByRole('button', { name: /^套用/ }).click();
  await expect(chips).toBeVisible();
  // Leaving for another page and coming back through the bottom bar keeps the market, filters and URL.
  const nav = page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
  await nav.getByRole('button', { name: '市場', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
  await expect(chips).toHaveCount(0);
  await nav.getByRole('button', { name: '選股', exact: true }).click();
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(chips).toBeVisible();
  await expect(chips.getByRole('button', { name: /移除條件/ })).toHaveCount(1);
  expect(new URL(page.url()).searchParams.get('group')).toBe('universe-us');
  expect(new URL(page.url()).searchParams.get('f')).toBe('vol:100000');
  // Tapping 選股 again while filtered returns to the page default: no filters, the default group, a clean URL.
  await nav.getByRole('button', { name: '選股', exact: true }).click();
  await expect(chips).toHaveCount(0);
  await expect(page.locator('.screener-row').first()).toBeVisible();
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  expect(new URL(page.url()).searchParams.get('group')).toBeNull();
  // A fresh visit never restores the legacy per-market preference; a reload starts from its URL.
  await page.goto('./?page=screener&group=universe-tw');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(chips).toHaveCount(0);
  await page.goto('./?page=screener&group=universe-tw&f=vol:1000000');
  await expect(chips).toBeVisible();
  await page.reload();
  await expect(chips).toBeVisible();
  expect(new URL(page.url()).searchParams.get('f')).toBe('vol:1000000');
  // Within the screener, switching group still resets the temporary conditions.
  // Phone and tablet show one market's chips at a time; the 台股｜美股 switch brings up the US row.
  if (page.viewportSize()!.width < 1100) await page.getByRole('group', { name: '市場', exact: true }).getByRole('button', { name: '美股', exact: true }).click();
  await page.getByRole('button', { name: '美股全市場篩選', exact: true }).click();
  await expect(chips).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  expect(await page.evaluate(key => localStorage.getItem(key), key)).toBe(legacy);
});

test('average volume AND stacked annual gates survive sharing and saved strategies while fresh visits reset', async ({ page, isolatedContext }) => {
  const universe = screenerFixtures.universe() as { fields: string[]; markets: { TW: { rows: unknown[][] } } };
  const growth = screenerFixtures.growth() as { rows: unknown[][] };
  universe.markets.TW.rows = universe.markets.TW.rows.slice(0, 5);
  const histories = [[25, 15, 15, 15, 15], [25, 15, 15, 15, 15], [25, 5, 5, 5, 5], [15, 15, 15, 15, 15], [25, 15, 15, 15, 15]];
  const financialTemplate = growth.rows[0];
  growth.rows = universe.markets.TW.rows.map((row, index) => {
    const financial = [...financialTemplate];
    financial[0] = row[0];
    financial[7] = histories[index];
    financial[10] = 0;
    return financial;
  });
  universe.markets.TW.rows.forEach((row, index) => {
    row[universe.fields.indexOf('volumeAvg20')] = [1_000_000, 999_999, 2_000_000, 2_000_000, null][index];
  });
  const setup = async (target: Page) => {
    await mockSite(target, { report: buildReport(20), fundamentals: true });
    await target.route('**/my-stock-screener/report/universe.json', (route) => route.fulfill({ json: universe }));
    await target.route('**/my-stock-screener/report/growth.json', (route) => route.fulfill({ json: growth }));
  };
  await mockDeviceAccount(page);
  await setup(page);
  await page.goto('./?page=screener&group=universe-tw&f=epsy:5:10;epsy:1:20');
  await expect(page.locator('.result-count')).toHaveText('3 / 5 檔');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('region', { name: '20 日平均成交量（張）' }).getByRole('button', { name: '≥1,000 張', exact: true }).click();
  await expect(sheet.getByRole('button', { name: '套用（1 檔）' })).toBeEnabled();
  const viewport = page.viewportSize()!;
  await page.setViewportSize({ width: 390, height: 280 });
  await expect(sheet.getByRole('button', { name: '套用（1 檔）' })).toBeInViewport({ ratio: 1 });
  await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
  await page.setViewportSize(viewport);
  const filters = 'vol:1000000;epsy:5:10;epsy:1:20';
  expect(new URL(page.url()).searchParams.get('f')).toBe(filters);
  await expect(page.locator('.result-count')).toHaveText('1 / 5 檔');
  await expect(page.locator('.screener-row')).toContainText('1301');
  const sharedUrl = page.url();
  const fresh = await (await isolatedContext()).newPage();
  try {
    await setup(fresh);
    await fresh.goto(sharedUrl);
    await expect(fresh.locator('.result-count')).toHaveText('1 / 5 檔');
    expect(new URL(fresh.url()).searchParams.get('f')).toBe(filters);
  } finally { await fresh.close(); }
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('成交量與疊加成長');
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toBeVisible();
  const strategyUrl = page.url();
  await page.goto('./?page=screener&group=universe-us&f=vol:100000;rev:4:10;rev:1:20');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  await sheet.getByRole('button', { name: /^套用/ }).click();
  await page.goto('./?page=screener&group=universe-tw');
  await expect(page.locator('.result-count')).toHaveText('5 檔');
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await page.goto('./?page=screener&group=universe-us');
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toHaveCount(0);
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await page.goto(strategyUrl);
  await page.reload();
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('成交量與疊加成長');
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('1301');
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('20 日均量 ≥1,000 張');
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('EPS 年增 近5年皆≥10%');
  await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('EPS 年增 ≥20%');
  await page.goto(sharedUrl);
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const custom = sheet.getByRole('textbox', { name: '自訂20日平均成交量下限（張）' });
  await sheet.getByLabel('草稿條件').getByRole('button', { name: /移除20 日均量/ }).click();
  await expect(custom).toHaveValue('');
  await expect(sheet.getByRole('button', { name: '套用（3 檔）' })).toBeEnabled();
  await sheet.getByRole('button', { name: '重設', exact: true }).click();
  await expect(custom).toHaveValue('');
  await expect(sheet.getByLabel('草稿條件')).toHaveCount(0);
  await expect(sheet.getByRole('button', { name: '套用（5 檔）' })).toBeEnabled();
});

test('average volume threshold is optional, customizable, persisted and removable', async ({ page }, info) => {
  await mockDeviceAccount(page);
  const report = buildReport(20);
  const groups = report.groups as { key: string; items: { volume: number | null; status: string; metrics: { volumeAvg20?: number | null } }[] }[];
  const group = groups.find((entry) => entry.key === 'tw_g1')!;
  const volumes = [99_999, 100_000, 1_000_000, null, 0, 250_000];
  group.items.forEach((entry, index) => { entry.volume = 99_999_999; entry.metrics = { ...entry.metrics, volumeAvg20: volumes[index]! }; entry.status = 'matched'; });
  await mockSite(page, { report });
  await page.goto('./?page=screener&group=tw_g1');
  await expect(page.locator('.result-count')).toHaveText('6 檔');
  await page.getByRole('button', { name: '篩選條件' }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  const volume = sheet.getByRole('region', { name: '20 日平均成交量（張）' });
  await expect(volume.getByRole('button', { name: '不限', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await volume.getByRole('button', { name: '≥1,000 張', exact: true }).click();
  await expect(sheet.getByRole('button', { name: '套用（1 檔）' })).toBeEnabled();
  await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
  await expect(page.locator('.result-count')).toHaveText('1 / 6 檔');
  await expect(page).toHaveURL(/vol(?::|%3A)1000000/);

  await page.getByRole('button', { name: /篩選條件/ }).click();
  const custom = sheet.getByRole('textbox', { name: '自訂20日平均成交量下限（張）' });
  await custom.fill('-1');
  await expect(custom).toHaveAttribute('aria-invalid', 'true');
  await expect(sheet.getByRole('button', { name: /套用/ })).toBeDisabled();
  await custom.fill('250');
  await expect(sheet.getByRole('button', { name: '套用（2 檔）' })).toBeEnabled();
  if (shotDir) await page.screenshot({ path: `${shotDir}/filters-shares-${info.project.name}.png` });
  await sheet.getByRole('button', { name: '套用（2 檔）' }).click();
  const filteredUrl = page.url();
  await page.reload();
  await expect(page.locator('.result-count')).toHaveText('2 / 6 檔');
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('20 日均量 ≥250 張');
  await page.goto('./?page=screener&group=tw_g1');
  await expect(page.locator('.result-count')).toHaveText('6 檔');
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await page.goto(filteredUrl);
  await expect(page.locator('.result-count')).toHaveText('2 / 6 檔');
  await page.getByRole('button', { name: /移除.*20 日均量/ }).click();
  await expect(page.locator('.result-count')).toHaveText('6 檔');
  await page.getByRole('button', { name: '篩選條件' }).click();
  await custom.fill('100');
  await expect(sheet.getByRole('button', { name: '套用（3 檔）' })).toBeEnabled();
  await custom.fill('0.999');
  await expect(sheet.getByLabel('草稿條件')).toContainText('20 日均量 ≥999 股');
  await custom.fill('100.001');
  const fractionChip = sheet.getByLabel('草稿條件').getByRole('button', { name: '移除20 日均量 ≥100 張' });
  await expect(fractionChip).toHaveAttribute('title', '實際門檻：100,001 股');
  await expect(sheet.getByRole('button', { name: '套用（2 檔）' })).toBeEnabled();
  await custom.fill('0');
  await expect(sheet.getByRole('button', { name: '套用（6 檔）' })).toBeEnabled();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test('filter sheet offers EMA20 distance and the 1.1 / 1.2 / 1.5 volume presets', async ({ page }, info) => {
  await mockSite(page, { report: buildReport(20) });
  await page.goto('./?page=screener&group=tw_g1');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await page.getByRole('button', { name: '篩選條件' }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });

  // Only EMA20 is left under 「均線乖離」.
  const distance = sheet.getByRole('region', { name: '均線乖離' });
  await expect(distance.getByRole('slider')).toHaveCount(2); // lower + upper handle of one range
  await expect(distance.getByRole('slider', { name: 'EMA20 下限' })).toBeVisible();
  await expect(distance).not.toContainText('MA50');
  await expect(distance).not.toContainText('MA200');

  if (shotDir) await page.screenshot({ path: `${shotDir}/filters-ema-${info.project.name}.png` });

  // Volume presets: single choice, tapping the lit one clears it, no free-form input.
  const volume = sheet.getByRole('region', { name: '量比' });
  await expect(volume.locator('details')).not.toHaveAttribute('open');
  await volume.getByText('量比說明', { exact: true }).click();
  await expect(volume).toContainText('今日成交量 ÷ 前一交易日成交量。');
  await expect(volume.getByRole('textbox')).toHaveCount(0);
  const preset = (name: string) => volume.getByRole('button', { name, exact: true });
  await preset('≥1.2').click();
  await expect(preset('≥1.2')).toHaveAttribute('aria-pressed', 'true');
  await preset('≥1.5').click();
  await expect(preset('≥1.2')).toHaveAttribute('aria-pressed', 'false');
  await expect(preset('≥1.5')).toHaveAttribute('aria-pressed', 'true');
  await preset('≥1.5').click();
  await expect(preset('不限')).toHaveAttribute('aria-pressed', 'true');
  if (shotDir) await page.screenshot({ path: `${shotDir}/filters-${info.project.name}.png` });
});

test('an old vr link and retired MA tokens are read with the new meaning', async ({ page }, info) => {
  await mockSite(page, { report: buildReport(20) });
  await page.goto('./?page=screener&group=tw_g1&f=ma50:-5:5;vr:1.3');
  const chips = page.getByRole('group', { name: '已套用的篩選條件' });
  await expect(chips).toContainText('量比 ≥1.3');
  await expect(chips).not.toContainText('MA50');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const volume = page.getByRole('dialog', { name: '篩選條件' }).getByRole('region', { name: '量比' });
  await expect(volume).toContainText('目前條件：≥1.3');
  for (const name of ['≥1.1', '≥1.2', '≥1.5', '不限'])
    await expect(volume.getByRole('button', { name, exact: true })).toHaveAttribute('aria-pressed', 'false');
  await volume.scrollIntoViewIfNeeded();
  if (shotDir) await page.screenshot({ path: `${shotDir}/filters-legacy-${info.project.name}.png` });
});

test('saved individual minimum MA overrides EMA20 and survives opening the same saved strategy', async ({ page, baseURL }) => {
  // The board starts decorative chart reads as the saved result appears, just before
  // this test reloads. Keep those known synthetic GETs on loopback so a canceled
  // navigation cannot leave a pathless WebKit CONNECT to the test-only HTTPS host.
  const fixture = new URL('/__atlas_e2e/saved-ma/market-chart', baseURL);
  const symbols = ['2330.TW', '1101.TW'];
  const days = new Map(symbols.map(symbol => [`?symbol=${symbol}&interval=1d&range=5y&events=1`, symbol]));
  const searches = [...days.keys(), ...symbols.map(symbol => `?quotes=${symbol}`),
    `?quotes=${symbols.join(',')}`, `?quotes=${[...symbols].reverse().join(',')}`];
  await page.addInitScript(({ origin, path, searches }) => {
    if (location.origin !== origin) return;
    const original = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const endpoint = 'https://edge.test/functions/v1/market-chart';
      if (typeof input !== 'string' || !input.startsWith(endpoint + '?') || (init?.method ?? 'GET').toUpperCase() !== 'GET')
        return original(input, init);
      const search = input.slice(endpoint.length);
      return original(searches.includes(search) ? path + search : input, init);
    };
  }, { origin: fixture.origin, path: fixture.pathname, searches });
  await page.route(url => url.origin === fixture.origin && url.pathname === fixture.pathname, route => {
    const search = new URL(route.request().url()).search;
    expect(route.request().method()).toBe('GET');
    expect(searches).toContain(search);
    const symbol = days.get(search);
    return route.fulfill({ json: symbol ? yahooChart(symbol, '1d') : NO_LIVE_QUOTES });
  });
  await mockDeviceAccount(page);
  await page.addInitScript(({ key }) => localStorage.setItem(key, JSON.stringify({
    version: 1, nextId: 2, groups: [], stocks: [{ id: 1, ticker: '2330.TW', group_id: 'ungrouped', ma1: 50, ma2: 3, ma3: 20, ma4: 0 }],
  })), { key: accountPreference('atlas-parameter-workspace-v1') });
  const report = buildReport(20);
  const groups = report.groups as { key: string; items: unknown[] }[];
  groups.find(group => group.key === 'tw_g1')!.items = [
    { symbol: '2330.TW', name: '固定參數股', close: 110, changePct: 1, maList: [20, 50], maValues: { 3: 100, 20: 130, 50: 120 }, metrics: { ema20: -15 } },
    { symbol: '1101.TW', name: '預設參數股', close: 110, changePct: 1, maList: [20], maValues: { 20: 130 }, metrics: { ema20: 5 } },
  ];
  await mockSite(page, { report });
  const unexpectedMarketRequests: string[] = [];
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    // Do not let any unrecognized method, selector or interval reach the broad fixture.
    unexpectedMarketRequests.push(route.request().method());
    return route.abort('blockedbyclient');
  });
  await page.goto('./?page=screener&group=tw_g1&f=ema20:0:20');
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330', '1101']);
  await expect(page.locator('.screener-row').first()).toContainText('MA3 +10.0%');
  await expect(page.locator('.screener-row').nth(1)).toContainText('EMA20 +5.0%');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await expect(sheet.getByRole('slider', { name: '固定最小均線／EMA20 下限' })).toBeVisible();
  await expect(sheet.getByRole('region', { name: '今日漲跌' })).toHaveCount(0);
  await sheet.getByRole('button', { name: '關閉篩選' }).click();
  await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
  await page.getByRole('textbox', { name: '自選清單名稱' }).fill('個股固定乖離');
  await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
  const result = page.getByRole('region', { name: '清單追蹤結果' });
  await expect(result).toContainText('固定參數股');
  await expect(result).toContainText('預設參數股');
  await page.reload();
  await expect(result).toContainText('固定參數股');
  await expect(result).toContainText('預設參數股');
  expect(unexpectedMarketRequests).toEqual([]);
});

test('unavailable full-market data with a moving-average filter never loops parameter reads', async ({ page }) => {
  await installLineAccount(page);
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  let parameterReads = 0;
  await page.route('**/functions/v1/user-settings', route => {
    const action = route.request().postDataJSON().action;
    if (action === 'stocks.list') parameterReads++;
    return route.fulfill({ json: action === 'access.get' ? accessEnvelope(undefined, 'cloud') : { ok: true, data: [] } });
  });
  await page.route('**/my-stock-screener/report/universe.json', route => route.fulfill({ status: 503, body: 'temporarily unavailable' }));
  await page.goto('./?page=screener&group=universe-tw&f=ema20:0:20');
  await expect(page.getByRole('button', { name: /篩選條件/ })).toBeDisabled();
  await page.getByRole('combobox', { name: '排序' }).selectOption('gain');
  await page.getByRole('combobox', { name: '排序' }).selectOption('loss');
  expect(parameterReads).toBe(0);
});


test('a stale RS rank or stale liquidity does not make the current TW data usable', async ({ page }) => {
  const universe = screenerFixtures.universe();
  universe.fields.push('asOf');
  universe.markets.TW.rows = universe.markets.TW.rows.slice(0, 5);
  universe.markets.TW.rows.forEach((row, index) => {
    row.push(index ? '2026-10-08' : '2026-10-07');
    if (index) {
      row[universe.fields.indexOf('rsRank')] = null;
      row[universe.fields.indexOf('volumeAvg20')] = null;
    }
  });
  await mockSite(page, { universe, report: buildReport(20) });
  const load = async (filters: string) => {
    const [response] = await Promise.all([
      page.waitForResponse('**/my-stock-screener/report/universe.json'),
      page.goto('./?page=screener&group=universe-tw&f=' + filters),
    ]);
    expect(response.ok()).toBe(true);
  };
  await load('rs:80');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await expect(page.locator('.active-filters .chip-off')).toHaveText('RS 今日無資料，未套用');
  await load('tr:slope,near20;vol:1000000');
  await expect(page.getByText(/流動性條件無法套用/)).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
});

test('turnover and financial quality conditions apply and survive a reload', async ({ page }, info) => {
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  const growth = screenerFixtures.growth() as { fields: string[]; rows: unknown[][] };
  const qualityIndex = growth.fields.indexOf('lv');
  for (const row of growth.rows) if (qualityIndex >= 0) row[qualityIndex] = 'good';
  await page.route('**/report/growth.json', route => route.fulfill({json:growth}));
  await page.goto('./?page=screener&group=universe-us');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', {name:'篩選條件'});
  await sheet.getByRole('textbox', {name:'自訂20日平均成交金額下限（百萬美元）'}).fill('1');
  await sheet.getByRole('group',{name:'財報品質門檻'}).getByRole('button',{name:'良好或未知'}).click();
  await sheet.locator('label.fs-switch').filter({ has: page.getByRole('switch', { name: '排除近4季低信心 EPS' }) }).click();
  await expect(sheet.getByRole('switch', { name: '排除近4季低信心 EPS' })).toBeChecked();
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await sheet.getByRole('group',{name:'財報品質門檻'}).scrollIntoViewIfNeeded();
    await page.screenshot({path:info.outputPath('screener-quality-390.png'),scale:'css'});
  }
  await sheet.getByRole('button',{name:/^套用/}).click();
  const chips = page.getByRole('group',{name:'已套用的篩選條件'});
  await expect(chips).toContainText('20 日均額 ≥1 百萬美元');
  await expect(chips).toContainText('財報品質：良好或未知');
  await expect(chips).toContainText('排除近4季低信心 EPS');
  expect(new URL(page.url()).searchParams.get('f')).toBe('amt:1000000;fq:good;fqeps:1');
  await page.reload();
  await expect(chips).toContainText('財報品質：良好或未知');
  await expect(chips.getByRole('button',{name:/移除條件/})).toHaveCount(3);
});


test('Taiwan monthly revenue filters retain their URL and chips', async ({ page }, info) => {
  const report = buildReport(20);
  const groups = report.groups as { key: string; items: unknown[] }[];
  groups.find(group => group.key === 'tw_g1')!.items = [
    { symbol: '2330.TW', name: '月營收達標股', close: 110, changePct: 1, maList: [20], maValues: { 20: 100 } },
    { symbol: '1101.TW', name: '月營收未達標股', close: 100, changePct: 1, maList: [20], maValues: { 20: 100 } },
  ];
  await mockSite(page, { report, fundamentals: true });
  const rows = (yoy: number) => ['2026-08', '2026-09', '2026-10'].map(month => ({ month, revenue: 1000000, priorMonthRevenue: 1000000, priorYearRevenue: 1000000, reported: true, mom: 0, yoy }));
  await page.route('**/my-stock-screener/report/tw-monthly-revenue.json', route => route.fulfill({ json: {
    version: 1, unit: 'TWD', asOf: '2026-10', generatedAt: '2026-11-29',
    coverage: { month: '2026-10', reported: 2, expected: 10 }, items: {
      '2330.TW': { rows: rows(10), yoy3: 10 }, '1101.TW': { rows: rows(9), yoy3: 9 },
    },
  } }));
  await page.goto('./?page=screener&group=tw_g1');
  await page.getByRole('button', { name: /篩選條件/ }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await expect(sheet.getByRole('region', { name: '台股月營收' })).toContainText('10 月營收公布中（2/10 家）');
  await sheet.getByRole('textbox', { name: '月營收年增率門檻', exact: true }).fill('10');
  await sheet.getByRole('textbox', { name: '三月累計營收年增率門檻' }).fill('10');
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await sheet.getByRole('region', { name: '台股月營收' }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('monthly-revenue-390.png'), scale: 'css' });
  }
  await sheet.getByRole('button', { name: /^套用/ }).click();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
  await expect(page.getByRole('group', { name: '已套用的篩選條件' })).toContainText('近 3 月營收年增 ≥10%');
  expect(new URL(page.url()).searchParams.get('f')).toBe('mrev:3:10;mrev3:10');
  await page.reload();
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['2330']);
});


test('SC1: the market deep link picks the US group before any Taiwan quote work, with explicit group precedence', async ({ page }) => {
  const requested = await mockSite(page, { report: buildReport(4), fundamentals: true });
  await page.goto('./?page=screener&market=us');
  await expect(page).toHaveURL(/page=screener&market=us$/);
  const us = page.getByRole('group', { name: '美股選股群組', exact: true });
  await expect(us.locator('[aria-pressed="true"]')).toContainText('標普 500 成分股潛伏');
  await expect(page.locator('.screener-row .row-id b').first()).toBeVisible();
  expect(requested.filter(symbol => /\.TWO?$/.test(symbol))).toEqual([]);

  await page.goto('./?page=screener&market=us&group=tw_g1');
  const tw = page.getByRole('group', { name: '台股選股群組', exact: true });
  await expect(tw.locator('[aria-pressed="true"]')).toBeVisible();
  await expect(page.locator('.screener-row .row-id b').first()).toHaveText('2454');
  await expect(page).toHaveURL(/market=us&group=tw_g1$/);
});

test('SC1: a missing US report group falls back directly to the US universe', async ({ page }) => {
  const report = buildReport(4);
  report.groups = (report.groups as { market: string }[]).filter(group => group.market !== 'US');
  await mockSite(page, { report, fundamentals: true });
  await page.goto('./?page=screener&market=us&group=missing');
  const us = page.getByRole('group', { name: '美股選股群組', exact: true });
  await expect(us.locator('button.universe-chip')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.screener-row .row-id b')).toContainText(['AAPL']);
});
