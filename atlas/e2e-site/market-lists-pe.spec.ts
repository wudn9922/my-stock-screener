import { settleLayout } from './layout';
import { holdChart } from '../e2e-support/candle-touch';
import { readFileSync } from 'node:fs';
import { peHistory } from './series-colors';
import { test } from '../e2e-support/test';
import { expect, type Locator, type Page } from '@playwright/test';
import { dailyBars, mockSite, yahooChart } from './mocks';
import { mockDeviceAccount, accountDatabase, mockMarketLogin } from './account-fixture';
import { researchFixtureBody } from './research-fixtures';
import { openPanel, closePanel, searchSymbol } from '../e2e/site-helpers';
import { chooseDrawingTool } from '../e2e/drawing-picker-helper';
import { universeBody } from '../tests/fixtures/industry/universeGen';
import { isCompactConsole } from './console-nav';

async function setup(page: Page) {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/themes*.json', route => {
    const name = new URL(route.request().url()).pathname.endsWith('themes-tw.json') ? 'themes-tw' : 'themes';
    return route.fulfill({ contentType: 'application/json', body: readFileSync(new URL(`../src/report/fixtures/${name}.sample.json`, import.meta.url)) });
  });
  await page.route('**/my-stock-screener/report/research/**', route => {
    try { return route.fulfill({ contentType: 'application/json', body: researchFixtureBody(new URL(route.request().url()).pathname.split('/research/')[1]!) }); }
    catch { return route.fulfill({ status: 404 }); }
  });
  await page.route('**/my-stock-screener/report/financials/*.json', route => {
    const key = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-1)!);
    try { return route.fulfill({ contentType: 'application/json', body: readFileSync(new URL(`../../docs/report/financials/${key}`, import.meta.url)) }); }
    catch { return route.fulfill({ status: 404 }); }
  });
}
const noOverflow = (page: Page) => page.evaluate(() => Math.max(document.documentElement.scrollWidth - innerWidth, document.getElementById('main')!.scrollWidth - document.getElementById('main')!.clientWidth));
async function savedDrawings(page: Page, symbol: string) {
  return page.evaluate(({ database, symbol }) => new Promise<number>((resolve, reject) => {
    const request = indexedDB.open(database);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const row = db.transaction('symbols', 'readonly').objectStore('symbols').get(symbol);
      row.onsuccess = () => { resolve(row.result?.drawings.length ?? 0); db.close(); };
      row.onerror = () => { reject(row.error); db.close(); };
    };
  }), { database: accountDatabase(), symbol });
}

test('FX and commodities start as lists, offer a continuous gallery and open the complete chart workbench', async ({ page }, info) => {
  const errors: string[] = []; page.on('pageerror', error => errors.push(error.message));
  await mockDeviceAccount(page); await setup(page);
  await page.goto('./?page=world&view=commodities');
  await expect(page.locator('.asset-list-row')).toHaveCount(7);
  await expect(page.locator('[data-testid="research-candle-host"]')).toHaveCount(0);
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  const wti = page.locator('.world-candle-card').first();
  await expect(wti.locator('.candle-ohlc')).toContainText('O ');
  const oldIdentity = await wti.locator('.drawable-candles').getAttribute('data-drawing-symbol');
  await wti.getByRole('button', { name: /開啟完整圖表/ }).click();
  await expect(page.getByTestId('active-symbol')).toHaveText('WTI');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  expect(new URL(page.url()).searchParams.get('symbol')).toBe(oldIdentity);
  await expect(page.getByTestId('header-quote')).toContainText('USD／桶');
  await openPanel(page, 'indicators');
  await page.getByRole('spinbutton', { name: 'SMA 週期', exact: true }).fill('30');
  await page.getByRole('button', { name: '新增 SMA', exact: true }).click();
  await closePanel(page);
  await expect(page.locator('.indicator-chip')).toContainText('SMA 30');
  await chooseDrawingTool(page, '水平線');
  const box = (await page.getByTestId('chart').boundingBox())!;
  await page.mouse.move(box.x + box.width * .5, box.y + box.height * .5);
  await page.mouse.down(); await page.mouse.move(box.x + box.width * .51, box.y + box.height * .51); await page.mouse.up();
  await expect(page.getByRole('toolbar', { name: '所選畫線操作' })).toBeVisible();
  await expect.poll(() => savedDrawings(page, oldIdentity!)).toBe(1);
  await page.reload();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('.indicator-chip')).toContainText('SMA 30');
  await page.goto('./?page=world&view=commodities');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  await expect(wti.locator('.candle-ohlc')).toContainText('O ');
  await expect.poll(() => savedDrawings(page, oldIdentity!)).toBe(1);
  await page.getByRole('button', { name: '匯率', exact: true }).click();
  await expect(page.locator('.asset-list-row')).toHaveCount(5);
  await page.locator('.asset-list-row').first().click();
  await expect(page.getByTestId('active-symbol')).toHaveText('USD/TWD');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(page.locator('.indicator-chip')).toHaveCount(0);
  await expect(page.locator('[data-legacy-volume]')).toHaveCount(0);
  await expect.poll(() => savedDrawings(page, new URL(page.url()).searchParams.get('symbol')!)).toBe(0);
  await expect(page.locator('.chart-pe-history')).toHaveCount(0);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
  await page.screenshot({ path: info.outputPath('fx-workbench.png') });
});

