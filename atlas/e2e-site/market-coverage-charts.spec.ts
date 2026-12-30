import { createHash } from 'node:crypto';
import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { buildReport, dailyBars, mockSite, yahooChart } from './mocks';
import { accessEnvelope, installLineAccount, mockDeviceAccount, mockEmptyCloudDrawings, mockMarketLogin } from './account-fixture';
import { formatMarketVolume } from '../src/ui/format';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';

test('world index archive restores guest period returns without replacing the daily report quote', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-12-04T07:00:00Z'));
  const report = buildReport(1);
  const indices = report.worldIndices as Array<Record<string, unknown>>;
  report.worldIndices = [
    { ...indices.find(index => index.symbol === '^N225'), close: 112, changePct: 2.65, asOf: '2026-12-03' },
    indices.find(index => index.symbol === '^FTSE')!,
  ];
  const requested = await mockSite(page, { report, failingSymbols: ['^FTSE'] });
  const csv = 'Date,Open,High,Low,Close,Volume\n';
  const files = {
    2025: csv + '2025-12-30,100,101,98,100,\n',
    2026: csv + '2026-11-02,103,106,102,104,\n2026-11-25,109,111,108,110,\n2026-12-02,109,111,108,110,\n',
  };
  const archivePaths: string[] = [];
  const root = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  await page.route(root + '**', route => {
    const path = route.request().url().slice(root.length);
    archivePaths.push(path);
    if (path === 'index/global/%255EN225.json') return route.fulfill({ json: archiveIndexFixture('^N225', files, 'global') });
    if (path === 'global/%5EN225/2025.csv') return route.fulfill({ contentType: 'text/csv', body: files[2025] });
    if (path === 'global/%5EN225/2026.csv') return route.fulfill({ contentType: 'text/csv', body: files[2026] });
    return route.fallback();
  });
  await page.goto('./?page=world&view=indices');
  const n225 = page.getByRole('row', { name: /日經225/ });
  await expect(n225.getByRole('rowheader')).toContainText('週月年報酬算到 2026-12-02');
  await expect(n225.getByRole('rowheader').locator('time')).toHaveAttribute('datetime', '2026-12-02');
  await expect(n225.locator('.world-chart-link')).toHaveAttribute('title', /日報 2026-12-03.*道氏波段.*30、5 根日 K.*756 根/);
  await expect(n225.locator('td').first().getByText('日報 2026-12-03')).toBeVisible();
  const table = page.getByRole('region', { name: '世界指數表現' });
  await expect(table.getByRole('columnheader', { name: '收盤快照' })).toBeVisible();
  await expect(table.getByRole('columnheader', { name: '1日快照' })).toBeVisible();
  await expect(table.getByText(/不是即時報價/)).toBeVisible();
  await expect(n225.locator('td').nth(1).getByText('日報 2026-12-03')).toHaveCount(0);
  await expect(n225.locator('td')).toHaveText([/112\.00\s*日報 2026-12-03$/, '+2.65%', /0.00%\s*至 12\/02/, /\+5.77%\s*至 12\/02/, /\+10.00%\s*至 12\/02/, /./]);
  await expect(page.getByRole('row', { name: /英國富時100/ })).toContainText('暫無資料');
  const legend = page.getByRole('list', { name: '圖例（點選顯示或隱藏）' });
  const n225Toggle = legend.getByRole('button', { name: '日經225', exact: true });
  const missing = legend.getByRole('button', { name: '英國富時100', exact: true });
  await expect(n225Toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(n225Toggle).toHaveAccessibleDescription('+10.0%');
  const range = n225Toggle.locator('..').locator('.world-legend-range');
  await expect(range).toHaveAttribute('data-start', '2025-12-30');
  await expect(range).toHaveAttribute('data-through', '2026-12-02');
  await expect(missing).toBeDisabled();
  await expect(missing).toContainText('暫無資料');
  await expect(missing).toHaveAccessibleDescription('暫無資料');
  await n225Toggle.click();
  await expect(n225Toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(n225Toggle).toBeEnabled();
  await expect(n225Toggle).toContainText('已隱藏');
  await expect(n225Toggle).toHaveAccessibleDescription('已隱藏');
  await n225Toggle.click();
  await expect(n225Toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(n225Toggle).toHaveAccessibleDescription('+10.0%');
  await expect(page).toHaveURL(/\?page=world&view=indices$/);
  expect(archivePaths.filter(path => path.includes('N225')).sort()).toEqual(['global/%5EN225/2025.csv', 'global/%5EN225/2026.csv', 'index/global/%255EN225.json']);
  expect(requested).not.toContain('^N225');
  if (info.project.name === 'mobile-chromium') {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await expect(n225.locator('td').first()).toContainText('日報 2026-12-03');
    await table.evaluate(node => node.scrollIntoView({ block: 'start', behavior: 'instant' }));
    const png = await page.screenshot({ path: info.outputPath('world-layout-b44-indices-390.png'), scale: 'css', animations: 'disabled' });
    if (process.env.CI) {
      const encoded = png.toString('base64');
      console.log('B44G2:world-layout-b44-indices-390:sha256=' + createHash('sha256').update(png).digest('hex'));
      for (let offset = 0; offset < encoded.length; offset += 2048)
        console.log('B44G2:world-layout-b44-indices-390:' + offset + ':' + encoded.slice(offset, offset + 2048));
    }
    await info.attach('group2-global-indices-390.png', { body: png, contentType: 'image/png' });
  }
});


test('world index uses a newer archived close and one-day return with the actual trading date', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-12T07:00:00Z'));
  const report = buildReport(1);
  const indices = report.worldIndices as Array<Record<string, unknown>>;
  report.worldIndices = [
    { ...indices.find(index => index.symbol === '^N225'), close: 100, changePct: -1, asOf: '2026-12-10' },
  ];
  const requested = await mockSite(page, { report });
  const files = {
    2026: 'Date,Open,High,Low,Close,Volume\n2026-12-04,99,101,98,100,\n2026-12-10,99,101,98,100,\n2026-12-11,101,106,100,105,\n',
  };
  const root = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  await page.route(root + 'index/global/%255EN225.json',
    route => route.fulfill({ json: archiveIndexFixture('^N225', files, 'global') }));
  let release!: () => void;
  const pause = new Promise<void>(resolve => { release = resolve; });
  await page.route(root + 'global/%5EN225/2026.csv', async route => {
    await pause;
    return route.fulfill({ contentType: 'text/csv', body: files[2026] });
  });
  await page.goto('./?page=world&view=indices');
  try {
    await expect(page.getByText('正在核對各指數日 K…')).toBeVisible();
    await expect(page.getByRole('row', { name: /日經225/ })).toHaveCount(0);
  } finally { release(); }
  const n225 = page.getByRole('row', { name: /日經225/ });
  await expect(n225.getByRole('rowheader')).not.toContainText(/資料至|週月年報酬算到/);
  await expect(n225.locator('td').nth(0)).toHaveText(/105\.00\s*日 K 2026-12-11$/);
  await expect(n225.locator('td').nth(1)).toHaveText('+5.00%');
  await expect(n225.locator('td').nth(2)).toHaveText('+5.00%');
  expect(requested).not.toContain('^N225');
});

test('world index rows have native chart links and preserve comparison navigation', async ({ page, context }, info) => {
  await mockSite(page, { report: buildReport(1) });
  await page.goto('./?page=world&view=indices');
  const table = page.getByRole('region', { name: '世界指數表現' }).getByRole('table');
  await table.getByRole('button', { name: '指數', exact: true }).click();
  const row = table.getByRole('row', { name: /日經225/ });
  const link = row.getByRole('link', { name: '日經225，開啟圖表' });
  const href = await link.getAttribute('href');
  expect(href).not.toBeNull();
  expect(new URL(href!, page.url()).searchParams.get('symbol')).toBe('^N225');
  const isNikkeiChart = (url: URL) => url.searchParams.get('page') === 'chart' && url.searchParams.get('symbol') === '^N225' && url.searchParams.get('tf') === '1D';
  if (info.project.name === 'desktop-chromium') {
    // Intercept only this new tab's chart document, not the original World page/data.
    await context.route(url => url.searchParams.get('page') === 'chart' && url.searchParams.get('symbol') === '^N225',
      route => route.fulfill({ contentType: 'text/html', body: '<title>chart destination</title>' }));
    // Ctrl+click opens a native sibling tab. Chromium can commit its URL without
    // Playwright finishing page initialization, which also omits it from context.pages().
    const cdp = await context.newCDPSession(page);
    const { targetInfo: worldTab } = await cdp.send('Target.getTargetInfo');
    const { targetInfos: beforeClick } = await cdp.send('Target.getTargets');
    const existingTargets = new Set(beforeClick.map(target => target.targetId));
    // Click a price cell, not just the name: the entire row used to hijack Ctrl+click.
    await settleLayout(page);
    // The row's stretched chart link covers the price cell. Click that link at the cell's
    // offset: Playwright waits for it to be stable and to receive the pointer, and an offset
    // within the link survives the table moving after measurement (absolute page
    // coordinates did not, so the click could miss and no tab opened). Measure both boxes in
    // one step: if the page moved between two reads, the offset would point outside the row.
    const price = row.locator('td').first();
    await price.scrollIntoViewIfNeeded();
    const position = await link.evaluate(element => {
      const box = element.getBoundingClientRect(), cell = element.closest('tr')!.querySelector('td')!.getBoundingClientRect();
      return { x: cell.x + cell.width / 2 - box.x, y: cell.y + cell.height / 2 - box.y };
    });
    let chartTargetId: string | null = null;
    await Promise.all([
      link.click({ modifiers: ['Control'], position }),
      expect.poll(async () => {
        const { targetInfos } = await cdp.send('Target.getTargets');
        chartTargetId = targetInfos.find(target =>
          target.type === 'page' && !target.subtype && target.browserContextId === worldTab.browserContextId &&
          !existingTargets.has(target.targetId) && target.url && isNikkeiChart(new URL(target.url)))?.targetId ?? null;
        return chartTargetId;
      }, { timeout: 30_000, message: 'Ctrl-clicking the index price opens a new daily chart tab' }).not.toBeNull(),
    ]);
    expect(chartTargetId).not.toBe(worldTab.targetId);
    const closed = await cdp.send('Target.closeTarget', { targetId: chartTargetId! });
    expect(closed.success).toBe(true);
    await cdp.detach();
    await expect(page).toHaveURL(/page=world&view=indices$/);
    await expect(table.getByRole('columnheader', { name: '指數' })).toHaveAttribute('aria-sort', 'ascending');
  } else {
    const price = row.locator('td').first();
    await price.scrollIntoViewIfNeeded();
    const cell = await price.boundingBox();
    expect(cell).not.toBeNull();
    await page.touchscreen.tap(cell!.x + cell!.width / 2, cell!.y + cell!.height / 2);
    await expect(page).toHaveURL(isNikkeiChart);
    await page.goBack();
    await expect(table).toBeVisible();
  }
  await link.focus();
  await link.press('Enter');
  await expect(page).toHaveURL(isNikkeiChart);
  await page.goBack();
  await expect(table).toBeVisible();
});


test('screener chart review follows filters and search, returns to the same rows and scrolls all sixty charts', async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockSite(page, { report: buildReport(60) });
  await page.goto('./?page=screener&group=tw_all&f=vol:5800000');
  await expect(page.locator('.screener-row')).toHaveCount(3);
  await page.getByLabel('排序', { exact: true }).selectOption('gain');
  const expected = await page.locator('.screener-row .row-id > small').allTextContents();
  const charts = page.getByRole('region', { name: '連續股票圖表' });
  const toggle = page.locator('.screener-chart-toggle');
  // Phone and tablet dock the toggle above the tab bar with the shorter label.
  await expect(toggle).toHaveText(page.viewportSize()!.width < 1100 ? '連續看圖 · 3 檔' : '連續看全部股票圖表（3 檔）');
  await toggle.click();
  await expect(charts.locator('.stock-chart-name h3')).toHaveText(expected);
  const first = charts.locator('.stock-chart-card').first();
  await first.scrollIntoViewIfNeeded();
  await expect(first.locator('.mini-chart')).toHaveAttribute('data-status', 'ready');
  await expect(first.locator('.stock-chart-date')).toContainText('近 6 個月');
  const periods = charts.getByRole('group', { name: '連續看圖期間' });
  const count = first.getByLabel('顯示 K 線根數');
  await expect(periods.getByRole('button', { name: '6 個月' })).toHaveAttribute('aria-pressed', 'true');
  await expect(count).toHaveText(/^[1-9][0-9]+$/);
  const wide = Number(await count.textContent());
  await periods.getByRole('button', { name: '1 個月' }).click();
  await expect(charts.locator('.stock-chart-date')).toHaveText(Array.from({ length: 3 }, () => /近 1 個月/));
  await expect.poll(async () => Number(await count.textContent())).toBeLessThan(wide);
  await expect(first.locator('.mini-chart')).toHaveAttribute('data-status', 'ready');
  await periods.getByRole('button', { name: '3 個月' }).click();
  await expect(charts.locator('.stock-chart-date')).toHaveText(Array.from({ length: 3 }, () => /近 3 個月/));
  await periods.getByRole('button', { name: '6 個月' }).click();
  await expect(count).toHaveText(String(wide));
  await expect(first.locator('.stock-chart-date')).toContainText('SMA 20');
  await expect(first.getByText('日 K · 成交量', { exact: true })).toBeVisible();
  const search = page.getByRole('searchbox', { name: '在群組內篩選' });
  await search.fill(expected[0]!);
  await expect(charts.locator('.stock-chart-card')).toHaveCount(1);
  await search.fill('');
  await toggle.click();
  await expect(page.locator('.screener-row .row-id > small')).toHaveText(expected);
  expect(new URL(page.url()).searchParams.get('f')).toBe('vol:5800000');
  await page.getByRole('button', { name: /移除條件：20 日均量/ }).click();
  await toggle.click();
  await expect(charts.locator('.stock-chart-card')).toHaveCount(20);
  for (const count of [40, 60]) {
    await charts.getByRole('button', { name: /繼續載入圖表/ }).scrollIntoViewIfNeeded();
    await expect(charts.locator('.stock-chart-card')).toHaveCount(count);
  }
  const last = charts.locator('.stock-chart-card').last();
  await last.scrollIntoViewIfNeeded();
  await expect(last.locator('.mini-chart')).toHaveAttribute('data-status', 'ready');
  await expect(first.locator('.mini-chart')).toHaveCount(0);
  expect(await charts.locator('.mini-chart').count()).toBeLessThan(10);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: info.outputPath('screener-chart-review.png') });
  await last.getByRole('button', { name: '開啟個股', exact: true }).click();
  await expect(page.getByTestId('active-symbol')).toBeVisible();
});

