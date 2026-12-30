import { batch44G3Picture } from './batch44-g3-picture';
import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { accountDatabase, mockDeviceAccount } from './account-fixture';
import { chooseDrawingTool } from '../e2e/drawing-picker-helper';
import { closePanel, openPanel } from '../e2e/site-helpers';
import type { Drawing } from '../src/drawing/DrawingModel';

const parameters = JSON.parse(readFileSync(new URL('../data/yield-band-params.json', import.meta.url), 'utf8'));
const usRates = JSON.parse(readFileSync(new URL('../tests/fixtures/rates/rates.sample.json', import.meta.url), 'utf8'));
usRates.policy = { upper: 4, lower: 3.75, date: '2026-10-27' };
usRates.curves.nominal.find((curve: { key: string }) => curve.key === 'now').values[usRates.tenors.indexOf('10Y')] = 4.99;
const history = readFileSync(new URL('../tests/fixtures/rates/rates-history.sample.json', import.meta.url), 'utf8');
const dates = Array.from({ length: 350 }, (_, i) => new Date(Date.UTC(2020, 0, 3 + i * 7)).toISOString().slice(0, 10)).filter(day => day <= '2026-10-29');
const block = { dates, series: { JGB10: dates.map((_, i) => 2 + Math.sin(i / 20)), BOJ_TARGET: dates.map(() => 1.25) } };
// Synthetic shape emitted by build_bond_research.py; all input files are local mocked JSON.
const japan = { version: 1, generatedAt: '2026-10-29T12:00:00Z', asOf: '2026-10-29',
  tenYear: { value: 2.83, date: '2026-10-29', source: 'MOF' }, policy: { value: 1.25, date: '2026-09-24', source: 'BOJ' },
  missing: [], weekly: block, daily: block };
async function bondSources(page: Page, brokenJapan = false) {
  await mockSite(page, { report: 'missing' });
  await page.route('**/report/rates.json', route => route.fulfill({ json: usRates }));
  await page.route('**/report/rates-history.json', route => route.fulfill({ contentType: 'application/json', body: history }));
  await page.route('**/report/jp-rates.json', route => brokenJapan ? route.fulfill({ status: 404 }) : route.fulfill({ json: japan }));
  await page.route('**/report/yield-band-params.json', route => route.fulfill({ json: parameters }));
}

test('US and Japan monthly yield changes show basis points, not investment returns', async ({ page }) => {
  await bondSources(page);
  await page.goto('./?page=world&view=jp-bonds');
  const numbers = page.getByLabel('重點數字');
  await expect(numbers.locator('.rates-key-value')).toHaveText(['2.83%', '1.58%', '1.25%']);
  await expect(numbers.locator('.rates-chg')).toHaveText(['近 1 月 ▲ 182 bp', '近 1 月 ▲ 182 bp', '近 1 月 0 bp']);
  await page.getByRole('group', { name: '世界頁面' }).getByRole('button', { name: '美債', exact: true }).click();
  await expect(numbers.locator('.rates-key-value').first()).toHaveText('4.99%');
  await expect(numbers.locator('.rates-chg').first()).toHaveText('近 1 月 ▲ 89 bp');
});

test('Japan bonds distinguish the trading date, Atlas snapshot time and official release timing', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-07T04:09:00Z'));
  await bondSources(page);
  await page.route('**/report/jp-rates.json', route => route.fulfill({ json: {
    ...japan,
    asOf: '2026-12-03',
    generatedAt: '2026-12-06T15:06:17Z',
    tenYear: { ...japan.tenYear, date: '2026-12-03', value: 2.81 },
  } }));
  await page.goto('./?page=world&view=jp-bonds');
  await expect(page.getByText(/日本 10 年期殖利率觀測日 2026\/12\/03/)).toContainText('日銀政策目標生效日 2026/09/24');
  await expect(page.locator('.japan-rates-view time')).toHaveText('2026/12/06 23:06');
  await expect(page.locator('.japan-rates-view time')).toHaveAttribute('datetime', '2026-12-06T15:06:17Z');
  await expect(page.getByRole('link', { name: /下一營業日台灣 08:30/ })).toHaveAttribute('href', 'https://www.mof.go.jp/faq/jgbs/04hf.htm');
  await expect(page.getByText('Atlas 按資料排程更新，不是即時報價。', { exact: false })).toBeVisible();
});