test('WTI gallery opens each selected candle timeframe in the full chart', async ({ page }) => {
  await setup(page);
  await page.goto('./?page=world&view=commodities');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  const wti = page.locator('.world-candle-card').filter({ has: page.getByRole('heading', { name: 'WTI 原油', exact: true }) });
  await expect(wti.locator('.candle-ohlc')).toContainText('O ');

  for (const [label, timeframe] of [['週K', '1W'], ['月K', '1M'], ['日K', '1D']] as const) {
    const choice = wti.getByRole('button', { name: label, exact: true });
    await choice.click();
    await expect(choice).toHaveAttribute('aria-pressed', 'true');
    await wti.getByRole('button', { name: /開啟完整圖表/ }).click();

    await expect(page.getByTestId('active-symbol')).toHaveText('WTI');
    await expect(page).toHaveURL(new RegExp(`[?&]tf=${timeframe}(?:&|$)`));
    await expect(page.getByRole('button', { name: `週期 ${timeframe}`, exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');

    await page.goBack();
    await expect(choice).toHaveAttribute('aria-pressed', 'true');
  }
});

test('world lists recheck the published snapshot and retain only a dated verified price on failure', async ({ page }) => {
  await setup(page);
  await page.clock.setFixedTime(new Date('2026-10-24T12:00:00Z'));
  let mode: 'good' | 'mismatch' | 'offline' | 'updated' = 'good';
  await page.route('**/report/research/world-assets.json', route => {
    if (mode === 'offline') return route.fulfill({ status: 503 });
    const index = JSON.parse(researchFixtureBody('world-assets.json').toString());
    if (mode !== 'good') Object.assign(index.series.wti, { asOf: '2026-10-23', latest: 101.25 });
    return route.fulfill({ json: index });
  });
  await page.route('**/report/research/candles/wti.json', route => {
    const file = JSON.parse(researchFixtureBody('candles/wti.json').toString());
    if (mode === 'updated') file.bars.push(['2026-10-23', 100, 102, 99, 101.25, null]);
    return route.fulfill({ json: file });
  });
  await page.goto('./?page=world&view=commodities');
  const wti = page.getByRole('button', { name: /WTI 原油/ });
  const refresh = page.getByRole('button', { name: '重新讀取快照' });
  await expect(wti).toContainText('99.47');
  await expect(wti).toContainText('資料日 2026-10-22');
  await expect(wti).not.toContainText('資料較舊');
  mode = 'mismatch';
  await refresh.click();
  await expect(wti).toContainText('沿用上次報價');
  await expect(wti).toContainText('資料日 2026-10-22');
  await expect(wti).not.toContainText('101.25');
  mode = 'offline';
  await refresh.click();
  await expect(page.getByText('公開快照讀取失敗，沿用上次讀取的快照。')).toBeVisible();
  await expect(wti).toContainText('99.47');
  const nav = page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
  await nav.getByRole('button', { name: '選股', exact: true }).click();
  await expect(page.locator('.site')).toHaveAttribute('data-page', 'screener');
  mode = 'updated';
  await nav.getByRole('button', { name: '市場', exact: true }).click();
  await expect(wti).toContainText('101.25');
  await expect(wti).toContainText('資料日 2026-10-23');
  await expect(wti).not.toContainText('沿用');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  const chart = page.locator('.world-candle-card').first();
  await expect(chart.locator('.candle-ohlc')).toContainText('101.25');
  mode = 'mismatch';
  await refresh.click();
  await expect(chart).toContainText('更新失敗，沿用上次日線');
  await expect(chart.locator('.candle-ohlc')).toContainText('101.25');
  await page.clock.setFixedTime(new Date('2026-11-15T12:00:00Z'));
  await page.route('**/report/research/candles/usdjpy.json', route => route.fulfill({ status: 503 }));
  await page.getByRole('button', { name: '匯率', exact: true }).click();
  await expect(page.getByRole('button', { name: /USD.TWD/ }).first()).toContainText('資料較舊');
  const missing = page.getByRole('button', { name: /USD.JPY/ }).first();
  await expect(missing).toContainText('暫無有效報價');
  await expect(missing.locator('span b').last()).toHaveText('—');
});

test('a missing asset uses the displayed manifest rather than silently fetching another edition', async ({ page }) => {
  await setup(page);
  const index = JSON.parse(researchFixtureBody('world-assets.json').toString());
  const candles = JSON.parse(researchFixtureBody('candles/wti.json').toString());
  const newer = { ...index.series.wti, asOf: '2026-10-23', latest: 101.25 };
  let manifestReads = 0;
  await page.route('**/report/research/world-assets.json', route => {
    const manifest = structuredClone(index);
    manifestReads++;
    if (manifestReads === 2) delete manifest.series.wti;
    else if (manifestReads > 2) manifest.series.wti = newer;
    return route.fulfill({ json: manifest });
  });
  await page.route('**/report/research/candles/wti.json', route => route.fulfill({ json: manifestReads > 2
    ? { ...candles, bars: [...candles.bars, ['2026-10-23', 100, 102, 99, 101.25, null]] } : candles }));
  await page.goto('./?page=world&view=commodities');
  const wti = page.locator('.asset-list-row').first();
  await expect(wti).toContainText('99.47');
  const refresh = page.getByRole('button', { name: '重新讀取快照' });
  await refresh.click();
  await expect(wti).toContainText('沿用上次報價');
  await expect(wti).toContainText('資料日 2026-10-22');
  await expect(wti).not.toContainText('101.25');
  expect(manifestReads).toBe(2);
  await refresh.click();
  await expect(wti).toContainText('101.25');
  await expect(wti).not.toContainText('沿用上次報價');
});

test('visibility refresh rechecks candles even with identical metadata; superseded data cannot roll the chart back', async ({ page }) => {
  await setup(page);
  await page.goto('./?page=world&view=commodities');
  await page.getByRole('button', { name: /連續看全部圖表/ }).click();
  const header = page.locator('.world-candle-card').first().locator('.candle-ohlc');
  await expect(header).toContainText('99.47');
  const candles = JSON.parse(researchFixtureBody('candles/wti.json').toString());
  let markBlocked!: () => void, release!: () => void, markSettled!: () => void;
  const blocked = new Promise<void>(resolve => { markBlocked = resolve; });
  const released = new Promise<void>(resolve => { release = resolve; });
  const settled = new Promise<void>(resolve => { markSettled = resolve; });
  let candleReads = 0;
  await page.route('**/report/research/candles/wti.json', async route => {
    const first = ++candleReads === 1;
    if (first) { markBlocked(); await released; }
    const updated = structuredClone(candles);
    updated.bars.at(-1)[2] = first ? 117.25 : 127.75;
    try { await route.fulfill({ json: updated }); } finally { if (first) markSettled(); }
  });
  await page.getByRole('button', { name: '重新讀取快照' }).click();
  await blocked;
  try {
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await expect(header).toContainText('127.75');
  } finally { release(); }
  await settled;
  await expect(header).toContainText('127.75');
  await expect(header).not.toContainText('117.25');
});

test('permission display is immediately before data health only under 我的, and stock list uses most of the viewport', async ({ page }) => {
  await setup(page);
  for (const route of ['markets', 'world&view=fx', 'themes', 'screener', 'watchlist', 'console', 'chart&symbol=AAPL']) {
    await page.goto(`./?page=${route}`);
    const footer = page.locator('.site-data-footer');
    if (isCompactConsole(page)) {
      // Phones and tablets move the permission display and data health to 我的 › 資料狀態; no page ends with them.
      await expect(footer.getByRole('complementary', { name: '目前儲存權限' })).toHaveCount(0);
      await expect(page.locator('.data-health')).toHaveCount(0);
    } else {
      const notice = page.getByRole('complementary', { name: '目前儲存權限' });
      await expect(notice).toHaveCount(route === 'console' ? 1 : 0);
      if (route === 'console') expect(await notice.evaluate(element => element.nextElementSibling?.classList.contains('data-health'))).toBe(true);
      expect(await footer.evaluate(element => element.lastElementChild?.classList.contains('data-health'))).toBe(true);
    }
    expect(await footer.evaluate(element => element === document.getElementById('main')!.lastElementChild)).toBe(true);
    expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  }
  if (isCompactConsole(page)) {
    await page.goto('./?page=console&view=status');
    await expect(page.getByRole('complementary', { name: '目前儲存權限' })).toHaveCount(1);
    expect(await page.getByRole('complementary', { name: '目前儲存權限' }).evaluate(element => element.nextElementSibling?.classList.contains('data-health'))).toBe(true);
    expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  }
  await page.goto('./?page=screener&group=tw_all');
  const list = page.locator('.screener-list');
  await expect(list).toBeVisible();
  await settleLayout(page);
  const box = (await list.boundingBox())!;
  if (page.viewportSize()!.width < 1100) {
    // The whole page scrolls, including the final card above the dock.
    const dock = (await page.locator('.screener-dock').boundingBox())!;
    expect(await list.evaluate(el => el.scrollHeight - el.clientHeight)).toBe(0);
    await page.locator('#main').evaluate(el => el.scrollTop = el.scrollHeight);
    await settleLayout(page);
    expect(await list.evaluate(el => el.getBoundingClientRect().bottom)).toBeLessThanOrEqual(dock.y + 1);
    await page.locator('#main').evaluate(el => el.scrollTop = 0);
    for (const width of [390, 500]) {
      await page.setViewportSize({ width, height: 844 });
      await settleLayout(page);
      await expect(list.locator('.row-quote .change-pill').first()).toBeVisible();
      const margin = await list.evaluate(element => {
        const edge = element.getBoundingClientRect().right;
        return Math.min(...Array.from(element.querySelectorAll('.row-quote .change-pill'),
          pill => edge - pill.getBoundingClientRect().right));
      });
      expect(margin).toBeGreaterThanOrEqual(9);
      expect(await noOverflow(page)).toBeLessThanOrEqual(1);
    }
  } else {
    // Scrolled to the results, the rows use the screen below the pinned search and filter bar.
    expect(await list.evaluate(el => el.scrollHeight - el.clientHeight)).toBe(0);
    expect(box.height).toBeGreaterThan(page.viewportSize()!.height * .75);
  }
});

test('Chinese heatmap preserves original identities and makes narrow cell names readable', async ({ page }) => {
  await setup(page);
  await page.route('**/my-stock-screener/report/universe.json', route => route.fulfill({ json: universeBody({ usCount: 700, usIndustries: 17 }) }));
  await page.goto('./?page=themes&market=us&v=map');
  await expect(page.locator('.map-cell')).toHaveCount(17);
  const labels = await page.locator('.map-code').allTextContents();
  expect(labels.filter(text => /[\u3400-\u9fff]/.test(text)).length).toBeGreaterThanOrEqual(15);
  await expect(page.locator('.map-cell').filter({ hasText: '半導體' }).first()).toHaveAttribute('aria-label', /Semiconductors/);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
});

async function enablePePane(page: Page) {
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'indicators');
  await page.getByRole('checkbox', { name: '歷史本益比（副圖）' }).check();
  await closePanel(page);
}

test('historical P/E lives only in the native K-line pane; unavailable data has an explicit status', async ({ page }, info) => {
  await mockMarketLogin(page); await setup(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await settleLayout(page);
  const shell = (await page.locator('.app-shell').boundingBox())!;
  const main = (await page.locator('#main').boundingBox())!;
  expect(shell.height).toBeGreaterThanOrEqual(main.height - 2);
  await expect(page.locator('.chart-pe-history')).toHaveCount(0);
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByRole('region', { name: '本益比說明', exact:true })).toBeVisible();
  await expect(page.getByRole('button', { name: '查看下方本益比圖表' })).toHaveCount(0);
  await page.getByTestId('valuation-help-toggle').click();
  await enablePePane(page);
  const chart = page.getByTestId('chart');
  await expect(chart.locator('tr:not(:last-child):has(canvas)').last().locator('canvas').first()).toBeVisible();
  await expect(page.getByTestId('pe-history-pane')).toContainText(/日收盤.*\d{4}\/\d{2}\/\d{2} · \d+\.\d 倍/);
  await chart.screenshot({ path: info.outputPath('pe-history-pane.png') });
  await page.goto('./?page=chart&symbol=ZZZZ&tf=1D');
  await enablePePane(page);
  await expect(page.getByTestId('pe-history-pane-status')).toContainText(/尚無|無法載入/);
  await expect(page.getByTestId('pe-history-pane')).toHaveCount(0);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
});

test('historical P/E crosshair uses the selected candle and restores latest when it leaves', async ({ page, isMobile, browserName }) => {
  await mockMarketLogin(page); await setup(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await enablePePane(page);
  const pe = page.getByTestId('pe-history-pane');
  await expect(pe).toContainText(/\d{4}\/\d{2}\/\d{2} · \d+\.\d 倍/);
  const latest = await pe.textContent();
  const pane = page.getByTestId('chart').locator('tr').first().locator('td').nth(1);
  const box = (await pane.boundingBox())!;
  // Batch 23: a phone inspects while a finger is held, like TradingView.
  const held = isMobile ? await holdChart(page, browserName === 'chromium', { x: box.x + box.width * .46, y: box.y + box.height * .48 }) : undefined;
  if (!isMobile) await page.mouse.move(box.x + box.width * .46, box.y + box.height * .48);
  await expect(pe).not.toHaveText(latest!);
  const selected = (await pe.textContent())!.match(/\d{4}\/\d{2}\/\d{2}/)![0]!;
  expect(selected < latest!.match(/\d{4}\/\d{2}\/\d{2}/)![0]!).toBe(true);
  await expect(page.getByTestId('ohlc-header')).toHaveAttribute('title', new RegExp('^' + selected.replaceAll('/', '[/-]')));
  await expect(page.getByTestId('weekly-pe-basis')).toHaveCount(0);
  if (held) await held.finish();
  else await page.mouse.move(1,1);
  await expect(pe).toHaveText(latest!);
});

test('a currently loss-making stock keeps historical P/E and explicitly says current P/E is inapplicable', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await setup(page);
  const history = JSON.parse(readFileSync(new URL('../../docs/report/financials/AAPL.json', import.meta.url), 'utf8'));
  for (const [key, count] of [['annual', 2], ['quarterly', 8]] as const) {
    for (const field of ['epsDiluted', 'epsBasic']) {
      const values = history[key].values[field] as (number | null)[];
      history[key].values[field] = values.map((value, index) => index >= values.length - count ? -10 : value);
    }
  }
  await page.route('**/my-stock-screener/report/financials/AAPL.json', route => route.fulfill({ json: history }));
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await enablePePane(page);
  const pane = page.getByTestId('pe-history-pane');
  await expect(pane).toContainText('該 K 棒沒有本益比（虧損或沒有已公布的 EPS）');
  // Older positive periods still form a drawn series; the current loss never inherits the last valid multiple.
  await expect(page.getByTestId('chart').locator('tr:not(:last-child):has(canvas)').nth(1)).toBeVisible();
});

test('a company with mostly negative historical quarters shows the loss-specific P/E empty state', async ({ page }) => {
  await mockMarketLogin(page);
  await setup(page);
  const history = JSON.parse(readFileSync(new URL('../../docs/report/financials/AAPL.json', import.meta.url), 'utf8'));
  for (const series of [history.annual, history.quarterly]) for (const field of ['epsDiluted', 'epsBasic']) {
    series.values[field] = series.values[field].map(() => -2);
  }
  await page.route('**/my-stock-screener/report/financials/AAPL.json', route => route.fulfill({ json: history }));
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await enablePePane(page);
  await expect(page.getByTestId('pe-history-pane-status')).toContainText('此 K 線區間沒有可計算的本益比（虧損或沒有已公布的 EPS）');
  await expect(page.getByTestId('pe-history-pane')).toHaveCount(0);
});

test('confirmed Taiwan ETF does not fetch company EPS or promise a stock P/E chart; unknown Taiwan listing keeps missing-data state', async ({ page }) => {
  await mockMarketLogin(page);
  await setup(page);
  const financialSymbols: string[] = [];
  await page.route('**/my-stock-screener/report/financials/*.json', route => {
    financialSymbols.push(decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-1)!));
    return route.fulfill({ status: 404 });
  });

  await page.goto('./?page=chart&symbol=0050.TW&tf=1D');
  const fund = page.getByRole('region', { name: '0050.TW 本益比走勢' });
  await expect(fund).toHaveCount(0);
  await expect(fund.getByRole('button', { name: '重新載入本益比' })).toHaveCount(0);
  // Only the help button follows the quote time, so no separator dot is drawn for it.
  await expect(page.getByTestId('valuation-help-toggle')).toBeVisible();
  // The ETF classification can arrive while the closing quote is still pending.
  await expect(page.getByTestId('live-time')).toHaveText(/\S/);
  expect(await page.locator('.ws-price-meta .ws-meta-item').evaluateAll(items => items.map(item => getComputedStyle(item, '::after').content)
    .slice(-2).filter(content => content.includes('·')))).toEqual([]);
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByRole('region', { name: '本益比說明', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: '本益比說明', exact: true })).toContainText('ETF 持有一籃子資產');
  await expect(page.getByTestId('valuation')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '查看下方本益比圖表' })).toHaveCount(0);
  expect(financialSymbols).not.toContain('0050.TW.json');

  // No entry in the official catalog: even a leading zero is not proof of a fund.
  await page.goto('./?page=chart&symbol=00999.TW&tf=1D');
  const missing = page.getByRole('region', { name: '00999.TW 本益比走勢' });
  await expect(missing).toHaveCount(0);
  await enablePePane(page);
  await expect(page.getByTestId('pe-history-pane-status')).toContainText(/尚無|無法載入/);
  expect(financialSymbols).toContain('00999.TW.json');
});