test('a stock MA reset uses display-only EMA20 in the screener chart even with an older report SMA', async ({ page }) => {
  const report = buildReport(2);
  const [reset, unchanged] = (report.groups as Array<{ key: string; items: Array<{ symbol: string; name: string }> }>)
    .find(group => group.key === 'tw_all')!.items;
  await mockSite(page, { report });
  await installLineAccount(page);
  await mockEmptyCloudDrawings(page);
  await page.route('**/functions/v1/user-settings', route => {
    const action = route.request().postDataJSON().action;
    if (action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    const data = action === 'stocks.list' ? [{
      id: 1, ticker: reset!.symbol, group_id: 'ungrouped', ma1: 0, ma2: 0, ma3: 0, ma4: 0, timeframe_mas: { resetDaily: true },
    }] : [];
    return route.fulfill({ json: { ok: true, data } });
  });
  await page.goto('./?page=screener&group=tw_all');
  await page.locator('.screener-chart-toggle').click();
  const resetCard = page.getByRole('article', { name: `${reset!.name} ${reset!.symbol} 圖表`, exact: true });
  const unchangedCard = page.getByRole('article', { name: `${unchanged!.name} ${unchanged!.symbol} 圖表`, exact: true });
  await expect(resetCard.locator('.stock-chart-date')).toContainText('EMA 20（預設）');
  await expect(unchangedCard.locator('.stock-chart-date')).toContainText('SMA 20');
});

test('published whole-market RS leads comparison and stays independent of comparison controls', async ({ page }, info) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page, { universe: { fields: ['symbol', 'rsRank', 'asOf'], markets: {
    TW: { scope: 'full', benchmark: '^TWII', asOf: '2026-10-29', rows: [['2330.TW', 87, '2026-10-29']] },
  } } });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await page.getByTestId('stock-tab-research').click();
  const panel = page.getByRole('region', { name: '個股與大盤強弱比較' });
  const rs = panel.getByTestId('stock-rs');
  await expect(rs.locator('b')).toHaveText('87');
  await expect(rs).toContainText('台股全市場');
  const rankedDay = rs.locator('time[datetime="2026-10-29"]');
  await expect(rankedDay).toHaveText('2026/10/29');
  await expect(rankedDay).toHaveCSS('white-space', 'nowrap');
  await settleLayout(page);
  const rsBox = (await rs.boundingBox())!;
  expect(rsBox.y + rsBox.height).toBeLessThanOrEqual((await panel.locator('.analysis-controls').boundingBox())!.y);
  await panel.getByLabel('比較基準', { exact: true }).selectOption('^TWOII');
  await panel.getByLabel('相對強弱期間').selectOption('21');
  await expect(panel.getByTestId('relative-strength-result')).toContainText('^TWOII');
  await expect(rs.locator('b')).toHaveText('87');
  await expect(rs).toContainText('加權指數');
  await page.screenshot({ path: info.outputPath('relative-strength-rank.png') });
});

