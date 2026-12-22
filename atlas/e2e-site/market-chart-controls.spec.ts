import { expectInspectionVolume } from '../e2e-support/inspection-format';
import { inspectCandle } from '../e2e-support/inspect-candle';
import { directional } from './series-colors';
import { test } from '../e2e-support/test';
import { expect, type Locator } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { archives, clock } from './archive-fixture';
import { buildReport, directory, mockSite, yahooChart } from './mocks';
import { openStockMenu } from '../e2e/site-helpers';

async function paintedSeries(chart: Locator) {
  return chart.locator('canvas').evaluateAll((canvases, { red, green }) => {
    const counts = { firstMa: 0, secondMa: 0, volume: 0 };
    const near = (a: number, b: number) => Math.abs(a - b) <= 5;
    for (const element of canvases) {
      const canvas = element as HTMLCanvasElement;
      const context = canvas.getContext('2d');
      if (!context || !canvas.width || !canvas.height) continue;
      const { data } = context.getImageData(0, 0, canvas.width, canvas.height);
      for (let pixel = 0; pixel < data.length; pixel += 4) {
        const [r, g, b, alpha] = data.subarray(pixel, pixel + 4);
        if (near(r, 240) && near(g, 179) && near(b, 91) && alpha > 240) counts.firstMa++;
        if (near(r, 142) && near(g, 153) && near(b, 243) && alpha > 240) counts.secondMa++;
        // Histograms use translucent up/down fills; candle bodies are opaque.
        if (alpha >= 145 && alpha <= 160 && (
          (near(r, red[0]) && near(g, red[1]) && near(b, red[2])) ||
          (near(r, green[0]) && near(g, green[1]) && near(b, green[2]))
        )) counts.volume++;
      }
    }
    return counts;
  }, directional);
}

// market-chart needs a LINE login; these tests are about the market data it returns.
test.beforeEach(({ page }) => mockMarketLogin(page));

test('market chart paints configured long MAs and volume, zooms independently and opens the workspace explicitly', async ({ page }, info) => {
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { maList: number[] }[] }[]).find(entry => entry.key === 'tw')!;
  // Both periods exceed the 130-bar initial viewport; rendering either requires
  // calculating with source history before that viewport.
  market.indices[0]!.maList = [200, 250];
  await mockSite(page, { report });
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const chart = card.locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await expect(card.locator('.ma-chip')).toContainText(['MA200', 'MA250']);
  const count = chart.getByLabel('顯示 K 線根數');
  await expect(count).toHaveText('130');
  await expect.poll(async () => (await paintedSeries(chart)).firstMa).toBeGreaterThan(20);
  await expect.poll(async () => (await paintedSeries(chart)).secondMa).toBeGreaterThan(20);
  await expect.poll(async () => (await paintedSeries(chart)).volume).toBeGreaterThan(20);
  await chart.getByRole('button', { name: '放大圖表', exact: true }).click();
  await expect(count).toHaveText('87');
  await chart.getByRole('button', { name: '縮小圖表', exact: true }).click();
  await expect(count).toHaveText('131');
  await chart.getByRole('button', { name: '重設', exact: true }).click();
  await expect(count).toHaveText('130');
  await expect(page).toHaveURL(/page=markets&market=tw/);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await card.screenshot({ path: info.outputPath('market-configured-ma-volume.png') });
  await card.getByRole('link', { name: '台灣加權指數，開啟完整圖表', exact: true }).click();
  await expect(page).toHaveURL(/page=chart&symbol=\^TWII&tf=1D/);
  await expect(page.getByTestId('active-symbol')).toHaveText('^TWII');
  // The full chart shows the same daily index MAs as the mini chart (index.list is unavailable here: the report's set).
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 200', 'SMA 250']);
  expect(errors).toEqual([]);
});