test('WTI backtest explains invalid amounts and fees before a run', async ({ page }) => {
  await setup(page);
  await page.goto('./?page=world&view=commodities');
  await page.getByRole('button', { name: /WTI 原油/ }).click();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'backtest');
  const panel = page.locator('.backtest-panel');
  const capital = panel.getByLabel('初始資金', { exact: true });
  const fee = panel.getByLabel('手續費基點', { exact: true });
  const run = panel.getByRole('button', { name: '執行回測', exact: true });
  await capital.fill('0');
  await fee.fill('-50');
  await expect(capital).toHaveAccessibleDescription('初始資金至少為 0.01。');
  await expect(fee).toHaveAccessibleDescription('手續費請輸入 0 到 10000 個基點，或留空。');
  await expect(run).toBeDisabled();
  await fee.press('Enter');
  await expect(panel.locator('.backtest-results')).toHaveCount(0);
  await capital.fill('10000');
  await expect(run).toBeDisabled();
  await fee.fill('');
  await expect(run).toBeEnabled();
  await run.click();
  await expect(panel.getByRole('heading', { name: '模擬結果' })).toBeVisible();
});

// CH5 mounts daily OTC volume independently of the other optional panes.
async function expectDailyOtcPanes(panes: Locator, foreign: boolean, pe: boolean) {
  await expect(panes).toHaveCount(2 + Number(foreign) + Number(pe));
  const volume = panes.nth(foreign ? 2 : 1).locator('td:nth-child(2) canvas').first();
  // Confirm the extra pane is actually the volume MA, not an extra empty row.
  await expect.poll(() => volume.evaluate(el => {
    const canvas = el as HTMLCanvasElement;
    const pixels = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
    let count = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (Math.abs(pixels[i]! - 240) <= 3 && Math.abs(pixels[i + 1]! - 179) <= 3 && Math.abs(pixels[i + 2]! - 91) <= 3
          && pixels[i + 3]! > 200 && ++count >= 8) return true;
    }
    return false;
  })).toBe(true);
}