test('unavailable whole-market RS is explicit while the original comparison still works', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  await page.route('**/report/universe.json', route => route.fulfill({ status: 404 }));
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await page.getByTestId('stock-tab-research').click();
  await expect(page.getByTestId('stock-rs')).toContainText('全市場 RS 尚無可用資料');
  await expect(page.getByTestId('stock-rs').locator('b')).toHaveText('—');
  await expect(page.getByTestId('relative-strength-result')).toContainText('大盤');
  await page.getByTestId('stock-tab-chart').click();
  await expect(page.getByTestId('chart')).toBeVisible();
});

test('US and TW theme candles show actual daily and aggregated weekly volume in market units', async ({ page }, info) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockSite(page);
  for (const market of ['us', 'tw']) {
    const suffix = market === 'tw' ? '-tw' : '';
    const report = JSON.parse(readFileSync(new URL(`../src/report/fixtures/themes${suffix}.sample.json`, import.meta.url), 'utf8')) as { themes: { key: string }[] };
    await page.route(`**/report/themes${suffix}.json`, route => route.fulfill({ json: report }));
    await page.goto(`./?page=themes&market=${market}&theme=${report.themes[0]!.key}`);
    const sheet = page.getByRole('dialog', { name: /題材詳情/ });
    const symbol = await sheet.getByLabel('題材K線標的').inputValue();
    const chart = sheet.locator('.drawable-candles');
    await expect(chart).toHaveAttribute('data-show-volume', 'true');
    const volume = chart.getByTestId('research-volume-value');
    await expect(volume).toContainText(formatMarketVolume(dailyBars(symbol).at(-1)!.volume, symbol));
    await expect(volume).toContainText(market === 'tw' ? '張' : '股');
    await chart.getByRole('button', { name: '週K', exact: true }).click();
    const weekly = dailyBars(symbol).filter(bar => bar.time >= Date.parse('2026-10-05T00:00:00Z') / 1000).reduce((sum, bar) => sum + bar.volume, 0);
    await expect(volume).toContainText(formatMarketVolume(weekly, symbol));
    await chart.scrollIntoViewIfNeeded();
    await chart.screenshot({ path: info.outputPath(`theme-${market}-volume.png`) });
    expect(await sheet.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  }
});