test('global includes Japanese spreads and both countries use the attached reasonable-band formulas without a daily report', async ({ page }, testInfo) => {
  await bondSources(page);
  const sourceRequests: string[] = [];
  page.on('request', request => { if (/fred\.stlouisfed|mof\.go\.jp|boj\.or\.jp/.test(request.url())) sourceRequests.push(request.url()); });
  await page.goto('./?page=world&view=jp-bonds');
  await expect(page.getByRole('navigation', { name: '市場分頁' }).getByRole('link')).toHaveText(['大盤', '全球', '題材', '權證']);
  const tabs = page.getByRole('group', { name: '世界頁面' });
  await expect(tabs.getByRole('button')).toHaveText(['美債', '指數', '日債', '原物料', '匯率']);
  await expect(tabs.getByRole('button', { name: '日債', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await settleLayout(page);
  const tabBoxes = await tabs.getByRole('button').evaluateAll(buttons => buttons.map(button => {
    const box = button.getBoundingClientRect(); return { top: box.top, width: box.width, height: box.height };
  }));
  expect(Math.max(...tabBoxes.map(box => box.top)) - Math.min(...tabBoxes.map(box => box.top))).toBeLessThanOrEqual(1);
  for (const box of tabBoxes) { expect(box.width).toBeGreaterThanOrEqual(44); expect(box.height).toBeGreaterThanOrEqual(43.5); }
  await expect(page.getByLabel('重點數字').locator('.rates-key-value')).toHaveText(['2.83%', '1.58%', '1.25%']);
  await expect(page.getByLabel('重點數字')).toContainText('日銀政策利率');
  const order = () => page.locator('.rates-grid > section > .card-head > h2').evaluateAll(headings => headings.slice(0, 2).map(h => h.firstChild?.textContent));
  expect(await order()).toEqual(['10 年債殖利率合理區間', '利差']);
  await page.screenshot({ path: testInfo.outputPath('japan-bond-summary.png') });
  const spread = page.getByRole('region', { name: '日本國債利差', exact: true });
  await expect(spread.locator('.rates-headline')).toContainText('+1.58%');
  await expect(spread.locator('canvas').first()).toBeVisible();
  await spread.getByRole('button', { name: '1年', exact: true }).click();
  await expect(spread.getByRole('button', { name: '1年', exact: true })).toHaveAttribute('aria-pressed', 'true');
  for (const name of ['存續期間情境分析', '長天期美債 ETF 比較']) await expect(page.getByRole('heading', { name })).toHaveCount(0);
  const jpBand = page.getByRole('region', { name: '日本10年債合理區間' });
  await expect(jpBand.locator('.yield-band-values b')).toHaveText(['1.14%', '2.10%', '3.06%']);
  await expect(jpBand).toContainText('區間內偏上');
  await jpBand.getByRole('combobox', { name: '合理區間算法' }).selectOption('spread');
  await expect(jpBand.locator('.yield-band-values b')).toHaveText(['1.10%', '2.15%', '3.19%']);
  await page.screenshot({ path: testInfo.outputPath('japan-bond-spread-band.png') });
  await tabs.getByRole('button', { name: '美債', exact: true }).click();
  expect(await order()).toEqual(['10 年債殖利率合理區間', '利差']);
  const usBand = page.getByRole('region', { name: '美國10年債合理區間' });
  await expect(usBand.locator('.yield-band-values b')).toHaveText(['3.52%', '5.11%', '6.71%']);
  await expect(usBand).toContainText('區間中段');
  await expect(page.getByRole('heading', { name: '長天期美債 ETF 比較' })).toBeVisible();
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await settleLayout(page);
    const sizes = await page.locator('.rates-key-title').evaluateAll(nodes => nodes.map(node => {
      const box = node.getBoundingClientRect();
      return { height: box.height, width: box.width, available: node.closest('.rates-key')!.clientWidth };
    }));
    for (const size of sizes) { expect(size.height).toBeLessThan(20); expect(size.width).toBeLessThanOrEqual(size.available); }
    await expect.poll(() => page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  }
  await page.screenshot({ path: testInfo.outputPath('us-bond-summary-one-line.png') });
  expect(sourceRequests).toEqual([]);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
});

test('missing Japan reports show the dated attachment baseline and missing models do not break existing US sections', async ({ page }) => {
  await bondSources(page, true);
  await page.route('**/report/yield-band-params.json', route => route.fulfill({ status: 503, body: 'unavailable' }));
  await page.goto('./?page=world&view=jp-bonds');
  await expect(page.getByRole('status').filter({ hasText: '基準快照' })).toContainText('並非即時行情');
  await expect(page.getByRole('region', { name: '日本10年債合理區間' })).toContainText('附檔基準參數');
  await expect(page.getByText('歷史利差尚未產生', { exact: false })).toBeVisible();
  await page.getByRole('group', { name: '世界頁面' }).getByRole('button', { name: '美債', exact: true }).click();
  await expect(page.getByRole('region', { name: '美國10年債合理區間' }).locator('.yield-band-values b')).toHaveCount(3);
  await expect(page.getByRole('heading', { name: '存續期間情境分析' })).toBeVisible();
});

async function drawings(page: Page, symbol = 'AAPL'): Promise<Drawing[]> {
  return page.evaluate(async ({ database, symbol }) => {
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open(database); req.onsuccess = () => resolve(req.result); req.onerror = () => reject(req.error);
    });
    const result = await new Promise<Drawing[]>((resolve, reject) => {
      const req = db.transaction('symbols', 'readonly').objectStore('symbols').get(symbol);
      req.onsuccess = () => resolve(req.result?.drawings ?? []); req.onerror = () => reject(req.error);
    });
    db.close(); return result;
  }, { database: accountDatabase(), symbol });
}
async function linePoint(page: Page) {
  return page.getByTestId('chart').evaluate(host => {
    for (const canvas of host.querySelectorAll('canvas')) {
      if (canvas.clientWidth < 100 || canvas.clientHeight < 100) continue;
      const values = canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
      for (let y = 0; y < canvas.height; y++) {
        let count = 0;
        for (let x = 0; x < canvas.width; x++) {
          const i = (y * canvas.width + x) * 4;
          if (values[i] === 92 && values[i + 1] === 169 && values[i + 2] === 255 && values[i + 3]! > 200) count++;
        }
        if (count > canvas.width / 3) {
          const rect = canvas.getBoundingClientRect();
          return { x: rect.x + rect.width * .45, y: rect.y + y / (canvas.height / rect.height) };
        }
      }
    }
    return null;
  });
}
async function tap(page: Page, point: { x: number; y: number }) {
  if (page.context().browser()?.browserType().name() === 'chromium' && page.viewportSize()!.width < 600) {
    const session = await page.context().newCDPSession(page);
    await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ ...point, id: 1 }] });
    await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] }); await session.detach();
  } else await page.mouse.click(point.x, point.y);
}