test('historical P/E is opt-in below price and coexists with OTC foreign flow on a shared chart', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '1240.TWO';
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const shard = researchFixtureBody('institutions/TWO.json');
  const storage = index.storage.markets.TWO;
  const [offset, length] = storage.records[symbol];
  const record = JSON.parse(shard.subarray(offset, offset + length).toString()) as unknown[];
  const field = (row: unknown[], name: string) => (storage.shapes[String(row[0])] as string[]).indexOf(name) + 1;
  const rowsAt = field(record, 'rows');
  const example = (record[rowsAt] as unknown[][])[1]!;
  // The stock price fixture ends in October; align published foreign-flow sample dates to it.
  record[rowsAt] = [null, ...dailyBars(symbol).slice(-15).map(bar => {
    const row = structuredClone(example);
    row[field(row, 'date')] = new Date(bar.time * 1000).toISOString().slice(0, 10);
    return row;
  })];
  const body = JSON.stringify(record);
  storage.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body,
  }));
  await page.route(`**/report/financials/${symbol}.json`, route => route.fulfill({ json: {
    version: 1, symbol, market: 'TW', currency: 'TWD', split: { adjusted: false, events: [] },
    annual: { end: ['2022-12-31', '2023-12-31', '2024-12-31', '2025-12-31'], fy: [2022, 2023, 2024, 2025], fq: [null, null, null, null],
      values: { epsDiluted: [9, 10, 11, 12] } },
    quarterly: { end: [], fy: [], fq: [], values: {} },
  } }));
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const candles = page.getByTestId('ohlc-header');
  await expect(candles).toContainText('O ');
  const chart = page.getByTestId('chart');
  // The final table row is the shared time axis, not a price/indicator pane.
  const panes = chart.locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');
  const valuation = page.getByTestId('pe-history-pane');
  await expectDailyOtcPanes(panes, true, false);
  await expect(valuation).toHaveCount(0);
  await openPanel(page, 'indicators');
  const control = page.getByRole('checkbox', { name: '歷史本益比（副圖）' });
  const foreign = page.getByRole('checkbox', { name: '外資買賣超（日線副圖）' });
  await expect(control).not.toBeChecked();
  await control.check();
  await closePanel(page);
  await expect(valuation).toContainText(/日收盤.*\d{4}\/\d{2}\/\d{2} · \d+\.\d+ 倍/);
  await expectDailyOtcPanes(panes, true, true);
  await settleLayout(page);
  const chartBox = (await chart.boundingBox())!;
  const pricePaneBox = (await panes.first().boundingBox())!;
  expect(pricePaneBox.height).toBeGreaterThan(chartBox.height * 0.55);
  expect(await noOverflow(page)).toBeLessThanOrEqual(1);
  const initialViewport = page.viewportSize();
  if (initialViewport && initialViewport.width <= 600) {
    const priceRow = await panes.first().elementHandle();
    const volumeShare = () => panes.evaluateAll(rows => {
      const heights = rows.map(row => row.getBoundingClientRect().height);
      return heights[2]! / heights[0]!;
    });
    const priceShare = () => chart.evaluate(el => (
      (el.querySelector('.tv-lightweight-charts tr')?.getBoundingClientRect().height ?? 0)
      / el.getBoundingClientRect().height
    ));
    await page.setViewportSize({ width: 390, height: 844 });
    await expect.poll(volumeShare).toBeGreaterThan(0.12);
    await page.setViewportSize({ width: 390, height: 664 });
    await expect.poll(volumeShare).toBeLessThan(0.11);
    await expect.poll(priceShare).toBeGreaterThan(0.55);
    await page.setViewportSize({ width: 390, height: 844 });
    await expect.poll(volumeShare).toBeGreaterThan(0.12);
    expect(await panes.first().evaluate((el, original) => el === original, priceRow)).toBe(true);
    await priceRow.dispose();
    await page.setViewportSize(initialViewport);
  }
  await openPanel(page, 'indicators');
  await foreign.uncheck();
  await expectDailyOtcPanes(panes, false, true);
  await expect(valuation).toHaveCount(1);
  await foreign.check();
  await expectDailyOtcPanes(panes, true, true);
  await control.uncheck();
  await closePanel(page);
  await expect(valuation).toHaveCount(0);
  await expectDailyOtcPanes(panes, true, false);
  await expect(candles).toContainText('O ');
  await page.getByRole('button', { name: '週期 1W' }).click();
  await openPanel(page, 'indicators');
  await control.check();
  await closePanel(page);
  await expect(valuation).toContainText(/週收盤.*\d{4}\/\d{2}\/\d{2} 當週 · \d+\.\d+ 倍/);
  await expect(panes).toHaveCount(3); // price with volume, foreign flow, P/E
  await page.getByRole('button', { name: '週期 1M', exact: true }).click();
  await expect(valuation).toContainText(/月收盤.*\d{4}\/\d{2} 當月 · \d+\.\d+ 倍/);
  await expect(panes).toHaveCount(3);
  await page.getByRole('button', { name: '週期 5m', exact: true }).click();
  await expect(valuation).toHaveCount(0);
  await expect(panes).toHaveCount(1);
  await openPanel(page, 'indicators');
  await expect(control).toBeDisabled();
  await closePanel(page);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(valuation).toContainText(/日收盤.*倍/);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  await openPanel(page, 'indicators');
  await expect(control).not.toBeChecked();
  await expect(valuation).toHaveCount(0);
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  await expect(valuation).toContainText(/日收盤.*倍/);
  await page.reload();
  await expect(valuation).toContainText(/日收盤.*倍/);
  await openPanel(page, 'indicators');
  await expect(control).toBeChecked();
});