test('single-MA market cards and report summaries show the actual side of MA24', async ({ page }) => {
  const report = buildReport(1);
  const cases = [['jp', 96.8, '在下方'], ['kr', 101.5, '在上方'], ['eu', 100, '持平']] as const;
  for (const [key, close] of cases) {
    const market = (report.markets as { key: string; indices: { name: string }[]; lineText: string }[]).find(x => x.key === key)!;
    const index = market.indices[0]!;
    Object.assign(index, { asOf: '2026-12-10', close, maList: [24], maValues: { 24: 100 }, score: 0, scoreMax: 1, scoreLabel: '多空不明' });
    market.lineText = `🔻 ${index.name}\n   ├ 均線: 多空不明 (0/1MA - 24)\n   └  空頭趨勢中的空頭走勢`;
  }
  await mockSite(page, { report });
  for (const [key, , direction] of cases) {
    await page.goto(`./?page=markets&market=${key}`);
    await expect(page.locator('.index-score').first()).toHaveText('均線 MA24：' + direction);
    await expect(page.locator('.line-card')).toContainText('均線 MA24');
    const caption = page.locator('.line-card').getByText('2026/12/10 報告', { exact: true });
    await expect(caption).toBeVisible();
    if (key === 'eu') await expect(caption).toHaveAttribute('title', '未登入時，指數卡片顯示已發布的日 K 封存或日報收盤；有行情權限時可顯示較新的報價。資料日見各卡片。本報告涵蓋的指數資料日：2026/12/10、2026/10/08。');
    await expect(page.locator('.line-card')).toContainText(direction);
    await expect(page.locator('.line-card')).not.toContainText('多空不明');
  }
});