test('B18 WS1 saving an untouched workspace style keeps new drawings at 2px', async ({ page, isMobile }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openPanel(page, 'settings');
  await page.getByLabel('預設樣式的繪圖工具', { exact: true }).selectOption('horizontal');
  await expect(page.getByLabel('預設線寬', { exact: true })).toHaveValue('2');
  await page.getByRole('button', { name: '儲存新畫線預設樣式', exact: true }).click();
  await closePanel(page);
  // Leave the dock on desktop; a closed mobile sheet returns to this plot.
  await chooseDrawingTool(page, '水平線');
  await settleLayout(page);
  const plot = page.getByTestId('chart').locator('.tv-lightweight-charts tr:first-child td:nth-child(2) canvas').last();
  const box = (await plot.boundingBox())!;
  const point = { x: box.x + box.width * .5, y: box.y + box.height * .48 };
  if (isMobile) await page.touchscreen.tap(point.x, point.y);
  else await page.mouse.click(point.x, point.y);
  await expect.poll(async () => (await drawings(page))[0]?.style).toMatchObject({ lineWidth: 2, widthMode: 'pixels' });
});

test('B18 CH4 saves a valid Taiwan stock tick from the actual horizontal tool', async ({ page, isMobile }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2317.TW';
  const raw = yahooChart(symbol, '1d');
  const bar = raw.chart.result[0]!.indicators.quote[0]!;
  bar.open.fill(244.25); bar.high.fill(254); bar.low.fill(236); bar.close.fill(244.25);
  await page.route('**/market-chart?symbol=2317.TW&*', route => route.fulfill({ json: raw }));
  const catalogue = page.waitForResponse('**/atlas/symbols/directory.json');
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  await catalogue;
  await expect(page.getByTestId('ohlc-header')).toContainText('C 244.25');
  await chooseDrawingTool(page, '水平線');
  await settleLayout(page);
  const plot = page.getByTestId('chart').locator('.tv-lightweight-charts tr:first-child td:nth-child(2) canvas').last();
  const box = (await plot.boundingBox())!;
  const p = { x: box.x + box.width * .56, y: box.y + box.height * .41 };
  if (isMobile) await page.touchscreen.tap(p.x, p.y);
  else await page.mouse.click(p.x, p.y);
  await expect.poll(async () => (await drawings(page, symbol)).length).toBe(1);
  const [line] = await drawings(page, symbol);
  expect(line.type).toBe('horizontal');
  const price = line.points[0].price;
  expect(price).toBeGreaterThan(100);
  expect(price).toBeLessThan(500);
  expect(price * 2).toBe(Math.round(price * 2));
});