test('the market chart never prints a price label cut off by the top edge', async ({ page }) => {
  // Every text drawn on the price axis: how far its ink starts above (negative) or below the canvas edge.
  await page.addInitScript(() => {
    const original = CanvasRenderingContext2D.prototype.fillText;
    const drawn: { canvas: HTMLCanvasElement; text: string; top: number }[] = [];
    Object.defineProperty(window, 'miniAxisLabels', { value: () => drawn
      .filter(label => label.canvas.matches('.mini-chart-canvas tr:first-child td:last-child canvas'))
      .map(({ text, top }) => ({ text, top })) });
    CanvasRenderingContext2D.prototype.fillText = function(text, ...args: [number, number, number?]) {
      const matrix = this.getTransform();
      drawn.push({ canvas: this.canvas as HTMLCanvasElement, text,
        top: matrix.f / matrix.d + args[1] - this.measureText(text).actualBoundingBoxAscent });
      return original.call(this, text, ...args);
    };
  });
  await mockSite(page, { report: buildReport(3) });
  // An index climbing to 52,000: the zoom levels below bring round thousands to within a few pixels of the edge.
  await page.route(url => url.pathname.endsWith('/market-chart') && url.searchParams.get('symbol') === '^TWII' &&
    url.searchParams.get('interval') === '1d', route => {
    const packet = yahooChart('^TWII', '1d'), data = packet.chart.result[0]!;
    const close = data.timestamp.map((_, i, all) => 38000 + 14000 * i / (all.length - 1));
    data.meta.regularMarketPrice = 52000;
    data.meta.chartPreviousClose = close.at(-2)!;
    data.indicators.quote = [{ open: close.map(v => v - 20), high: close.map(v => v + 30), low: close.map(v => v - 60),
      close, volume: close.map(() => 5e6) }];
    return route.fulfill({ json: packet });
  });
  await page.goto('./?page=markets&market=tw');
  const chart = page.getByRole('article', { name: '台灣加權指數', exact: true }).locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  const labels = () => page.evaluate(() =>
    (window as Window & { miniAxisLabels?: () => { text: string; top: number }[] }).miniAxisLabels!());
  await expect.poll(async () => (await labels()).some(label => /^5\d,?\d{3}/.test(label.text))).toBe(true);
  const count = chart.getByLabel('顯示 K 線根數');
  const step = async (button: string, times: number) => {
    for (let i = 0; i < times; i++) {
      await chart.getByRole('button', { name: button, exact: true }).click();
      await page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    }
  };
  await expect(count).toHaveText('130');
  await step('放大圖表', 5);
  await expect(count).toHaveText('20');
  await step('縮小圖表', 9);
  expect((await labels()).filter(label => label.top <= -1)).toEqual([]);
});

test('an unconfigured market chart has volume and the display-only default EMA20, and unavailable data keeps controls disabled', async ({ page }) => {
  const report = buildReport(3);
  const market = (report.markets as { key: string; indices: { maList: number[] }[] }[]).find(entry => entry.key === 'tw')!;
  market.indices[0]!.maList = [];
  await mockSite(page, { report, failingSymbols: ['^TWOII'] });
  await page.goto('./?page=markets&market=tw');
  const card = page.getByRole('article', { name: '台灣加權指數', exact: true });
  const chart = card.locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await expect(card.getByText('未設定均線（顯示預設 EMA20）', { exact: true })).toBeVisible();
  await expect(card.locator('.ma-chip')).toHaveCount(0);
  await expect.poll(async () => (await paintedSeries(chart)).volume).toBeGreaterThan(20);
  // Only the one default EMA 20 is drawn (first MA colour); nothing is configured or saved.
  await expect.poll(async () => (await paintedSeries(chart)).firstMa).toBeGreaterThan(20);
  expect((await paintedSeries(chart)).secondMa).toBe(0);
  const missing = page.getByRole('article', { name: '台灣櫃買指數(OTC)', exact: true }).locator('.mini-chart');
  await missing.scrollIntoViewIfNeeded();
  await expect(missing).toHaveAttribute('data-status', 'error');
  await expect(missing.getByText('暫無圖表資料')).toBeVisible();
  await expect(missing.getByRole('button', { name: '放大圖表', exact: true })).toBeDisabled();
});