test('batch 13 global indices preserve the section title, sticky name and announced ordering on a 600px viewport', async ({ page }) => {
  await page.setViewportSize({ width: 600, height: 900 });
  await mockSite(page, { report: buildReport(1) });
  await page.goto('./?page=world&view=indices');
  await expect(page.getByRole('heading', { name: '市場 · 全球', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: '世界指數', level: 2 })).toBeVisible();
  const table = page.getByRole('region', { name: '世界指數表現' });
  await expect(table.getByRole('status').filter({ hasText: '預設今年報酬由高到低' })).toBeVisible();
  await expect(table.getByText('可左右滑動查看全部欄位，指數名稱固定在左側。')).toBeVisible();
  const scroller = table.getByRole('region', { name: '世界指數比較表，可左右捲動' });
  const cell = scroller.locator('tbody th[scope=row]').first();
  await expect(cell).toBeVisible();
  expect(await cell.evaluate(node => getComputedStyle(node).position)).toBe("sticky");
  await table.getByRole('button', { name: '指數', exact: true }).click();
  await expect(table.getByRole('status').filter({ hasText: '目前依 指數排序（升序）' })).toBeVisible();
  await expect(table.getByRole('columnheader', { name: '指數' })).toHaveAttribute('aria-sort', 'ascending');
  expect(await scroller.evaluate(node => node.scrollWidth > node.clientWidth)).toBe(true);
  const before = await cell.evaluate(node => node.getBoundingClientRect().x);
  await scroller.evaluate(node => { node.scrollLeft = node.scrollWidth; });
  expect(Math.abs(await cell.evaluate(node => node.getBoundingClientRect().x) - before)).toBeLessThan(2);
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(page.getByRole('heading', { name: '市場 · 全球', level: 1 })).toBeVisible();
  await expect(page.locator('h1')).toHaveCount(1);
});