test('daily P/E stays one line across no-trade days and breaks only where TTM EPS is a loss', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2330.TW';
  const daily = yahooChart(symbol, '1d');
  const data = daily.chart.result[0]!;
  const volumes = data.indicators.quote[0]!.volume;
  const fridays = data.timestamp.flatMap((time, index) => new Date(time * 1000).getUTCDay() === 5 ? [index] : []);
  // Zero-volume Fridays are not closes, but they must not break the daily P/E line.
  const gaps = fridays.filter((_, i) => i < fridays.length - 25 ? i % 3 === 0 : (fridays.length - i) % 5 === 0);
  gaps.forEach(index => { volumes[index] = 0; });
  expect(gaps.length).toBeGreaterThan(24);
  await page.route('**/functions/v1/market-chart**', route => {
    const query = new URL(route.request().url()).searchParams;
    return query.get('symbol') === symbol && query.get('interval') === '1d'
      ? route.fulfill({ json: daily }) : route.fallback();
  });
  await page.route(`**/report/financials/${symbol}.json`, route => route.fulfill({ json: {
    version: 1, symbol, market: 'TW', currency: 'TWD', split: { adjusted: false, events: [] },
    annual: { end: ['2021-12-31', '2022-12-31', '2023-12-31', '2024-12-31', '2025-12-31'],
      fy: [2021, 2022, 2023, 2024, 2025], fq: [null, null, null, null, null], values: { epsDiluted: [100, 100, 100, 100, 100] } },
    // TTM: positive until 2026Q1 is published (05-15), a loss until 2026Q2 is published (08-29), positive again after.
    quarterly: { end: ['2024-12-31', '2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31', '2026-03-31', '2026-06-30'],
      fy: [2024, 2025, 2025, 2025, 2025, 2026, 2026], fq: [4, 1, 2, 3, 4, 1, 2], values: { epsDiluted: [30, 30, 30, 30, 30, -200, 200] } },
  } }));
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'indicators');
  await page.getByRole('checkbox', { name: '歷史本益比（副圖）' }).check();
  await closePanel(page);
  await expect(page.getByTestId('pe-history-pane')).toContainText(/日收盤.*倍/);
  const canvas = page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)').last().locator('td:nth-child(2) canvas').first();
  // Inspect the rendered series, not just the DOM readout. Ignore the watermark
  // at the upper left. The visible range holds exactly two strokes: before and
  // after the loss stretch, with no extra breaks at the zero-volume Fridays.
  const strokes = () => canvas.evaluate((el, [r, g, b]) => {
    const c = el as HTMLCanvasElement;
    const scale = c.width / c.getBoundingClientRect().width;
    const pixels = c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data;
    const runs: { first: number; last: number }[] = [];
    for (let x = 0; x < c.width; x++) {
      let lit = false;
      for (let y = 0; y < c.height; y++) {
        if (x < 205 * scale && y < 37 * scale) continue;
        const n = (y * c.width + x) * 4;
        if (Math.abs(pixels[n]! - r) <= 3 && Math.abs(pixels[n + 1]! - g) <= 3 && Math.abs(pixels[n + 2]! - b) <= 3 && pixels[n + 3]! > 200) { lit = true; break; }
      }
      if (lit) {
        const prior = runs.at(-1);
        // Anti-aliasing can leave a 1-2px column without an exact-colour pixel on a
        // sloped line; a real break spans at least one candle (about 6px).
        if (prior && (x - prior.last - 1) / scale <= 3) prior.last = x;
        else runs.push({ first: x, last: x });
      }
    }
    // CSS-pixel [first, last] of each stroke wider than an isolated 4px marker.
    return runs.filter(r => (r.last - r.first) / scale > 7).map(r => [Math.round(r.first / scale), Math.round(r.last / scale)]);
  }, peHistory);
  await expect.poll(strokes).toHaveLength(2);
  const [before, after] = await strokes();
  expect(after![0]! - before![1]!).toBeGreaterThan(7);
});

