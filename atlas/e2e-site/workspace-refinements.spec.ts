import './touch-targets.scenario';
import { expectInspectionVolume } from '../e2e-support/inspection-format';
import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockDeviceAccount } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { closePanel, openPanel, openStockMenu, searchSymbol } from '../e2e/site-helpers';

test('stock controls share one compact row and the normal chart fills the space above navigation', async ({ page }, testInfo) => {
  test.setTimeout(120000);
  await mockDeviceAccount(page);
  await mockSite(page);
  const sizes: { width: number; height: number; safeTop?: number; safeBottom?: number }[] = testInfo.project.name === 'desktop-chromium'
    ? [{ width: 1440, height: 900 }]
    : [{ width: 390, height: 710 }, { width: 320, height: 640 }, { width: 375, height: 667 }, { width: 390, height: 844, safeTop: 12, safeBottom: 20 }, { width: 844, height: 390 }];
  const measurements = [];
  for (const size of sizes) {
    await page.setViewportSize({ width: size.width, height: size.height });
    await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
    await page.evaluate(({ safeTop = 0, safeBottom = 0 }) => {
      document.documentElement.style.setProperty('--safe-area-inset-top', `${safeTop}px`);
      document.documentElement.style.setProperty('--safe-area-inset-bottom', `${safeBottom}px`);
    }, size);
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    // The quote can wrap the compact header after the candles have loaded.
    await expect(page.getByTestId('header-quote').locator('b')).not.toHaveText('—');
    // Late valuation numbers can also change the header's height. Measure the
    // popover against the settled header, using the exact same plot-height check.
    await expect(page.getByTestId('valuation').locator('dd')).toHaveText(['6.1', '22.6']);
    await settleLayout(page);
    await expect.poll(() => page.locator('.chart-host').evaluate(host =>
      Math.abs(host.getBoundingClientRect().bottom - host.querySelector('.tv-lightweight-charts')!.getBoundingClientRect().bottom),
    )).toBeLessThanOrEqual(1);
    const controls = page.locator('.ws-stock-controls');
    // Phone/tablet: 建議均線 and 波動率 moved from the tab row into the header's 更多 (⋯) menu.
    const compact = await page.getByTestId('stock-more-toggle').isVisible();
    await expect(controls.getByRole('button')).toHaveText(compact ? ['K線', '財務', '價量', '研究'] : ['K線', '財務', '價量', '研究', '建議均線', '波動率']);
    await expect(page.locator('.app-shell')).not.toHaveClass(/chart-focus/);
    // The optional MA display starts off and must not add even an empty row to the plot.
    const maReadout = page.getByTestId('ma-return-readout');
    await expect(maReadout).toBeHidden();
    await settleLayout(page);
    expect(await maReadout.evaluate(el => el.getBoundingClientRect().height)).toBe(0);
    const bounds = await page.evaluate(() => {
      const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
      const buttons = [...document.querySelectorAll('.ws-stock-controls > .stock-tabs > button, .stock-tabs .stock-tab-trigger')].map(button => button.getBoundingClientRect());
      const valuation = box('[data-testid="valuation"]'), help = box('[data-testid="valuation-help-toggle"]');
      const main = document.getElementById('main')!;
      return {
        header: box('.ws-header').height,
        availableHeight: box('.app-shell').height,
        controlRowSpan: Math.max(...buttons.map(button => button.top)) - Math.min(...buttons.map(button => button.top)),
        controlsInsideViewport: buttons.every(button => button.left >= 0 && button.right <= innerWidth),
        helpRightOfValues: help.left >= valuation.right - 1,
        helpAligned: Math.abs((help.top + help.bottom) / 2 - (valuation.top + valuation.bottom) / 2),
        plot: box('.chart-host'), stage: box('.chart-stage'), navigation: box('.site-tabbar'), toolbar: box('.chart-toolbar'),
        mainOverflow: main.scrollHeight - main.clientHeight,
        horizontalOverflow: document.scrollingElement!.scrollWidth - innerWidth,
      };
    });
    expect(bounds.controlRowSpan).toBeLessThanOrEqual(4);
    expect(bounds.controlsInsideViewport).toBe(true);
    expect(bounds.helpRightOfValues).toBe(true);
    expect(bounds.helpAligned).toBeLessThanOrEqual(4);
    expect(bounds.horizontalOverflow).toBeLessThanOrEqual(0);
    // The plot still fills the initial viewport; P/E and the common data footer follow below.
    expect(bounds.mainOverflow).toBeGreaterThan(0);
    if (bounds.navigation.height > 0) {
      // Step 5 header: 50px title row, price row and view tabs, 150px at 390px (was ≤124px with the toolbar under
      // it). The quote line may wrap to a second line on narrower phones.
      expect(bounds.header).toBeLessThanOrEqual(size.width >= 390 ? 152 : 170);
      // The 56px timeframe toolbar is docked between the plot and the site navigation.
      expect(Math.abs(bounds.toolbar.height - 56)).toBeLessThanOrEqual(1);
      expect(Math.abs(bounds.plot.bottom - bounds.toolbar.top)).toBeLessThanOrEqual(2);
      expect(Math.abs(bounds.toolbar.bottom - bounds.navigation.top)).toBeLessThanOrEqual(2);
      expect(bounds.plot.height).toBeGreaterThan(size.height > size.width ? bounds.availableHeight * 0.5 : 40);
      // The chart is the page: legend and plot take at least 60% of a 390×844 viewport.
      if (size.width === 390 && size.height === 844) expect(bounds.stage.height).toBeGreaterThanOrEqual(844 * 0.6);
    }
    const plotHeight = bounds.plot.height;
    await page.getByTestId('valuation-help-toggle').click();
    await expect(page.getByRole('region', { name: '本益比說明', exact: true })).toBeVisible();
    await settleLayout(page);
    await expect.poll(async () => (await page.locator('.chart-host').boundingBox())!.height).toBe(plotHeight);
    await page.keyboard.press('Escape');
    await openStockMenu(page);
    await page.getByTestId('source-info-toggle').click();
    const source = page.getByRole('region', { name: '行情資料說明', exact: true });
    await expect(source).toBeVisible();
    await expect(source.locator('.data-source')).not.toBeEmpty();
    await page.keyboard.press('Escape');
    measurements.push({ ...size, header: bounds.header, plot: plotHeight });
    if (size.width === 390 && size.height === 710)
      await page.screenshot({ path: testInfo.outputPath('compact-normal-chart.png') });
  }
  await testInfo.attach('chart-layout-measurements', { body: JSON.stringify(measurements), contentType: 'application/json' });
});