test('world daily moves use the matching archived precision rather than the rounded report zeros', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-15T07:00:00Z'));
  const report = buildReport(1);
  const a = { symbol: '^STOXX50E', name: '歐洲斯托克 50', close: 6075.15 };
  const b = { symbol: '^BSESN', name: '印度 SENSEX', close: 84602.55 };
  report.worldIndices = [a, b].map(x => ({ ...x, changePct: 0, asOf: '2026-12-14' }));
  await mockSite(page, { report, failingSymbols: [a.symbol, b.symbol] });
  const root = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  const header = 'Date,Open,High,Low,Close,Volume\n';
  const history: Record<string, { 2026: string }> = {
    STOXX50E: { 2026: header + '2026-12-11,6076.7700,6076.7700,5956.3200,6075.4300,\n2026-12-14,6076.9600,6109.4199,6073.1201,6075.1499,19071900\n' },
    BSESN: { 2026: header + '2026-12-11,83547.3984,84708.3906,83317.4531,84605.1875,10200\n2026-12-14,84916.2422,84980.4531,84098.3203,84602.5469,17400\n' },
  };
  await page.route(root + '**', route => {
    const path = route.request().url().slice(root.length);
    for (const [symbol, files] of Object.entries(history)) {
      if (path === `index/global/%255E${symbol}.json`) return route.fulfill({ json: archiveIndexFixture('^' + symbol, files, 'global') });
      if (path === `global/%5E${symbol}/2026.csv`) return route.fulfill({ contentType: 'text/csv', body: files[2026] });
    }
    return route.fallback();
  });
  await page.goto('./?page=world&view=indices');
  const world = page.getByRole('region', { name: '世界指數表現' });
  for (const index of [a, b]) {
    const daily = world.getByRole('row').filter({ has: page.getByText(index.name, { exact: true }) }).getByRole('cell').nth(1);
    await expect(daily).toContainText('小跌 <0.01%');
    await expect(daily).toContainText('日 K 2026-12-14');
    await expect(daily).not.toContainText('0.00%');
  }
});

test('world table keeps the close but does not label a tiny drop across a missing exchange session', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-16T07:00:00Z'));
  const report = buildReport(1);
  const symbol = '^STOXX50E';
  const name = '歐洲斯托克 50';
  report.worldIndices = [{ symbol, name, close: 6075.15, changePct: 0, asOf: '2026-12-15' }];
  await mockSite(page, { report, failingSymbols: [symbol] });
  const root = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  const files = { 2026: 'Date,Open,High,Low,Close,Volume\n2026-12-11,6076.77,6076.77,5956.32,6075.43,100\n2026-12-15,6076.96,6109.42,6073.12,6075.15,200\n' };
  await page.route(root + 'index/global/%255ESTOXX50E.json', route => route.fulfill({ json: archiveIndexFixture(symbol, files, 'global') }));
  await page.route(root + 'global/%5ESTOXX50E/2026.csv', route => route.fulfill({ contentType: 'text/csv', body: files[2026] }));
  const history = page.waitForResponse(response => response.url().includes('/global/%5ESTOXX50E/2026.csv') && response.ok());
  await page.goto('./?page=world&view=indices');
  await history;
  const world = page.getByRole('region', { name: '世界指數表現' });
  await expect(world.locator('tbody')).toHaveAttribute('aria-busy', 'false');
  const row = world.getByRole('row').filter({ has: page.getByText(name, { exact: true }) });
  await expect(row.getByRole('cell').first()).toContainText('6,075.15');
  await expect(row.getByRole('cell').nth(1)).toHaveText('—');
});