test('stock chart jumps within loaded K lines, explains weekends and bounds, and does not fetch a new interval', async ({ page }) => {
  // A Sunday prevents normal market polling while the date action is tested.
  await page.clock.install({ time: new Date('2026-10-11T18:00:00Z') });
  await mockSite(page);
  const initialQuote = page.waitForResponse(response => new URL(response.url()).searchParams.get('quotes') === 'AAPL');
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await initialQuote;
  const trigger = page.getByRole('button', { name: '跳到日期', exact: true });
  await expect(trigger).toBeEnabled();
  await expect(trigger).toBeInViewport();
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: '跳到日期' });
  const date = dialog.getByLabel('圖表日期');
  await expect(date).toBeVisible();
  const requests: string[] = [];
  page.on('request', request => {
    if (/\/market-chart(?:\?|$)|\/kline-archive\//.test(request.url())) requests.push(request.url());
  });
  const go = dialog.getByRole('button', { name: '前往日期' });
  await date.fill('2026-10-01');
  await go.click();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(page.locator('.notice')).toContainText('已定位至 2026-10-01');
  await trigger.click();
  await date.fill('2026-10-03');
  await go.click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator('.notice')).toContainText('2026-10-03 沒有已載入的 K 線，已定位至前一個可用日期 2026-10-02');
  await trigger.click();
  await date.fill('2099-01-01');
  await go.click();
  await expect(dialog.getByRole('status')).toContainText('日期超出已載入的 K 線範圍');
  await dialog.getByRole('button', { name: '回圖表' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('button', { name: '週期 1D' })).toHaveAttribute('aria-pressed', 'true');
  expect(requests).toEqual([]);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('keyboard reader inspects real candles and leaves unrelated controls alone', async ({ page }) => {
  await page.clock.setFixedTime(clock);
  await mockSite(page);
  await archives(page, ['2330.TW']);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  // The reader lives in the chart's existing tool panel, never between plot and bottom toolbar.
  const summary = page.locator('summary', { hasText: '逐根讀取 K 線' });
  // The desktop dock can already be open; its toolbar control is a toggle.
  if (!await summary.isVisible()) {
    const indicators = page.locator('.chart-toolbar').getByRole('button', { name: '管理指標', exact: true });
    await indicators.focus();
    await page.keyboard.press('Enter');
  }
  await expect(summary).toBeVisible();
  await summary.focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Tab');
  const slider = page.getByRole('slider', { name: '選擇 K 線' });
  await expect(slider).toBeFocused();
  await expect(slider).toBeInViewport();
  const last = await slider.inputValue();
  expect(Number(last)).toBeGreaterThan(1);
  const latest = await slider.getAttribute('aria-valuetext');
  expect(latest).toMatch(/開 .*高 .*低 .*收 .*成交量 .*股/);
  await page.keyboard.press('ArrowLeft');
  await expect(slider).toHaveValue(String(Number(last) - 1));
  await expect(slider).not.toHaveAttribute('aria-valuetext', latest!);
  await page.keyboard.press('Home');
  await expect(slider).toHaveValue('0');
  await page.keyboard.press('ArrowRight');
  await expect(slider).toHaveValue('1');
  await page.keyboard.press('End');
  await expect(slider).toHaveAttribute('aria-valuetext', latest!);
  await page.keyboard.press('Tab');
  await expect(slider).not.toBeFocused();
  await page.keyboard.press('ArrowLeft');
  await expect(slider).toHaveValue(last);
});

test('NVDA 5m shows the final regular candle and the whole share MA20 in the legend', async ({ page }) => {
  const end = Date.parse('2026-12-11T21:00:00Z') / 1000;
  await page.clock.setFixedTime(new Date((end + 3600) * 1000));
  await mockSite(page);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') !== 'NVDA' || params.get('interval') !== '5m') return route.fallback();
    const raw = yahooChart('NVDA', '5m'), r = raw.chart.result[0]!;
    Object.assign(r.meta, { regularMarketTime: end, regularMarketPrice: 127.53 });
    r.timestamp = Array.from({ length: 21 }, (_, i) => end - 300 * (20 - i));
    const flat = r.timestamp.map(() => 127.53);
    r.indicators.quote[0] = { open: flat, high: flat, low: flat, close: flat,
      volume: r.timestamp.map((_, i) => i === 20 ? 0 : i < 12 ? 2422597 : 2422596) };
    return route.fulfill({ json: raw });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=5m');
  const average = page.locator('[data-volume-average]');
  await expectInspectionVolume(page, average, '2,422,597 股', '242萬股');
  await inspectCandle(page, undefined, true);
  await expect(average).toBeVisible();
  await expectInspectionVolume(page, page.locator('[data-volume-value]'), '2,422,596 股', '242萬股');
  if (page.viewportSize()!.width === 1440) {
    const clipped = await average.evaluate(el => el.getBoundingClientRect().right -
      el.closest('.indicator-chips')!.getBoundingClientRect().right);
    expect(clipped).toBeLessThanOrEqual(0);
  }
});

for (const tailVolume of [0, 45]) test(`US five-minute tail shows precise provenance and preserves the quote (${tailVolume} shares)`, async ({ page }) => {
  const at = (date: string) => Date.parse(date) / 1000;
  await page.clock.setFixedTime(new Date('2026-12-07T15:02:00Z'));
  await mockSite(page);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') !== 'NVDA' || params.get('interval') !== '5m') return route.fallback();
    const raw = yahooChart('NVDA', '5m');
    const result = raw.chart.result[0]!;
    const stamp = at('2026-12-07T15:01:59Z');
    result.timestamp = [at('2026-12-07T14:55:00Z'), at('2026-12-07T15:00:00Z'), stamp];
    result.meta.regularMarketTime = stamp;
    result.meta.regularMarketPrice = 129.71;
    result.indicators.quote[0] = {
      open: [129, 130, 129.71], high: [131, 131, 129.71], low: [128, 129, 129.71],
      close: [130, 129.72, 129.71], volume: [2500, 1700, tailVolume],
    };
    return route.fulfill({ json: raw });
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=5m');
  await expect(page.getByTestId('chart')).toBeVisible();
  const info = page.getByRole('button', { name: '行情資料說明', exact: true });
  if (!(await info.isVisible())) await openStockMenu(page);
  await info.click();
  if (tailVolume === 0) {
    await expect(page.getByText(/最後 K 棒 .*23:00:00/)).toBeVisible();
    await expect(page.getByText(/盤中報價觀測 .*23:01:59 129\.71（不列入 K 棒）/)).toBeVisible();
  } else {
    await expect(page.getByText(/最後一筆（非 5 分鐘格點，未確認為 K 棒）.*23:01:59/)).toBeVisible();
    await expect(page.getByText(/盤中報價觀測/)).toHaveCount(0);
  }
});

for (const volume of [0, 9]) test(`AAPL 15m distinguishes a 13:11:56 quote from its 13:00 NY candle (${volume} shares)`, async ({page}) => {
  const at = (iso:string) => Date.parse(iso)/1000;
  const stamp=at('2026-12-11T18:11:56Z'), grid=at('2026-12-11T18:00:00Z');
  await page.clock.setFixedTime(new Date((stamp+1)*1000));
  await mockSite(page);
  await page.route('https://edge.test/functions/v1/market-chart**', route => {
    const params=new URL(route.request().url()).searchParams;
    if (params.get('symbol')!=='AAPL' || params.get('interval')!=='15m') return route.fallback();
    const raw=yahooChart('AAPL','15m'), r=raw.chart.result[0]!;
    Object.assign(r.meta,{regularMarketTime:stamp,regularMarketPrice:341.52,
      currentTradingPeriod:{regular:{start:at('2026-12-11T14:30Z'),end:at('2026-12-11T21:00Z')}}});
    r.timestamp=[grid-900,grid,stamp];
    r.indicators.quote[0]={open:[341,342,341.52],high:[343,343,341.52],low:[340,340,341.52],close:[342,341.2,341.52],volume:[2900,1500,volume]};
    return route.fulfill({json:raw});
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=15m');
  await expect(page.getByTestId('chart')).toBeVisible();
  const info=page.getByRole('button',{name:'行情資料說明',exact:true});
  if (!(await info.isVisible())) await openStockMenu(page);
  await info.click();
  if (!volume) {
    await expect(page.getByText(/最後 K 棒 .*02:00:00.*盤中報價觀測 .*02:11:56 341\.52（不列入 K 棒）/)).toBeVisible();
  } else {
    await expect(page.getByText(/最後一筆（非 15 分鐘格點，未確認為 K 棒）.*02:11:56/)).toBeVisible();
    await expect(page.getByText(/盤中報價觀測/)).toHaveCount(0);
  }
});


test('C11: familiar US names and the 0050 name stay inside the stock header', async ({ page }, info) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/atlas/symbols/directory.json', route => route.fulfill({ json: { ...directory,
    items: [...directory.items, ['MMS', 'Maximus Inc.', 'NYSE'], ['ANT', 'ANT Group Holdings', 'NASDAQ'], ['0050.TW', '元大台灣50', 'TWSE']],
  } }));
  for (const symbol of ['AAPL', 'NVDA', 'MMS', 'ANT', '0050.TW']) {
    await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
    const name = page.locator('.ws-header .ws-symbol-name:visible');
    await expect(name, symbol).toBeVisible();
    await expect(name, symbol).not.toBeEmpty();
    const fit = await name.evaluate(el => ({ actual: el.scrollWidth, visible: el.clientWidth, text: el.textContent }));
    if (symbol === 'AAPL' || symbol === '0050.TW') expect(fit.visible).toBeGreaterThanOrEqual(fit.actual - 1);
    else expect(fit.visible, fit.text ?? symbol).toBeGreaterThanOrEqual(45);
    if (symbol === 'ANT') {
      await expect(page.locator('.ws-quote')).not.toContainText(/·\s*$/);
    }
    if (symbol === 'AAPL' || symbol === '0050.TW') {
      await info.attach(symbol + '-stock-header.png', { body: await page.screenshot(), contentType: 'image/png' });
    }
  }
});