for (const width of [375, 390]) {
test('combined pane height is stable in both orders at ' + width, async ({ page }) => {
  await page.setViewportSize({ width, height: 844 });
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2745.TWO';
  const fixture = '1240.TWO';
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const shard = researchFixtureBody('institutions/TWO.json');
  const storage = index.storage.markets.TWO;
  const [offset, length] = storage.records[fixture];
  const record = JSON.parse(shard.subarray(offset, offset + length).toString()) as unknown[];
  const field = (row: unknown[], name: string) => (storage.shapes[String(row[0])] as string[]).indexOf(name) + 1;
  record[field(record, 'symbol')] = symbol;
  const rowsAt = field(record, 'rows');
  const example = (record[rowsAt] as unknown[][])[1]!;
  // The stock price fixture ends in October; align published foreign-flow sample dates to it.
  record[rowsAt] = [null, ...dailyBars(symbol).slice(-15).map(bar => {
    const row = structuredClone(example);
    row[field(row, 'date')] = new Date(bar.time * 1000).toISOString().slice(0, 10);
    return row;
  })];
  const body = JSON.stringify(record);
  storage.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body,
  }));
  let release!: () => void;
  const blocked = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await page.route(`**/report/financials/${symbol}.json`, async route => {
    requests++;
    await blocked;
    await route.fulfill({ json: {
    version: 1, symbol, market: 'TW', currency: 'TWD', split: { adjusted: false, events: [] },
    annual: { end: ['2022-12-31', '2023-12-31', '2024-12-31', '2025-12-31'], fy: [2022, 2023, 2024, 2025], fq: [null, null, null, null],
      values: { epsDiluted: [9, 10, 11, 12] } },
    quarterly: { end: [], fy: [], fq: [], values: {} },
  } });
  });

  const dates = dailyBars(symbol).slice(-4).map(b => new Date(b.time * 1000).toISOString().slice(0, 10));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, axes: { foreignShares: dates }, sources: { tpex: { status: 'ok' }, tpexShares: { status: 'ok' } },
    stocks: { [symbol]: { foreign: { pct: 18.23, asOf: dates[3] },
      foreignShares: { count: 1040103000, asOf: dates[3], series: [1000000000, 1010000000, 1030000000, 1040103000] } } },
  } }));
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const chart = page.getByTestId('chart');
  const panes = chart.locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const pePanel = page.getByTestId('pe-history-pane');
  const pricePane = panes.first().locator('td:nth-child(2)');
  async function set(name: string, checked: boolean) {
    await openPanel(page, 'indicators');
    await page.getByRole('checkbox', { name }).setChecked(checked);
    await closePanel(page);
  }
  const pe = '歷史本益比（副圖）', foreign = '外資買賣超（日線副圖）';
  async function snap(label: string, hasForeign: boolean, hasPe: boolean) {
    await expectDailyOtcPanes(panes, hasForeign, hasPe);
    await settleLayout(page);
    const [price, whole, space] = await Promise.all([pricePane.boundingBox(), chart.boundingBox(),
      chart.evaluate(el => getComputedStyle(el.closest('.chart-page-layout')!).getPropertyValue('--foreign-pane-space'))]);
    const result = { priceY: price?.y, priceH: price?.height, chartH: whole?.height, space };
    console.log(width, label, JSON.stringify(result));
    return result;
  }
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const initial = await snap('foreign only', true, false);
  await set(pe, true);
  await expect.poll(() => requests).toBeGreaterThan(0);
  await snap('foreign, PE pending', true, false);
  release();
  await expect(pePanel).toContainText(/日收盤.*倍/);
  const foreignFirst = await snap('both foreign first', true, true);
  await flow.getByRole('button', {name: /外資明細/}).click();
  const ownership = flow.getByRole('button', { name: '總持股趨勢' });
  await expect(ownership).toHaveAttribute('aria-pressed', 'true');
  await expect(flow.getByLabel('外資及陸資總持股（張）')).toContainText('1,040,103 張');
  await snap('both with trend', true, true);
  await flow.getByRole('button', {name: /外資明細/}).click();
  await set(pe, false);
  const restored = await snap('foreign only restored', true, false);
  await set(foreign, false);
  await snap('neither', false, false);
  await set(pe, true);
  await expect(pePanel).toContainText(/日收盤.*倍/);
  await snap('PE only', false, true);
  await set(foreign, true);
  const peFirst = await snap('both PE first', true, true);
  expect(Math.abs((foreignFirst.priceH ?? 0) - (peFirst.priceH ?? 0))).toBeLessThanOrEqual(1);
  expect(Math.abs((initial.priceH ?? 0) - (restored.priceH ?? 0))).toBeLessThanOrEqual(1);
});
}