test('tapping a 2px drawing opens a compact chart-local menu for lock, edit and delete without taking bottom space', async ({ page }, testInfo) => {
  await mockDeviceAccount(page); await mockSite(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await settleLayout(page);
  const chart = page.getByTestId('chart'); const box = (await chart.boundingBox())!;
  await chooseDrawingTool(page, '水平線');
  await expect(page.locator('.drawing-gesture-hint')).toContainText('點一下放置，拖曳可移動');
  await settleLayout(page);
  expect((await chart.boundingBox())!.height).toBeCloseTo(box.height, 0);
  await page.mouse.move(box.x + box.width * .5, box.y + box.height * .5);
  await page.mouse.down(); await page.mouse.move(box.x + box.width * .51, box.y + box.height * .51); await page.mouse.up();
  const menu = page.getByRole('toolbar', { name: '所選畫線操作' });
  await expect(menu).toBeVisible();
  await expect.poll(async () => (await drawings(page)).length).toBe(1);
  await settleLayout(page);
  expect((await chart.boundingBox())!.height).toBeCloseTo(box.height, 0);
  expect((await drawings(page))[0].style).toMatchObject({ lineWidth: 2, widthMode: 'pixels' });
  await menu.getByRole('button', { name: '取消選取', exact: true }).click();
  await settleLayout(page);
  const height = (await chart.boundingBox())!.height;
  await expect.poll(() => linePoint(page)).not.toBeNull();
  const line = (await linePoint(page))!;
  // WebKit rounds synthetic mouse events to whole CSS pixels.
  const tappedPoint = { x: Math.round(line.x), y: Math.round(line.y) };
  await tap(page, tappedPoint);
  await expect(menu).toBeVisible();
  await settleLayout(page);
  const menuBox = (await menu.boundingBox())!, chartBox = (await chart.boundingBox())!;
  expect(menuBox.width).toBeLessThanOrEqual(210); expect(menuBox.height).toBeLessThanOrEqual(56);
  expect(menuBox.x).toBeGreaterThanOrEqual(chartBox.x); expect(menuBox.y).toBeGreaterThanOrEqual(chartBox.y);
  expect(menuBox.x + menuBox.width).toBeLessThanOrEqual(chartBox.x + chartBox.width);
  expect(menuBox.y + menuBox.height).toBeLessThanOrEqual(chartBox.y + chartBox.height);
  expect(menuBox.y + menuBox.height).toBeCloseTo(tappedPoint.y - 14, 0);
  expect(chartBox.height).toBeCloseTo(height, 0);
  await expect(page.locator('.chart-status button')).toHaveCount(0);
  for (const button of await menu.getByRole('button').all()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  await page.screenshot({ path: testInfo.outputPath('drawing-quick-menu.png') });
  await menu.getByRole('button', { name: '鎖定所選畫線', exact: true }).click();
  await expect(menu.getByRole('button', { name: '刪除所選畫線', exact: true })).toBeDisabled();
  await expect.poll(async () => (await drawings(page))[0].locked).toBe(true);
  await menu.getByRole('button', { name: '鎖定所選畫線', exact: true }).click();
  await menu.getByRole('button', { name: '畫線設定', exact: true }).click();
  const editor = page.getByRole('dialog', { name: '修改畫線', exact: true });
  await expect(editor.getByRole('button', { name: '取消', exact: true })).toBeFocused();
  await expect(editor.getByLabel('線條顏色', { exact: true })).not.toBeFocused();
  await expect(editor.getByRole('combobox', { name: '線寬', exact: true })).toHaveValue('2');
  await editor.getByRole('combobox', { name: '線寬', exact: true }).selectOption('3');
  await editor.getByRole('button', { name: '儲存畫線', exact: true }).click();
  await expect(editor).toBeHidden();
  await expect.poll(async () => (await drawings(page))[0].style.lineWidth).toBe(3);
  await menu.getByRole('button', { name: '刪除所選畫線', exact: true }).click();
  await expect(menu).toBeHidden();
  await expect.poll(async () => (await drawings(page)).length).toBe(0);
});


test('batch14 A15 chart remains visible with the drawing menu open on a short phone', async ({ page }, info) => {
  await mockDeviceAccount(page); await mockSite(page);
  for (const width of [600, 1440]) {
    await page.setViewportSize({ width, height: width === 600 ? 600 : 900 });
    await page.goto('./?page=chart&symbol=AAPL&tf=1D');
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await page.getByRole('button', { name: '繪圖工具', exact: true }).click();
    const menu = page.locator('.drawing-tool-picker');
    await expect(menu).toBeVisible();
    if (width === 600) expect((await menu.boundingBox())!.height).toBeLessThanOrEqual(241);
    await page.screenshot({ scale: 'css', path: info.outputPath(`pwa-atlas-b14-a-015-${width}.png`) });
  }
});

type Batch44Tick = { label: string; left: number; right: number; width: number };
declare global { interface Window { __batch44SpreadTicks?: (axis: HTMLCanvasElement) => Batch44Tick[] } }

async function observeBatch44SpreadAxis(page: Page) {
  await page.addInitScript(() => {
    const frames = new WeakMap<HTMLCanvasElement, Batch44Tick[]>();
    const isAxis = (ctx: CanvasRenderingContext2D) => ctx.canvas.matches('.rates-time-chart tr:last-child td:nth-child(2) canvas:first-child');
    const proto = CanvasRenderingContext2D.prototype, fill = proto.fillRect, text = proto.fillText;
    proto.fillRect = function(x, y, w, h) {
      if (isAxis(this) && x === 0 && y === 0 && w >= this.canvas.clientWidth && h >= this.canvas.clientHeight) frames.set(this.canvas, []);
      fill.call(this, x, y, w, h);
    };
    proto.fillText = function(label, x, y, maxWidth) {
      if (isAxis(this) && this.textAlign === 'center' && label) {
        const half = this.measureText(label).width / 2;
        const frame = frames.get(this.canvas) ?? [];
        frame.push({ label, left: x - half, right: x + half, width: this.canvas.clientWidth });
        frames.set(this.canvas, frame);
      }
      if (maxWidth === undefined) text.call(this, label, x, y); else text.call(this, label, x, y, maxWidth);
    };
    window.__batch44SpreadTicks = axis => frames.get(axis) ?? [];
  });
}

async function batch44Spread(page: Page) {
  await page.clock.setFixedTime(new Date('2027-01-05T09:00:00Z'));
  await bondSources(page);
  const data = JSON.parse(history);
  const days = Array.from({ length: 158 }, (_, i) => new Date(Date.UTC(2022, 0, 3 + i * 7)).toISOString().slice(0, 10));
  data.asOf = days.at(-1);
  data.weekly = {
    dates: days,
    series: Object.fromEntries(Object.entries(data.weekly.series).map(([key, values]) => [key, (values as (number | null)[]).slice(-days.length)])),
  };
  await page.route('**/report/rates-history.json', route => route.fulfill({ json: data }));
  await observeBatch44SpreadAxis(page);
  await page.goto('./?page=world');
  const band = page.getByRole('region', { name: '美國10年債合理區間' });
  await expect(band.locator('.yield-band-values b')).toHaveCount(3);
  const spread = page.locator('section.rates-card', { has: page.getByRole('heading', { name: /^利差/ }) });
  await spread.getByRole('button', { name: '全部', exact: true }).click();
  return spread;
}

test('batch 44 treasury spread paints legible time-axis endpoints', async ({ page }, info) => {
  for (const width of info.project.name === 'desktop-chromium' ? [390, 1440] : [390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    const spread = await batch44Spread(page);
    const axis = spread.locator('.rates-time-chart tr:last-child td:nth-child(2) canvas').first();
    await expect(axis).toBeVisible();
    await spread.evaluate(node => node.scrollIntoView({ block: 'center' }));
    await settleLayout(page);
    const ticks = () => axis.evaluate(node => window.__batch44SpreadTicks?.(node as HTMLCanvasElement) ?? []);
    await expect.poll(async () => (await ticks()).map(tick => tick.label)).toEqual(expect.arrayContaining([expect.stringMatching(/^2022/), expect.stringMatching(/^2025/)]));
    for (const tick of await ticks()) {
      // Canvas alignment rounds to a half CSS pixel.
      expect(tick.left, `${tick.label} left at ${width}px`).toBeGreaterThanOrEqual(-1);
      expect(tick.right, `${tick.label} right at ${width}px`).toBeLessThanOrEqual(tick.width + 1);
    }
    const band = page.getByRole('region', { name: '美國10年債合理區間' });
    await expect(band.locator('.yield-band-values b')).toHaveText(['3.52%', '5.11%', '6.71%']);
    await expect(band.locator('.yield-band-track')).toBeVisible();
    expect(await band.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
    await batch44G3Picture(page, info, `g3-spread-after-${width}`);
  }
});