for (const scenario of ['daily', 'wrong-currency', '5m'] as const) {
  const verified = scenario === 'daily';
  test(`Sydney world comparison ${verified ? 'uses the verified cash close' : `retains history with ${scenario} cash-print metadata`}`, async ({ page }) => {
    const date = '2026-12-18', previous = '2026-12-17', symbol = '^AXJO';
    const sec = (iso: string) => Date.parse(iso) / 1000;
    await page.clock.setFixedTime(new Date('2026-12-18T05:16:00Z'));
    await mockMarketLogin(page);
    const report = buildReport(1);
    const indices = report.worldIndices as Array<Record<string, unknown>>;
    report.worldIndices = [{ ...indices.find(index => index.symbol === '^N225'), symbol, name: '澳洲ASX 200',
      market: 'au', close: 8800, changePct: 1, asOf: date }];
    await mockSite(page, { report });
    const calendar = { version: 1, generatedAt: date + 'T00:00:00Z', validFrom: previous, validTo: date, markets: {
      AU: { timezone: 'Australia/Sydney', sessions: {
        [previous]: { open: sec('2026-12-16T23:00:00Z'), close: sec(previous + 'T05:00:00Z'), earlyClose: false },
        [date]: { open: sec(previous + 'T23:00:00Z'), close: sec(date + 'T05:00:00Z'), earlyClose: false } } },
      TW: { timezone: 'Asia/Taipei', sessions: { [date]: { open: sec(date + 'T01:00:00Z'), close: sec(date + 'T05:30:00Z'), earlyClose: false } } },
      US: { timezone: 'America/New_York', sessions: { [previous]: { open: sec(previous + 'T14:30:00Z'), close: sec(previous + 'T21:00:00Z'), earlyClose: false } } },
    } };
    await page.route('**/report/market-calendar.json', route => route.fulfill({ json: calendar }));
    const files = { 2026: 'Date,Open,High,Low,Close,Volume\n2026-12-10,8868,8890,8860,8874.80,\n2026-12-11,8870,8900,8870,8874.80,\n2026-12-17,8721,8782,8721,8724.40,\n' };
    const root = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
    await page.route(root + 'index/global/%255EAXJO.json', route => route.fulfill({ json: archiveIndexFixture(symbol, files, 'global') }));
    await page.route(root + 'global/%5EAXJO/2026.csv', route => route.fulfill({ contentType: 'text/csv', body: files[2026] }));
    const raw = yahooChart(symbol, '1d'), batch = raw.chart.result[0]!;
    Object.assign(batch.meta, { symbol, currency: scenario === 'wrong-currency' ? 'USD' : 'AUD', dataGranularity: scenario === '5m' ? '5m' : '1d', instrumentType: 'INDEX',
      exchangeTimezoneName: 'Australia/Sydney', regularMarketTime: sec(date + 'T05:11:00Z'), regularMarketPrice: 8788.30,
      currentTradingPeriod: { regular: { start: sec(previous + 'T23:00:00Z'), end: sec(date + 'T05:00:00Z') } } });
    // Yahoo daily opening instants are the previous UTC date in Sydney summer.
    batch.timestamp = [sec('2026-12-16T23:00:00Z'), sec(scenario === '5m' ? date + 'T05:05:00Z' : '2026-12-17T23:00:00Z')];
    batch.indicators.quote = [{ open: [8721, 8730], high: [8782, 8790], low: [8721, 8726],
      close: [8724.40, 8788.30], volume: [101, 202] }];
    let requests = 0;
    await page.route('**/functions/v1/market-chart**', route => {
      const url = new URL(route.request().url());
      if (!url.searchParams.get('quotes')?.includes(symbol)) return route.fallback();
      requests++;
      return route.fulfill({ json: { results: { [symbol]: raw }, errors: {} } });
    });
    await page.goto('./?page=world&view=indices');
    const world = page.getByRole('region', { name: '世界指數表現' });
    await expect(world.locator('tbody')).toHaveAttribute('aria-busy', 'false');
    await expect.poll(() => requests).toBeGreaterThan(0);
    const row = world.getByRole('row', { name: /澳洲ASX 200/ });
    if (verified) {
      await expect(row.locator('td').nth(0)).toHaveText(/8,788\.30\s*收盤 2026-12-18$/);
      await expect(row.locator('td').nth(1)).toHaveText('+0.73%');
      await expect(row.locator('td').nth(2)).toHaveText('-0.97%');
      await expect(row.getByText('至 12/17')).toHaveCount(0);
    } else {
      await expect(row.locator('td').nth(0)).toHaveText(/8,800\.00\s*日報 2026-12-18$/);
      await expect(row.locator('td').nth(2)).toHaveText(/-1\.69%\s*至 12\/17$/);
    }
    await expect(page.locator('.world-legend-range')).toHaveAttribute('data-through', verified ? date : previous);
  });
}