test('iPad landscape: the desktop stock header keeps the symbol, price and controls apart', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'desktop-chromium', 'Desktop header layout (1100px and wider)');
  await mockDeviceAccount(page);
  await mockSite(page);
  // 1180×820 is iPad Air landscape, where 2330.TW used to sit under the price; 1133 and 1100 are the tighter widths.
  for (const width of [1180, 1133, 1100]) {
    await page.setViewportSize({ width, height: 820 });
    await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
    await expect(page.getByTestId('active-symbol')).toHaveText('2330.TW');
    await expect(page.getByTestId('header-quote').locator('b')).not.toHaveText('—');
    await expect(page.getByTestId('valuation')).toBeVisible();
    await settleLayout(page);
    const layout = await page.evaluate(() => {
      const box = (element: Element) => {
        const { left, right, top, bottom } = element.getBoundingClientRect();
        return { left, right, top, bottom };
      };
      const header = document.querySelector('.ws-header')!;
      return {
        symbol: box(document.querySelector('[data-testid="active-symbol"]')!),
        price: box(document.querySelector('[data-testid="header-quote"]')!),
        parts: [...header.children].map(box),
        overflow: header.scrollWidth - header.clientWidth,
      };
    });
    type Box = typeof layout.symbol;
    const overlap = (a: Box, b: Box) =>
      Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left)) * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
    expect(overlap(layout.symbol, layout.price), `symbol and price at ${width}px`).toBe(0);
    for (let i = 0; i < layout.parts.length; i++)
      for (let j = i + 1; j < layout.parts.length; j++)
        expect(overlap(layout.parts[i]!, layout.parts[j]!), `header parts ${i} and ${j} at ${width}px`).toBe(0);
    expect(layout.overflow, `stock header overflow at ${width}px`).toBeLessThanOrEqual(0);
  }
});

test('report navigation starts without MAs and preserves manually selected per-stock indicators', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto('./?page=screener&group=tw_all');
  await page.getByRole('searchbox', { name: '在群組內篩選' }).fill('台泥');
  await page.locator('.screener-row').click();
  await expect(page.locator('.chart-loading')).toHaveCount(0);
  await expect(page.locator('.indicator-chip')).toHaveCount(0);
  await expect(page.locator('[data-legacy-volume] .indicator-name')).toHaveText('成交量');
  await expect(page.locator('[data-volume-value]')).toHaveText(/^[\d,]+ 張$/);
  await openPanel(page, 'indicators');
  await page.getByLabel('SMA 週期', { exact: true }).fill('13');
  await page.getByRole('button', { name: '新增 SMA', exact: true }).click();
  await closePanel(page);
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 13']);
  await searchSymbol(page, 'NVDA');
  await expect(page.getByTestId('active-symbol')).toHaveText('NVDA');
  await expect(page.locator('.chart-loading')).toHaveCount(0);
  await expect(page.locator('.indicator-chip')).toHaveCount(0);
  await expect(page.locator('[data-volume-value]')).toContainText('股');
  await searchSymbol(page, '1101');
  await expect(page.getByTestId('active-symbol')).toHaveText('1101.TW');
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 13']);
  await page.reload();
  await expect(page.locator('.chart-loading')).toHaveCount(0);
  await expect(page.locator('.indicator-chip .indicator-name')).toHaveText(['SMA 13']);
});