test('C11: the Taiwan lot-sized MA20 readout fits a narrow stock chart', async ({ page }, info) => {
  const compact = page.viewportSize()!.width <= 600;
  if (compact) await page.setViewportSize({ width: 390, height: 844 });
  await mockSite(page);
  for (const symbol of ['2308.TW', '0050.TW']) {
    await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
    await inspectCandle(page);
    const average = page.locator('[data-volume-average]:visible');
    await expect(average).toHaveText(/[\d,]+ 張/);
    const clipped = await average.evaluate(element => element.getBoundingClientRect().right -
      element.closest('.indicator-chips')!.getBoundingClientRect().right);
    expect(clipped, symbol).toBeLessThanOrEqual(1);
    const visibleVolume = await average.evaluate(element => {
      const chips = element.closest('.indicator-chips')!.getBoundingClientRect();
      const volume = element.closest('.legacy-volume-chip, .indicator-chip')!.getBoundingClientRect();
      return Math.max(chips.left - volume.left, volume.right - chips.right,
        chips.top - volume.top, volume.bottom - chips.bottom);
    });
    expect(visibleVolume, symbol).toBeLessThanOrEqual(1);
    const file = info.outputPath(symbol + '-daily-volume-ma20.png');
    await page.screenshot({ path: file, scale: 'css' });
    await info.attach(symbol + '-daily-volume-ma20.png', { path: file, contentType: 'image/png' });
  }
});

test('C7: opening a direct stock link does not fetch the default stock during route resolution', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const bySymbol: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.includes('ma-selector') || url.pathname.includes('kline-archive') || url.pathname.endsWith('/market-chart'))
      bySymbol.push(decodeURIComponent(decodeURIComponent(url.pathname + url.search)));
  });
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.getByTestId('ohlc-header')).toContainText('C ');
  expect(bySymbol.some(path => /NVDA/.test(path))).toBe(true);
  expect(bySymbol.filter(path => /2330(?:[./?&]|$)/.test(path))).toEqual([]);
});