test('a visitor sees the public index archive on the Japan card and the N225 chart, under the market\'s own date', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-12-22T09:00:00Z'));
  const report = buildReport(1) as { reportDate: string; markets: { key: string; indices: Record<string, unknown>[] }[] };
  report.reportDate = '2026-12-22';
  const japan = report.markets.find(market => market.key === 'jp')!;
  japan.indices = [{ ...japan.indices[0], symbol: '^N225', name: '日經225', close: 159, changePct: 1, asOf: '2026-12-21' }];
  const requested = await mockSite(page, { report });
  // 40 weekdays to 12/21, including New York's Thanksgiving, which Tokyo trades.
  const rows: string[] = [];
  for (let day = Date.UTC(2026, 9, 27); day <= Date.UTC(2026, 11, 21); day += 86_400_000)
    if (![0, 6].includes(new Date(day).getUTCDay())) rows.push(`${new Date(day).toISOString().slice(0, 10)},${119 + rows.length},${122 + rows.length},118,${120 + rows.length},`);
  const files = { 2026: `Date,Open,High,Low,Close,Volume\n${rows.join('\n')}\n` };
  const root = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/';
  await page.route(root + 'index/global/%255EN225.json', route => route.fulfill({ json: archiveIndexFixture('^N225', files, 'global') }));
  await page.route(root + 'global/%5EN225/2026.csv', route => route.fulfill({ contentType: 'text/csv', body: files[2026] }));

  await page.goto('./?page=markets&market=jp');
  const card = page.getByRole('article', { name: '日經225' });
  await expect(card.locator('.mini-chart')).toHaveAttribute('data-status', 'ready');
  await expect(card.getByLabel('顯示 K 線根數')).toHaveText(String(rows.length));
  await expect(card.getByTestId('index-observation')).toHaveText('收盤 12/21（來源：日 K 封存）');
  await expect(page.locator('.market-login-prompt')).toHaveCount(0);
  const headDate = page.locator('.market-head-date');
  await expect(headDate).toHaveText('資料日 2026/12/21');
  if (info.project.name !== 'desktop-chromium') await expect(headDate).toBeVisible();

  for (const tf of ['1D', '1W']) {
    await page.goto(`./?page=chart&symbol=%5EN225&tf=${tf}`);
    await expect(page.getByTestId('source-label')).toContainText('封存收盤 2026/12/21');
    await expect(page.locator('.market-login-overlay')).toHaveCount(0);
    await expect(page.locator('.ws-price-row, .ws-header').first()).toContainText('159.00');
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
  }
  expect(requested).not.toContain('^N225');
});

test('LINE summary uses the exact trend name on each index card without rewriting the report', async ({ page }) => {
  const report = buildReport(1);
  const tw = (report.markets as { key: string; indices: { name: string; trendLabel: string }[]; lineText: string }[]).find(x => x.key === 'tw')!;
  const [a, b] = tw.indices;
  a!.trendLabel = '💡 多頭趨勢中的空頭走勢';
  b!.trendLabel = '🔻 空頭趨勢中的空頭走勢';
  const raw = '💡 ' + a!.name + '\n🔻 ' + b!.name;
  tw.lineText = raw;
  await mockSite(page, { report });
  await page.goto('./?page=markets&market=tw');
  for (const index of [a!, b!]) {
    const badge = page.getByRole('article', { name: index.name, exact: true }).locator('.trend-badge');
    const label = index.trendLabel.slice(index.trendLabel.indexOf(' ') + 1);
    await expect(badge).toHaveAttribute('title', label);
    const icon = page.locator('.line-status').filter({ hasText: index.name }).getByRole('img', { name: label });
    await expect(icon).toHaveAttribute('title', label);
  }
  await page.locator('.line-card').getByRole('button', { name: '原文' }).click();
  await expect(page.locator('.line-raw')).toHaveText(raw);
});