test('stock volume reads as whole Taiwan lots or shares, with exact data in the tooltip', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const samples = [
    ['2330.TW', 29_738_013, '29,738 張', '2.97萬張', '成交量'],
    ['1101.TW', 1_000, '1 張', '1 張', '成交量'],
    ['6488.TWO', 999, '999 股', '999 股', '成交量'],
    ['NVDA', 29_738_013, '29,738,013 股', '2,974萬股', '成交量'],
  ] as const;
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const query = new URL(route.request().url()).searchParams;
    const symbol = query.get('symbol') ?? '';
    const sample = samples.find(row => row[0] === symbol);
    if (!sample || query.get('interval') !== '1d') return route.fallback();
    const response = yahooChart(symbol, '1d');
    const volumes = response.chart.result[0]!.indicators.quote[0]!.volume;
    volumes.fill(2_000, -20);
    volumes[volumes.length - 1] = sample[1];
    await route.fulfill({ json: response });
  });

  for (const [symbol, shares, exact, compact, label] of samples) {
    await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    const legend = page.locator('[data-legacy-volume]');
    await expect(legend.locator('.indicator-name')).toHaveText(label);
    const volume = legend.locator('[data-volume-value]');
    await expectInspectionVolume(page,volume,exact,compact);
    if (symbol.endsWith('.TW')) {
      await expect(volume).toHaveAttribute('title', new RegExp(`^${shares.toLocaleString('zh-TW')} 股 · .*未驗證是否包含零股`));
    } else if (symbol.endsWith('.TWO')) {
      await expect(volume).toHaveAttribute('title', /未驗證是否包含零股/);
    } else {
      await expect(volume).toHaveAttribute('title', /未能驗證為主要市場或全美合併/);
    }
    if (symbol === '6488.TWO') {
      await expect(legend.locator('[data-volume-average]')).toHaveText('2 張');
      await openPanel(page, 'indicators');
      await page.getByLabel('指標類型', { exact: true }).selectOption('Volume');
      await page.getByRole('button', { name: '新增 Volume', exact: true }).click();
      await closePanel(page);
      const explicit = page.locator('[data-indicator-id]');
      await expect(explicit.locator('.indicator-name')).toHaveText('成交量');
      await expect(explicit.locator('[data-indicator-value]')).toHaveText('999 股');
      await expect(explicit.locator('[data-volume-average]')).toHaveText('2 張');
    }
  }
});

test('the bottom of the more-panels sheet stays reachable above the site navigation', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'desktop-chromium', 'Phone sheet layout');
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto('./?page=chart&symbol=NVDA&tf=1D');
  await expect(page.locator('.chart-loading')).toHaveCount(0);
  await openPanel(page, 'settings');
  const debug = page.getByLabel('啟用除錯模式', { exact: true });
  await debug.scrollIntoViewIfNeeded();
  await settleLayout(page);
  await expect.poll(() => page.evaluate(() => document.querySelector('.bottom-sheet')!.getBoundingClientRect().bottom - document.querySelector('.site-tabbar')!.getBoundingClientRect().top)).toBeLessThanOrEqual(1);
  const bounds = await page.evaluate(() => ({
    sheet: document.querySelector('.bottom-sheet')!.getBoundingClientRect().bottom,
    nav: document.querySelector('.site-tabbar')!.getBoundingClientRect().top,
    debug: document.querySelector('[aria-label="啟用除錯模式"]')!.getBoundingClientRect().bottom,
  }));
  expect(bounds.sheet).toBeLessThanOrEqual(bounds.nav + 1);
  expect(bounds.debug).toBeLessThan(bounds.nav);
  await debug.check();
  await expect(debug).toBeChecked();
  await page.screenshot({ path: testInfo.outputPath('sheet-bottom.png') });
  await closePanel(page);
  await expect(page.locator('.site-tabbar').getByRole('button', { name: '市場', exact: true })).toBeVisible();
});