test('temporary directory failure never classifies a fund as a company and retries on return', async ({ page }) => {
  await mockMarketLogin(page);
  await setup(page);
  // Exercise an actual Taipei trading morning even when CI runs on a weekend.
  await page.clock.setFixedTime(new Date('2026-12-24T01:20:00Z'));
  let offline = true;
  const attempts: boolean[] = [];
  await page.route('**/symbols/taiwan.json', route => {
    attempts.push(offline);
    return offline ? route.fulfill({ status: 503 }) : route.fallback();
  });
  await page.goto('./?page=chart&symbol=0050.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect.poll(() => attempts.includes(true)).toBe(true);
  const fund = page.getByRole('region', { name: '0050.TW 本益比走勢' });
  await expect(fund).toHaveCount(0);
  await searchSymbol(page, 'AAPL');
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  let releaseQuote!: () => void;
  const holdQuote = new Promise<void>(resolve => { releaseQuote = resolve; });
  await page.route('**/functions/v1/market-chart?quotes=0050.TW', async route => {
    await holdQuote;
    await route.fallback();
  });
  offline = false;
  await searchSymbol(page, '0050.TW');
  await expect(page.getByTestId('active-symbol')).toHaveText('0050.TW');
  await expect(fund).toHaveCount(0);
  const help = page.getByTestId('valuation-help-toggle');
  const panel = page.getByRole('region', { name: '本益比說明', exact: true });
  // The ETF classification and the price load independently. A late price moves
  // the phone trigger horizontally. Click before the update, then prove the open
  // panel stays open after the actual price has replaced the loading label.
  try {
    await expect(page.getByText('報價載入中…', { exact: true })).toBeVisible();
    await help.click();
    await expect(panel).toContainText('ETF 持有一籃子資產');
  } finally { releaseQuote(); }
  await expect(page.getByTestId('header-quote').locator('b')).toHaveText('613.61');
  await expect(help).toHaveAttribute('aria-expanded', 'true');
  await expect(panel).toContainText('ETF 持有一籃子資產');
  expect(attempts).toContain(false);
});

test('date measurement shows Chinese duration on the plot and in drawing details', async ({ page }, info) => {
  await mockMarketLogin(page);
  await setup(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await chooseDrawingTool(page, '日期區間');
  const box = (await page.getByTestId('chart').locator('canvas').first().boundingBox())!;
  for (const [fractionX, fractionY] of [[0.3, 0.3], [0.65, 0.55]]) {
    const x = box.x + box.width * fractionX, y = box.y + box.height * fractionY;
    await page.mouse.move(x - 6, y - 6);
    await page.mouse.down();
    await page.mouse.move(x, y, { steps: 5 });
    await page.mouse.up();
  }
  await expect(page.getByRole('toolbar', { name: '所選畫線操作' })).toBeVisible();
  await openPanel(page, 'drawings');
  const measurement = page.getByLabel('測量資訊');
  await expect(measurement).toContainText(/根 K 棒 · 經過時間 [＋+−]?\d+ 天/);
  await expect(measurement).not.toContainText('.0 根 K 棒');
  await measurement.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('measurement.png') });
});
