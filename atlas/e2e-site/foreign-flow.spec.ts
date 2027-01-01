import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { researchFixtureBody } from './research-fixtures';
import { accessEnvelope, DEVICE_USER_ID, SECOND_USER_ID, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { dailyBars, mockSite, yahooChart } from './mocks';
import { restoreViewRange } from '../src/chart/ChartPreferences';
import { expectForeignChartAboveDock, settleLayout } from './layout';
import { closePanel, openPanel } from '../e2e/site-helpers';
import { clickDrawingUtility } from '../e2e/drawing-picker-helper';
import { holdChart } from '../e2e-support/candle-touch';

test.use({ screenshot: 'off' });

const candlePrice = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// A normal quote may be returned without a flow grant; only the separate flow response decides access.
async function mockPublicListedQuote(page: Page) {
  await page.route('**/market-chart?quotes=2330.TW', route => route.fulfill({
    json: { results: { '2330.TW': yahooChart('2330.TW', '1d') }, errors: {} },
  }));
}

async function switchStock(page: Page, symbol: string) {
  await page.getByRole('button', { name: /^切換股票（目前/ }).click();
  const input = page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox');
  await input.fill(symbol);
  await expect(page.locator('.search-results [role="option"]').first()).toBeVisible();
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
}

async function pickFlowTimeframe(page: Page, timeframe: '1D' | '1W' | '1M', isMobile: boolean) {
  // Focus/viewport and the chart dock can be rebuilt when the preceding
  // symbol or period loads. Activate only after the current chart is ready.
  await expect(page.locator('.chart-loading')).toBeHidden();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await settleLayout(page);
  const button = page.getByRole('button', { name: `週期 ${timeframe}`, exact: true });
  if (isMobile) await button.tap();
  else await button.click();
  // An input action can finish without selecting the period. Separate input
  // acknowledgement from the condition being tested (removal of the pane).
  await expect(button).toHaveAttribute('aria-pressed', 'true');
  await expect(page).toHaveURL(new RegExp(`[?&]tf=${timeframe}(?:&|$)`));
}

async function openForeignDetails(flow: ReturnType<Page['getByRole']>) {
  const disclosure = flow.locator('.foreign-flow-disclosure');
  if (await disclosure.isVisible() && await disclosure.getAttribute('aria-expanded') === 'false') {
    if (await disclosure.evaluate(() => navigator.maxTouchPoints > 0)) await disclosure.tap();
    else await disclosure.click();
    await expect(disclosure).toHaveAttribute('aria-expanded', 'true');
  }
}

// On a phone a press on the chart first closes the open details, so close them before using the chart.
async function closeForeignDetails(page: Page, flow: ReturnType<Page['getByRole']>) {
  const disclosure = flow.locator('.foreign-flow-disclosure');
  if (await disclosure.isVisible() && await disclosure.getAttribute('aria-expanded') === 'true') {
    await page.keyboard.press('Escape');
    await expect(disclosure).toHaveAttribute('aria-expanded', 'false');
  }
}

// Project the center of a known fixture candle in the initial chart window.
// Widely separated taps are individual gestures, unlike a sweep of nearby taps
// which can become double-taps and skip entire categories on a narrow screen.
function sessionX(box: { x: number; width: number }, count: number, index: number) {
  const range = restoreViewRange(undefined, count);
  return Math.round(box.x + box.width * (index - range.from + .5) / (range.to - range.from + 1) - 1);
}
test('[foreign-flow] chart dates, signed shares, gaps, touch, recovery and market isolation', async ({ page, isMobile, browserName }) => {
  await page.addInitScript(() => {
    const tracked = window as Window & { __foreignFlowOnlineListeners?: number };
    tracked.__foreignFlowOnlineListeners = 0;
    const add = window.addEventListener;
    window.addEventListener = function (this: Window, ...args: Parameters<typeof add>) {
      add.apply(this, args);
      if (args[0] === 'online') tracked.__foreignFlowOnlineListeners!++;
    } as typeof add;
  });
  const onlineListeners = () => page.evaluate(() =>
    (window as Window & { __foreignFlowOnlineListeners?: number }).__foreignFlowOnlineListeners ?? 0);
  await mockMarketLogin(page);
  await mockSite(page);
  await mockPublicListedQuote(page);
  const symbol = '1240.TWO';
  const bars = dailyBars(symbol);
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  const rowsAt = field(record, 'rows');
  const example = record[rowsAt][1];
  const signed = ['+12,345 張', '-9,876 張', '0 張', '無資料'];
  const expected = new Map<string, { text: string; open: string }>();
  record[rowsAt] = [null];
  for (const [i, bar] of bars.slice(-100).entries()) {
    const date = new Date(bar.time * 1000).toISOString().slice(0, 10);
    expected.set(date, { text: signed[i % 4]!, open: candlePrice.format(bar.open) });
    if (i % 4 === 3) continue;
    const row = structuredClone(example);
    row[field(row, 'date')] = date;
    // Shares, shown in lots (張) of 1,000.
    const value = [12345000, -9876000, 0][i % 4]!;
    const flow = row[field(row, 'foreignExDealer')];
    flow[field(flow, 'buy')] = 20000000 + value;
    flow[field(flow, 'sell')] = 20000000;
    flow[field(flow, 'net')] = value;
    record[rowsAt].push(row);
  }
  const days = [...expected.keys()];
  const ownershipDates = [8, 9, 22, 83].map(i => days[i]!);
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, axes: { foreignShares: ownershipDates }, sources: { tpexShares: { status: 'ok' } },
    stocks: { [symbol]: { foreignShares: { count: 11000000, asOf: days[83], series: [10400000, 10600000, 0, 11000000] } } },
  } }));
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  let requests = 0;
  let listenersBeforeError = 0;
  await page.route('**/research/institutions.json', async route => {
    requests++;
    if (requests === 1) {
      listenersBeforeError = await onlineListeners();
      return route.abort('internetdisconnected');
    }
    return route.fulfill({ json: index });
  });
  await page.route('**/research/institutions/TWO.json', route => {
    expect(route.request().headers().range).toBe(`bytes=2-${1 + Buffer.byteLength(body)}`);
    return route.fulfill({ status: 206, contentType: 'application/json', body });
  });

  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const header = page.getByTestId('ohlc-header');
  await expect(header).toContainText('O ');
  await expect(flow).toContainText('資料無法取得');
  // The pane subscribes to online before it requests, so a reconnect after the error paints is never missed.
  expect(listenersBeforeError).toBeGreaterThan(0);
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect(flow).toContainText('75 日');
  const readout = flow.locator('.foreign-flow-value');
  if (isMobile && await page.locator('.site-tabbar').isVisible()) {
    // The legend must not sit between the plot and the docked timeframe toolbar.
    await expect.poll(() => page.evaluate(() => Math.abs(
      document.querySelector('.chart-host')!.getBoundingClientRect().bottom -
      document.querySelector('.chart-toolbar')!.getBoundingClientRect().top,
    ))).toBeLessThanOrEqual(2);
  }
  if (test.info().project.name === 'mobile-chromium') {
    await test.info().attach('390px 外資日線副圖', { body: await page.screenshot(), contentType: 'image/png' });
  }
  await openForeignDetails(flow);
  await expect(flow.getByTestId('otc-holding-range')).toHaveText(`持股自 ${days[8]} · 缺日不連線`);
  await expect(readout).toHaveText(/資料至 2026-10-07/);
  const plot = page.getByTestId('chart');
  await plot.scrollIntoViewIfNeeded();
  // Use the actual foreign pane, not a fraction of the entire chart: on a short phone
  // the shared time axis occupies a larger fraction and .85 can land on its date labels.
  const foreignCanvas = plot.locator('.tv-lightweight-charts tr:has(td:nth-child(2) canvas)').nth(1)
    .locator('td:nth-child(2) canvas').last();
  await expect(foreignCanvas).toBeVisible();
  await clickDrawingUtility(page, '重設圖表視圖');
  await settleLayout(page);
  await foreignCanvas.scrollIntoViewIfNeeded();
  const toggle = flow.getByRole('button', { name: '總持股趨勢' });
  const total = flow.getByLabel('外資及陸資總持股（張）');
  // The pane's own legend (drawn in the chart) is mirrored for assistive technology.
  const paneLegend = flow.locator('.foreign-pane-readout');
  // The reset button is outside the phone's details card, so pressing it closed the card.
  await openForeignDetails(flow);
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await closeForeignDetails(page, flow);
  for (const [i, ownership, overview] of [[8, '10,400 張', '1.0 萬張'], [65, null, '無紀錄'], [22, '0 張', '0 張'], [83, '11,000 張', '1.1 萬張']] as const) {
    const day = days[i]!, sample = expected.get(day)!;
    // The mobile trend toggle is farther down in the expanded details. Move
    // back to the real plot, not coordinates underneath the fixed dock.
    await foreignCanvas.evaluate(canvas => canvas.scrollIntoView({ block: 'center', inline: 'nearest' }));
    await settleLayout(page);
    const area = (await foreignCanvas.boundingBox())!;
    const x = sessionX(area, bars.length, bars.length - 100 + i);
    const y = area.y + area.height / 2;
    // Batch 23: a phone inspects only while the finger is held (TradingView).
    let held: Awaited<ReturnType<typeof holdChart>> | undefined;
    if (isMobile) {
      expect(await page.evaluate(({ x, y }) => !!document.elementFromPoint(x, y)?.closest('.chart-host'), { x, y })).toBe(true);
      held = await holdChart(page, browserName === 'chromium', { x, y });
    } else await page.mouse.move(x, y);
    await expect(readout).toHaveText(`${day} · ${sample.text}`);
    await expect(header).toContainText(`O ${sample.open}`);
    if (i === 8 && !isMobile) {
      // Hiding and showing the series triggers real native chart reprojections, without
      // touching a different candle. It must inherit the already selected day.
      const startScale = await page.evaluate(() => window.visualViewport?.scale ?? 1);
      for (const pressed of ['false', 'true']) {
        if (isMobile) await toggle.tap();
        else await toggle.press('Enter');
        await expect(toggle).toHaveAttribute('aria-pressed', pressed);
        await settleLayout(page);
      }
      // Consecutive taps toggle the plot, not iPad Safari’s document zoom.
      expect(await page.evaluate(() => window.visualViewport?.scale ?? 1)).toBeCloseTo(startScale, 3);
    }
    await expect(total).toHaveText(ownership === null ? '該交易日無總持股紀錄' : `${day} · ${ownership}`);
    await expect(readout).toHaveText(`${day} · ${sample.text}`);
    await expect(paneLegend).toHaveText(`${day.replaceAll('-', '/')} 外資 ${sample.text} · 持股 ${overview}`);
    if (held) {
      await held.finish();
      // Tapping the cursor away returns every readout to the latest session.
      await expect(readout).toHaveText(/資料至 2026-10-07/);
      if (i === 8) {
        const startScale = await page.evaluate(() => window.visualViewport?.scale ?? 1);
        await openForeignDetails(flow);
        for (const pressed of ['false', 'true']) {
          await toggle.tap();
          await expect(toggle).toHaveAttribute('aria-pressed', pressed);
          await settleLayout(page);
        }
        // Consecutive taps toggle the plot, not iPad Safari’s document zoom.
        expect(await page.evaluate(() => window.visualViewport?.scale ?? 1)).toBeCloseTo(startScale, 3);
        await closeForeignDetails(page, flow);
      }
    }
  }
  if (!isMobile) {
    await page.mouse.move(0, 0);
    await expect(readout).toHaveText(/資料至 2026-10-07/);
  }
  if (!isMobile) {
    // B13 scrolls the real pane back into view after the expanded holdings
    // control. Obtain its current bounds, not the pre-scroll coordinates.
    await foreignCanvas.evaluate(canvas => canvas.scrollIntoView({ block: 'center', inline: 'nearest' }));
    await settleLayout(page);
    const area = (await foreignCanvas.boundingBox())!;
    const x = area.x + area.width * .4, y = area.y + area.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.wheel(0, -160);
    await page.mouse.down();
    await page.mouse.move(x + 40, y, { steps: 8 });
    await page.mouse.up();
    await page.mouse.move(x + 20, y);
    await expect.poll(async () => expected.has((await readout.innerText()).split(' · ')[0]!)).toBe(true);
    const [day, value] = (await readout.innerText()).split(' · ');
    const sample = expected.get(day!)!;
    expect(value).toBe(sample.text);
    await expect(header).toContainText(`O ${sample.open}`);
  }
  await pickFlowTimeframe(page, '1W', isMobile);
  await expect(paneLegend).toContainText('外資（週）');
  await pickFlowTimeframe(page, '1M', isMobile);
  await expect(paneLegend).toContainText('外資（月）');
  await switchStock(page, '2330.TW');
  // The ticker appears before the listed stock and fixed dock have settled.
  // Prove this is the new stock's daily chart and that its pane was mounted.
  await expect(header).toContainText(`O ${candlePrice.format(dailyBars('2330.TW').at(-1)!.open)}`);
  await expect(flow).toBeVisible();
  await expect(page.getByRole('dialog', { name: '搜尋股票' })).toBeHidden();
  await pickFlowTimeframe(page, '1W', isMobile);
  await expect(flow).toContainText('授權待確認');
  await pickFlowTimeframe(page, '1D', isMobile);
  await expect(flow).toBeVisible();
  await openForeignDetails(flow);
  await expect(flow).toContainText('授權待確認');
  await expect(flow.getByRole('link', { name: '證交所日報' })).toBeVisible();
  await switchStock(page, 'NVDA');
  await expect(flow).toHaveCount(0);
  await expect(header).toContainText('O ');
  expect(requests).toBe(2);
});

test('[foreign-flow] a delayed OTC range respects the active stock and selected candle', async ({ page, isMobile, browserName }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const shard = researchFixtureBody('institutions/TWO.json');
  const ranges = index.storage.markets.TWO.records;
  const first = '1240.TWO';
  const second = '1259.TWO';
  // Put the synthetic candles on the dates in the frozen public records.
  const shift = 14 * 86400;
  await page.route('**/market-chart?**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.get('symbol') !== second) return route.fallback();
    const chart = yahooChart(second, params.get('interval') ?? '1d');
    const data = chart.chart.result[0]!;
    data.timestamp = data.timestamp.map(time => time + shift);
    data.meta.regularMarketTime += shift;
    return route.fulfill({ json: chart });
  });
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  const pending = new Map<string, () => Promise<void>>();
  await page.route('**/research/institutions/TWO.json', route => {
    const symbol = [first, second].find(symbol => {
      const [offset, length] = ranges[symbol];
      return route.request().headers().range === `bytes=${offset}-${offset + length - 1}`;
    })!;
    const [offset, length] = ranges[symbol];
    pending.set(symbol, () => route.fulfill({ status: 206, contentType: 'application/json', body: shard.subarray(offset, offset + length) }));
  });

  await page.goto(`./?page=chart&symbol=${first}&tf=1D`);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect.poll(() => pending.has(first)).toBe(true);
  await switchStock(page, second);
  await expect.poll(() => pending.has(second)).toBe(true);
  // Wait for the new stock's price series, not only its concurrent research request.
  await expect(page.getByTestId('ohlc-header')).toContainText(`O ${candlePrice.format(dailyBars(second).at(-1)!.open)}`);
  await pending.get(first)!();
  const flow = page.getByRole('region', { name: '外資買賣超' });
  await expect(flow).toContainText('載入中');
  const plot = page.getByTestId('chart');
  await plot.scrollIntoViewIfNeeded();
  const canvas = plot.locator('.tv-lightweight-charts tr:has(td:nth-child(2) canvas)').first()
    .locator('td:nth-child(2) canvas').last();
  const box = (await canvas.boundingBox())!;
  const bars = dailyBars(second), indexOfDay = bars.length - 61;
  const bar = bars[indexOfDay]!, day = new Date((bar.time + shift) * 1000).toISOString().slice(0, 10);
  const x = sessionX(box, bars.length, indexOfDay), y = box.y + box.height / 2;
  const header = page.getByTestId('ohlc-header');
  // Batch 23: a phone inspects while the finger stays down (TradingView).
  const held = isMobile ? await holdChart(page, browserName === 'chromium', { x, y }) : undefined;
  if (!isMobile) await page.mouse.move(x, y);
  await expect(header).toContainText(`O ${candlePrice.format(bar.open)}`);
  await pending.get(second)!();
  const readout = flow.locator('.foreign-flow-value');
  await expect(flow).toContainText('資料自 2026-10-20 · 買賣超資料至 2026-10-22 · 2 日');
  if (held) {
    // Keyboard, not a second finger, while the first one is still held.
    const disclosure = flow.locator('.foreign-flow-disclosure');
    if (await disclosure.isVisible() && await disclosure.getAttribute('aria-expanded') === 'false') {
      await disclosure.focus(); await disclosure.press('Enter');
      await expect(disclosure).toHaveAttribute('aria-expanded', 'true');
    }
  } else await openForeignDetails(flow);
  await expect(readout).toHaveText(`${day} · 無資料`);
  if (held) {
    // The card closes first and leaves the cursor; the next tap puts the cursor away.
    await closeForeignDetails(page, flow);
    await held.finish({ x, y: box.y + box.height * .3 });
    await expect(readout).not.toHaveText(`${day} · 無資料`);
  }

});

test('[foreign-flow] indicator can be hidden per stock and the latest holding reports its own date', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await mockPublicListedQuote(page);
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const shard = researchFixtureBody('institutions/TWO.json');
  const symbol = '1240.TWO';
  const [offset, length] = index.storage.markets.TWO.records[symbol];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body: shard.subarray(offset, offset + length),
  }));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, sources: { tpex: { status: 'stale' } }, stocks: {
      [symbol]: { foreign: { pct: 0, asOf: '2026-10-06' } },
    },
  } }));
  let listedFlowReads = 0;
  await page.route('**/research/institutions/TW.json', route => { listedFlowReads++; return route.abort(); });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  await expect(flow).toContainText('0.00%（2026-10-06，較舊快照）');
  const control = page.getByRole('checkbox', { name: '外資買賣超（日線副圖）' });
  if (!await control.isVisible()) await page.locator('.chart-toolbar').getByRole('button', { name: '管理指標', exact: true }).click();
  await expect(control).toBeChecked();
  await control.uncheck();
  await expect(flow).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(flow).toHaveCount(0);
  await page.setViewportSize({ width: 375, height: 844 });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await openForeignDetails(flow);
  await expect(flow).toContainText('授權待確認');
  await expect(flow.getByRole('link', { name: '證交所日報' })).toBeVisible();
  await expect(flow.getByRole('link', { name: '查官方外資持股' })).toBeVisible();
  await expect(flow).not.toContainText('0.00%');
  const listedGeometry = async () => {
    await settleLayout(page);
    return page.evaluate(() => {
      const ohlc = document.querySelector('[data-testid="ohlc-header"]')!.getBoundingClientRect();
      const host = document.querySelector('.chart-host')!.getBoundingClientRect();
      const candle = document.querySelector('.chart-host .tv-lightweight-charts tr td:nth-child(2) canvas')!.getBoundingClientRect();
      const toolbar = document.querySelector('.chart-toolbar')!.getBoundingClientRect();
      const legend = [...document.querySelectorAll('.foreign-flow')].find(el => el.getBoundingClientRect().height > 0);
      return {
        candleOffset: candle.top - ohlc.top, candleHeight: candle.height,
        toolbarGap: toolbar.top - host.bottom, sourceAfterToolbar: !!legend && legend.getBoundingClientRect().top >= toolbar.bottom - 1,
      };
    });
  };
  const listed = await listedGeometry();
  expect(listed.sourceAfterToolbar).toBe(true);
  expect(Math.abs(listed.toolbarGap)).toBeLessThanOrEqual(2);
  await openPanel(page, 'indicators');
  await control.uncheck();
  await closePanel(page);
  await expect(flow).toHaveCount(0);
  const noListed = await listedGeometry();
  expect(Math.abs(listed.candleOffset - noListed.candleOffset)).toBeLessThanOrEqual(1);
  expect(Math.abs(listed.candleHeight - noListed.candleHeight)).toBeLessThanOrEqual(1);
  expect(listedFlowReads).toBe(0);
});

test('[foreign-flow] OTC compact loading/error and native legend do not reflow through hover and latest', async ({ page, isMobile, browserName }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const symbol = '1240.TWO';
  const bars = dailyBars(symbol).slice(-100);
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  const rowsAt = field(record, 'rows');
  const example = record[rowsAt][1];
  const day = (time: number) => new Date(time * 1000).toISOString().slice(0, 10);
  // Preserve the real OTC record envelope. Simulate a recorded zero and explicitly
  // absent days separately so a false zero cannot satisfy the unreadable-data case.
  record[rowsAt] = [null, ...bars.slice(0, -1).map((bar, i) => {
    const row = structuredClone(example);
    row[field(row, 'date')] = day(bar.time);
    const shares = [123456789, -98765432, 0][i % 3]!;
    const flow = row[field(row, 'foreignExDealer')];
    flow[field(flow, 'buy')] = 100000000 + shares;
    flow[field(flow, 'sell')] = 100000000;
    flow[field(flow, 'net')] = shares;
    return row;
  })];
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  let indexReads = 0;
  let failFirst!: () => void;
  await page.route('**/research/institutions.json', route => {
    if (indexReads++ > 0) return route.fulfill({ json: index });
    return new Promise<void>((resolve, reject) => {
      failFirst = () => { void route.abort('internetdisconnected').then(resolve, reject); };
    });
  });
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body,
  }));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, sources: { tpex: { status: 'stale' } }, stocks: {
      [symbol]: { foreign: { pct: 0, asOf: '2026-10-06' } },
    },
  } }));

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect.poll(() => !!failFirst).toBe(true);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const disclosure = flow.getByRole('button', { name: /外資明細/ });
  const details = flow.locator('.foreign-flow-details');
  const plot = page.getByTestId('chart');
  const readout = details.locator('.foreign-flow-value');
  const widths = [320, 375, 390] as const;
  const leavePlot = async () => {
    // Recovery can scroll the chart under (1, 1), so leave the actual chart
    // for a hit-tested point on the fixed site navigation rather than a
    // coordinate that may now be a valid historical K-line hover.
    const nav = (await page.locator('.site-tabbar').boundingBox())!;
    const point = { x: nav.x + nav.width / 4, y: nav.y + nav.height / 2 };
    const outside = await page.evaluate(({ x, y }) => {
      const target = document.elementFromPoint(x, y);
      return !!target?.closest('.site-tabbar') && !target.closest('.chart-host');
    }, point);
    expect(outside).toBe(true);
    await page.mouse.move(point.x, point.y);
  };
  const starting = new Map<string, { flowHeight: number; plotTop: number; plotHeight: number }>();
  async function collapsed() {
    await expect(disclosure).toHaveAttribute('aria-expanded', 'false');
    await expect(details).toBeHidden();
    await expect(disclosure).toBeVisible();
    await settleLayout(page);
    return disclosure.evaluate(button => {
      const wrapper = button.closest('.foreign-flow')!;
      const box = wrapper.getBoundingClientRect();
      const buttonBox = button.getBoundingClientRect();
      const chart = document.querySelector('[data-testid="chart"]')!;
      // The inspection text can wrap differently for each candle. Its floating
      // box is not a layout landmark; measure the real price canvas instead.
      const workspace = chart.closest('.main-workspace')!.getBoundingClientRect();
      const pricePane = chart.querySelector('tr:first-child td:nth-child(2) canvas')!.getBoundingClientRect();
      const walker = document.createTreeWalker(button, NodeFilter.SHOW_TEXT);
      const textRows: DOMRect[] = [];
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent?.trim() || getComputedStyle(node.parentElement!).clipPath !== 'none') continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        textRows.push(...[...range.getClientRects()].filter(rect => rect.width > 1 && rect.height > 1));
      }
      const native = wrapper.querySelector('.foreign-pane-readout[data-native-pane]') !== null;
      const pane = document.querySelector('[data-atlas-pane="foreign"]')?.getBoundingClientRect();
      return {
        native, sourceAtNativePane: !!pane && buttonBox.top >= pane.top - 1 && buttonBox.bottom <= pane.bottom + 1,
        flowHeight: box.height,
        plotTop: pricePane.top - workspace.top, plotHeight: pricePane.height,
        horizontalOverflow: document.scrollingElement!.scrollWidth - innerWidth,
        inlineOverflow: button.scrollWidth - button.clientWidth,
        clippedText: Math.max(0, ...textRows.map(row => Math.max(row.right - buttonBox.right, buttonBox.left - row.left))),
        textSpread: Math.max(...textRows.map(row => row.top)) - Math.min(...textRows.map(row => row.top)),
      };
    });
  }
  async function checkCollapsed(width: number) {
    const current = await collapsed();
    const state = width + ':' + current.native;
    const baseline = starting.get(state);
    expect(current.flowHeight).toBeLessThanOrEqual(46);
    expect(current.plotHeight).toBeGreaterThan(0);
    if (current.native) expect(current.sourceAtNativePane).toBe(true);
    expect(current.horizontalOverflow).toBeLessThanOrEqual(0);
    expect(current.inlineOverflow).toBeLessThanOrEqual(1);
    expect(current.clippedText).toBeLessThanOrEqual(1);
    expect(current.textSpread).toBeLessThanOrEqual(5);
    if (baseline) {
      expect(Math.abs(current.flowHeight - baseline.flowHeight)).toBeLessThanOrEqual(1);
      expect(Math.abs(current.plotTop - baseline.plotTop)).toBeLessThanOrEqual(1);
      expect(Math.abs(current.plotHeight - baseline.plotHeight)).toBeLessThanOrEqual(1);
    } else starting.set(state, current);
  }

  for (const width of widths) {
    await page.setViewportSize({ width, height: 844 });
    await expect(disclosure).toContainText(/讀取中|載入中/);
    await checkCollapsed(width);
  }
  failFirst();
  await expect(disclosure).toContainText(/無資料|無法取得/);
  for (const width of widths) {
    await page.setViewportSize({ width, height: 844 });
    await checkCollapsed(width);
  }
  // The compact state never exposes actions; the expanded state remains operable.
  await disclosure.focus();
  await disclosure.press('Enter');
  await expect(disclosure).toHaveAttribute('aria-expanded', 'true');
  await expect(details.getByRole('button', { name: '重試', exact: true })).toBeVisible();
  await expect(details).toContainText('資料無法取得');
  await details.getByRole('button', { name: '重試', exact: true }).click();
  await expect(details).toContainText('99 日');
  await expect(readout).toHaveText(`資料至 ${day(bars.at(-2)!.time)} · 0 張`);
  await disclosure.press('Space');
  await expect(disclosure).toHaveAttribute('aria-expanded', 'false');

  // Before the first gesture, a missing current session uses the latest known value.
  await expect(flow.locator('.foreign-pane-readout')).toHaveText('資料日 2026/10/07 外資 0 張');
  for (const width of widths) {
    await page.setViewportSize({ width, height: 844 });
    if (width === widths[0]) {
      const before = await page.evaluate(() => ({
        mainScrollTop: document.querySelector('.site-main')?.scrollTop,
        oldPointInsideChart: !!document.elementFromPoint(1, 1)?.closest('.chart-host'),
      }));
      await test.info().attach('chart recovery scroll and former exit coordinate', { body: JSON.stringify(before), contentType: 'application/json' });
    }
    await leavePlot();
    if (!isMobile) await expect(flow.locator('.foreign-pane-readout')).toHaveText('資料日 2026/10/07 外資 0 張');
    await expect(disclosure).not.toContainText('末筆無資料');
    await expect(disclosure).toHaveAccessibleName(/0\.00%/);
    await expect(disclosure).toHaveAccessibleName(/舊/);
    await checkCollapsed(width);
    const foreignCanvas = plot.locator('.tv-lightweight-charts tr:has(td:nth-child(2) canvas)').nth(1)
      .locator('td:nth-child(2) canvas').last();
    await foreignCanvas.scrollIntoViewIfNeeded();
    const box = (await foreignCanvas.boundingBox())!;
    const y = box.y + box.height / 2;
    const headline = await disclosure.innerText();
    const signed = [/\+123,457 張$/, /-98,765 張$/, / · 0 張$/];
    const found = new Set<RegExp>();
    // Batch 23: a phone reads by holding a finger and dragging it (TradingView).
    const held = isMobile ? await holdChart(page, browserName === 'chromium', { x: box.x + box.width * .35, y }) : undefined;
    for (let x = box.x + box.width * .35; found.size < signed.length && x < box.x + box.width * .70; x++) {
      if (held) await held.move({ x, y }); else await page.mouse.move(x, y);
      await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => resolve())));
      const text = await readout.textContent() ?? '';
      for (const match of signed) if (!found.has(match) && match.test(text)) {
        found.add(match);
        // The amount under the crosshair is drawn in the pane; the compact row never reflows.
        await expect(flow.locator('.foreign-pane-readout')).toHaveText(text.slice(0, 10).replaceAll('-', '/') + ' 外資 ' + text.split(' · ')[1]);
        await expect(disclosure).toHaveText(headline, { useInnerText: true });
        await checkCollapsed(width);
      }
    }
    await held?.finish();
    expect(found.size).toBe(signed.length);
    await disclosure.click();
    await expect(details.getByRole('link', { name: '櫃買中心 · 外資買賣超' })).toBeVisible();
    await expect(details.getByRole('link', { name: '外資及陸資持股比例' })).toBeVisible();
    const detailBounds = (await details.boundingBox())!;
    expect(detailBounds.x).toBeGreaterThanOrEqual(0);
    expect(detailBounds.x + detailBounds.width).toBeLessThanOrEqual(width + 1);
    await expect(details).toContainText('每日淨買賣張數（不含外資自營商）');
    await expect(details).toContainText('2026-10-06，較舊快照');
    await expect(details).toContainText(`資料自 ${day(bars[0]!.time)} · 買賣超資料至 ${day(bars.at(-2)!.time)} · 99 日`);
    await expect(details.locator('.foreign-flow-value')).toContainText(/\d{4}-\d{2}-\d{2} · (?:無資料|[+\-\d,]+ 張)/);
    await disclosure.click();
    await checkCollapsed(width);
    await leavePlot();
    // Changing timeline or viewport must not reopen the panel.
    await expect(disclosure).toHaveAttribute('aria-expanded', 'false');
  }
  expect(indexReads).toBe(2);
});


test('[foreign-flow] enabling OTC pane preserves candle dates and keeps native source and dock visible at 375 and 390px', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const symbol = '2745.TWO';
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  record[field(record, 'symbol')] = symbol;
  const rowsAt = field(record, 'rows');
  const example = record[rowsAt][1];
  record[rowsAt] = [null, ...dailyBars(symbol).slice(-30).map(bar => {
    const row = structuredClone(example);
    row[field(row, 'date')] = new Date(bar.time * 1000).toISOString().slice(0, 10);
    return row;
  })];
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body,
  }));

  await page.setViewportSize({ width: 375, height: 844 });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const header = page.getByTestId('ohlc-header');
  const plot = page.getByTestId('chart');
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const disclosure = flow.getByRole('button', { name: /外資明細/ });
  const control = page.getByRole('checkbox', { name: '外資買賣超（日線副圖）' });
  const pane = (i: number) => plot.locator('.tv-lightweight-charts tr:has(td:nth-child(2) canvas)').nth(i)
    .locator('td:nth-child(2) canvas').last();
  await expect(header).toContainText('O ');
  const setForeign = async (enabled: boolean) => {
    // Use the chart's direct indicator control instead of traversing 更多 on
    // every toggle. The actual checkbox, layout, gestures and limits stay the same.
    await page.locator('.chart-toolbar').getByRole('button', { name: '管理指標', exact: true }).click();
    await expect(control).toBeVisible();
    if (enabled) await control.check();
    else await control.uncheck();
    await closePanel(page);
    if (enabled) {
      await expect(disclosure).toHaveAttribute('aria-expanded', 'false');
      await expect(pane(1)).toBeVisible();
    } else await expect(flow).toHaveCount(0);
  };
  const geometry = async () => {
    await settleLayout(page);
    return pane(0).evaluate(canvas => {
      const rect = canvas.getBoundingClientRect();
      const host = canvas.closest('.chart-host')!;
      const headerBox = document.querySelector('[data-testid="ohlc-header"]')!.getBoundingClientRect();
      const toolbar = document.querySelector('.chart-toolbar')!.getBoundingClientRect();
      const disclosure = document.querySelector('.foreign-flow-disclosure')?.getBoundingClientRect();
      const flowPane = host.querySelector('[data-atlas-pane="foreign"]')?.getBoundingClientRect();
      const nav = document.querySelector('.site-tabbar')!.getBoundingClientRect();
      return {
        paneY: rect.top - headerBox.top,
        paneH: rect.height,
        toolbarGap: toolbar.top - host.getBoundingClientRect().bottom,
        // Batch 21: the readout is now inside the price pane instead of
        // pushing the canvas below a dedicated header. Retain containment.
        readoutInsidePrice: headerBox.top >= rect.top - 1 && headerBox.bottom <= rect.bottom + 1
          && getComputedStyle(document.querySelector('.chart-plot-frame > .chart-overlay')!).position === 'absolute',
        controlsAfterPlot: toolbar.top >= rect.bottom,
        sourceInsideFlow: !disclosure || !!flowPane && disclosure.top >= flowPane.top - 1 && disclosure.bottom <= flowPane.bottom + 1,
        dockBeforeNav: toolbar.bottom <= nav.top + 1,
        overflow: document.scrollingElement!.scrollWidth - innerWidth,
      };
    });
  };
  const visibleBars = async () => {
    const canvas = pane(0);
    await canvas.scrollIntoViewIfNeeded();
    const box = (await canvas.boundingBox())!;
    // Scrolling can leave the pointer resting over the plot (the browser then
    // hovers whatever bar is under it), possibly the very bar sampled first.
    // Park it on the price axis so every sample starts from the resting header.
    await page.mouse.move(box.x + box.width + 10, box.y + box.height / 2);
    await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
    const sampled: string[] = [];
    for (const fraction of [.18, .40, .62]) {
      const prior = await header.innerText();
      const x = box.x + box.width * fraction, y = box.y + box.height / 2;
      // Use hover in each viewport (this listens to crosshair movement, not
      // clicks). Actual touch is separately exercised by the compact test.
      await page.mouse.move(x, y);
      await expect(header).not.toHaveText(prior);
      sampled.push((await header.innerText()).replace(/\s+/g, ' ').trim());
    }
    return sampled;
  };

  for (const width of [375, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await setForeign(false);
    const without = await geometry();
    const before = await visibleBars();
    await setForeign(true);
    await expect.poll(async () => (await geometry()).sourceInsideFlow).toBe(true);
    const withFlow = await geometry();
    await test.info().attach(`2745.TWO ${width}px main pane bounds`, {
      body: JSON.stringify({ disabled: without, enabled: withFlow }),
      contentType: 'application/json',
    });
    expect(Math.abs(withFlow.paneY - without.paneY)).toBeLessThanOrEqual(1);
    expect(Math.abs(withFlow.toolbarGap)).toBeLessThanOrEqual(2);
    expect(withFlow.readoutInsidePrice).toBe(true);
    expect(withFlow.controlsAfterPlot).toBe(true);
    // The fixed viewport is shared among natives panes, not expanded behind the
    // site nav. Adding one must leave a usable majority for prices.
    expect(withFlow.paneH).toBeGreaterThan(without.paneH * .7);
    expect(withFlow.sourceInsideFlow).toBe(true);
    expect(withFlow.dockBeforeNav).toBe(true);
    expect(withFlow.overflow).toBeLessThanOrEqual(0);
    expect(await visibleBars()).toEqual(before);
    await setForeign(false);
    const restored = await geometry();
    expect(Math.abs(restored.paneY - without.paneY)).toBeLessThanOrEqual(1);
    expect(Math.abs(restored.paneH - without.paneH)).toBeLessThanOrEqual(1);
    expect(await visibleBars()).toEqual(before);
    if (width === 375) {
      // A user choosing another range while the pane is open must keep that
      // new range when the pane closes, not jump back to its initial snapshot.
      await setForeign(true);
      await clickDrawingUtility(page, '放大圖表');
      await settleLayout(page);
      const chosen = await visibleBars();
      expect(chosen).not.toEqual(before);
      await setForeign(false);
      await settleLayout(page);
      expect(await visibleBars()).toEqual(chosen);
    } else {
      // Mobile WebKit does not support Playwright mouse.wheel. Scroll the
      // same page container to the disclosure following the native date row.
      await setForeign(true);
      await page.locator('.foreign-flow-disclosure').scrollIntoViewIfNeeded();
      await expectForeignChartAboveDock(page);
    }
  }
});

test('[foreign-flow] a reconnect before the failed request settles is not lost or duplicated', async ({ page }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const symbol = '1240.TWO';
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const [offset, length] = index.storage.markets.TWO.records[symbol];
  const shard = researchFixtureBody('institutions/TWO.json');
  let requests = 0;
  let abortFirst: (() => Promise<void>) | undefined;
  await page.route('**/research/institutions.json', route => {
    if (++requests === 1) {
      abortFirst = () => route.abort('internetdisconnected');
      return;
    }
    return route.fulfill({ json: index });
  });
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body: shard.subarray(offset, offset + length),
  }));
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  await expect.poll(() => !!abortFirst).toBe(true);
  await page.evaluate(() => {
    window.dispatchEvent(new Event('online'));
    window.dispatchEvent(new Event('online'));
  });
  expect(requests).toBe(1); // Never replace a live request solely because connectivity returned.
  await abortFirst!();
  await expect(flow).toContainText('目前 K 線區間無資料');
  expect(requests).toBe(2);
});

test('[foreign-flow] official total shares use the existing pane and keep dates and units independent', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await mockPublicListedQuote(page);
  const symbol = '1240.TWO';
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const shard = JSON.parse(researchFixtureBody('institutions/TWO.json').toString());
  const spec = index.storage.markets.TWO;
  const record = shard[0]!;
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  const rowsAt = field(record, 'rows');
  const example = record[rowsAt][1];
  const dates = dailyBars(symbol).slice(-4).map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10));
  record[rowsAt] = [null, ...dates.map(date => {
    const row = structuredClone(example);
    row[field(row, 'date')] = date;
    return row;
  })];
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({
    status: 206, contentType: 'application/json', body,
  }));
  let mode: 'consecutive' | 'single' | 'isolated' = 'consecutive';
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1,
    axes: { foreignShares: dates },
    sources: { tpex: { status: 'ok' }, tpexShares: { status: 'stale' } },
    stocks: { [symbol]: {
      foreign: { pct: 18.23, asOf: dates[2] },
      foreignShares: { count: 1040103000, asOf: dates[3], series: mode === 'single' ? [null, null, null, 1040103000]
        : mode === 'isolated' ? [0, null, null, 1040103000] : [0, null, 1000000000, 1040103000] },
    } },
  } }));
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const disclosure = flow.getByRole('button', { name: /外資明細/ });
  await expect(flow).toContainText('18.23%');
  if (await disclosure.isVisible()) await disclosure.click();
  await expect(flow.locator('.foreign-flow-value')).toHaveText(/^\d{4}-\d{2}-\d{2} · /);
  const rows = page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');
  const panes = await rows.count();
  expect(panes).toBeGreaterThan(1);
  const pricePane = rows.first().locator('td:nth-child(2)');
  const before = await pricePane.boundingBox();
  const toggle = flow.getByRole('button', { name: '總持股趨勢' });
  // The trend is shown without a click.
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  const readout = flow.getByLabel('外資及陸資總持股（張）');
  await expect(readout).toHaveText(`${dates[3]} · 1,040,103 張`);
  await expect(flow.locator('.foreign-pane-readout')).toContainText('持股 104.0 萬張');
  await readout.press('ArrowLeft');
  await expect(readout).toHaveText(`${dates[2]} · 1,000,000 張`);
  await expect(flow.locator('.foreign-flow-value')).toContainText(dates[2]!);
  await readout.press('ArrowLeft');
  await expect(readout).toHaveText(`${dates[0]} · 0 張`);
  await expect(rows).toHaveCount(panes);
  expect(await pricePane.boundingBox()).toMatchObject({ width: before!.width, height: before!.height });
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await expect(flow.getByLabel('外資及陸資總持股（張）')).toHaveCount(0);
  await expect(flow.locator('.foreign-pane-readout')).not.toContainText('持股');
  await expect(flow).toContainText(`1,040,103 張（${dates[3]}，較舊快照）`);
  await expect(rows).toHaveCount(panes);
  expect(await pricePane.boundingBox()).toMatchObject({ width: before!.width, height: before!.height });

  mode = 'single';
  await page.reload();
  await expect(flow).toContainText('目前區間不足兩筆快照，尚無趨勢');
  await expect(toggle).toHaveCount(0);
  mode = 'isolated';
  await page.reload();
  await expect(flow).toContainText('快照之間有缺漏，尚無連續趨勢');
  await expect(toggle).toHaveCount(0);
  await switchStock(page, '2330.TW');
  await expect(flow).toContainText('授權待確認');
  await expect(flow.getByRole('link', { name: '證交所日報' })).toBeVisible();
  await expect(flow).not.toContainText('1,040,103');
});

// Observe the personal endpoint directly; quotes are an independent feed.
async function openPersonalChart(page: Page) {
  await page.route('**/market-chart?quotes=*', route => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes')!.split(',');
    return route.fulfill({ json: { listedFlow: true, errors: {},
      results: Object.fromEntries(symbols.map(symbol => [symbol, yahooChart(symbol, '1d')])) } });
  });
  await Promise.all([
    page.waitForResponse('**/market-chart?listedFlow=2330.TW'),
    page.goto('./?page=chart&symbol=2330.TW&tf=1D'),
  ]);
}

test('[foreign-flow] private listed net shares and ownership share a pane, not the public research cache', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2330.TW';
  const dates = dailyBars(symbol).slice(-4).map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10));
  const requests: string[] = [];
  const leaks: string[] = [];
  page.on('request', req => {
    if (/finmindtrade\.com|research\/institutions|tw-chips[./]/.test(req.url())) leaks.push(new URL(req.url()).pathname);
  });
  await page.route('**/market-chart?listedFlow=*', route => {
    const query = new URL(route.request().url()).searchParams;
    const stock = query.get('listedFlow')!;
    requests.push(stock);
    expect([...query.keys()]).toEqual(['listedFlow']);
    expect(route.request().headers()['x-atlas-token']).toBe('test-token');
    if (stock !== symbol) return route.fulfill({ status: 403, json: { status: 'denied' } });
    return route.fulfill({ json: { symbol, status: 'ok',
      flow: [{ date: dates[0], net: -1100000 }, { date: dates[2], net: 0 }, { date: dates[3], net: 3289000 }],
      holdings: dates.map((date, i) => ({ date, count: (80100 + i) * 1000, pct: 3.2 })) } });
  });
  await openPersonalChart(page);
  const region = page.getByRole('region', { name: '外資買賣超' });
  await expect(region).toContainText('3.20%');
  await expect(region.locator('.foreign-flow-disclosure')).toHaveAttribute('aria-label', new RegExp(`\\+3,289 張（${dates[3]!.slice(5).replace('-', '/')}）`));
  await openForeignDetails(region);
  await expect(region).toContainText('FinMind · 臺灣證券交易所（TWSE）· 僅供本人研究');
  await expect(region).toContainText('資料至 ' + dates[3]);
  const summary = region.getByTestId('listed-flow-summary');
  await expect(summary).toContainText('資料至 ' + dates[3] + ' · 3 日 · 持股 3.20%');
  await expect(region.locator('.foreign-flow-details').getByText(/資料至/)).toHaveCount(1);
  const panes = page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');
  await expect(panes).toHaveCount(3); // price, paired flow/holding, separate volume
  const flow = region.locator('.foreign-flow-value');
  await expect(flow).toHaveText(dates[3] + ' · +3,289 張');
  await expect(region.getByRole('button', { name: '總持股趨勢' })).toHaveAttribute('aria-pressed', 'true');
  const total = region.getByLabel('外資總持股（張）');
  await expect(total).toHaveText(dates[3] + ' · 80,103 張');
  await expect(region.locator('.foreign-pane-readout')).toHaveText(`${dates[3]!.replaceAll('-', '/')} 外資 +3,289 張 · 持股 8.0 萬張（3.20%）`);
  await expect(panes).toHaveCount(3); // price, paired flow/holding, separate volume
  for (const [i, amount] of [[2, '0 張'], [1, '無資料'], [0, '-1,100 張']] as const) {
    await total.press('ArrowLeft');
    await expect(total).toHaveText(dates[i] + ' · 80,10' + i + ' 張');
    await expect(flow).toHaveText(dates[i] + ' · ' + amount);
    await expect(region.locator('.foreign-pane-readout')).toHaveText(`${dates[i]!.replaceAll('-', '/')} 外資 ${amount} · 持股 8.0 萬張`);
  }
  await page.getByRole('button', { name: '週期 1W', exact: true }).click();
  await expect(region.locator('.foreign-pane-readout')).toContainText('2026/10/05 外資（週）');
  await expect(panes).toHaveCount(2); // price with volume, paired flow/holding
  await page.getByRole('button', { name: '週期 1M', exact: true }).click();
  await expect(region.locator('.foreign-pane-readout')).toContainText('2026/10 外資（月）');
  await expect(panes).toHaveCount(2);
  for (const tf of ['5m', '15m', '30m', '1H']) {
    await page.getByRole('button', { name: '週期 ' + tf, exact: true }).click();
    await expect(region).toHaveCount(0);
    await expect(page.getByText('外資買賣超僅提供日線')).toHaveCount(0);
    await expect(region.getByRole('link', { name: '證交所日報' })).toHaveCount(0);
  }
  expect(requests).toEqual([symbol]);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(region).toContainText('3.20%');
  await switchStock(page, '2317.TW');
  await expect.poll(() => requests.at(-1)).toBe('2317.TW');
  await expect(region).toContainText('授權待確認');
  await expect(region).not.toContainText('80,103');
  await expect(region.locator('.foreign-pane-readout')).toHaveCount(0);
  await expect(page.getByTestId('chart').locator('[data-atlas-pane="foreign"]')).toHaveCount(0);
  // A compact stock chart keeps its ordinary volume pane even without access
  // to private foreign data. No foreign pane or values may survive sign-out.
  await expect(panes).toHaveCount((page.viewportSize()?.width ?? 1440) <= 480 ? 2 : 1);
  expect(leaks).toEqual([]);
});

const batch18Viewports = [
  { width: 1440, height: 900 }, { width: 1194, height: 834 }, { width: 834, height: 1194 }, { width: 390, height: 844 },
];

test('[foreign-flow] B18 K1: licensed flow caption fits a line without repeating the report date', async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, deviceScaleFactor: 1, viewport: batch18Viewports[0] });
  try {
    await mockDeviceAccount(page);
    await mockSite(page);
    const listed = '2330.TW';
    const listedDays = dailyBars(listed).slice(-4).map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10));
    await page.route('**/market-chart?listedFlow=2330.TW', route => route.fulfill({ json: {
      symbol: listed, status: 'ok',
      flow: listedDays.map(date => ({ date, net: -9502000 })),
      holdings: listedDays.map(date => ({ date, count: 17489871000, pct: 67.39 })),
    } }));
    const region = page.getByRole('region', { name: '外資買賣超' });
    await page.setViewportSize({ width: 390, height: 844 });
    await openPersonalChart(page);
    await openForeignDetails(region);
    const summary = region.getByTestId('listed-flow-summary');
    await expect(summary).toContainText('持股 67.39%');
    // Use an ordinary desktop context for 1440, not an oversized DPR-3 iPhone.
    for (const viewport of batch18Viewports) {
      await page.setViewportSize(viewport);
      await settleLayout(page);
      await openForeignDetails(region);
      await expect(summary).toBeVisible();
      if (viewport.width >= 834) {
        const box = (await summary.boundingBox())!;
        expect(box.height).toBeLessThanOrEqual(17);
      }
    }
  } finally { await page.close(); }
});

test('[foreign-flow] on a phone the listed holding line stays below the readout in its pane', async ({ browser, baseURL }) => {
  const page = await browser.newPage({ baseURL, deviceScaleFactor: 1, viewport: { width: 390, height: 844 } });
  try {
    await mockDeviceAccount(page);
    await mockSite(page);
    const days = dailyBars('2330.TW').slice(-200).map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10));
    // The highest holdings are the latest ones, to the right of the readout's text.
    await page.route('**/market-chart?listedFlow=2330.TW', route => route.fulfill({ json: {
      symbol: '2330.TW', status: 'ok',
      flow: days.map((date, i) => ({ date, net: i % 2 ? 9502000 : -9502000 })),
      holdings: days.map((date, i) => ({ date, count: i < 160 ? 17000000000 : 18000000000, pct: 67.39 })),
    } }));
    await openPersonalChart(page);
    await expect(page.getByRole('region', { name: '外資買賣超' }).locator('.foreign-pane-readout')).toContainText('持股');
    await settleLayout(page);
    const lineTop = () => page.locator('[data-atlas-pane="foreign"]').evaluate(row => {
      let top = Infinity;
      for (const canvas of row.querySelectorAll<HTMLCanvasElement>('td:nth-child(2) canvas')) {
        const left = Math.floor(canvas.width * .88), width = canvas.width - left;
        const { data } = canvas.getContext('2d')!.getImageData(left, 0, width, canvas.height);
        for (let i = 0; i < data.length; i += 4) {
          // Only the holding line is this blue; grid lines are far darker.
          if (data[i + 3]! > 200 && data[i + 2]! > 200 && data[i + 2]! - data[i]! > 80) top = Math.min(top, Math.floor(i / 4 / width) / canvas.height);
        }
      }
      return top;
    });
    await expect.poll(lineTop).toBeLessThan(1);
    expect(await lineTop()).toBeGreaterThan(.28);
  } finally { await page.close(); }
});

test('[foreign-flow] B18 K2/CH5: OTC price, flow and volume use distinct pane bounds', async ({ browser, baseURL, browserName }, info) => {
  const page = await browser.newPage({ baseURL, deviceScaleFactor: 1, viewport: batch18Viewports[0] });
  try {
    await mockDeviceAccount(page);
    await mockSite(page);
    const otc = '6488.TWO';
    const index = JSON.parse(researchFixtureBody('institutions.json').toString());
    const storage = index.storage.markets.TWO;
    const sample = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
    const field = (row: unknown[], name: string) => storage.shapes[String(row[0])].indexOf(name) + 1;
    sample[field(sample, 'symbol')] = otc;
    const rowsAt = field(sample, 'rows');
    const example = sample[rowsAt][1];
    sample[rowsAt] = [null, ...dailyBars(otc).slice(-4).map(bar => {
      const row = structuredClone(example);
      row[field(row, 'date')] = new Date(bar.time * 1000).toISOString().slice(0, 10);
      return row;
    })];
    const body = JSON.stringify(sample);
    storage.records[otc] = [2, Buffer.byteLength(body), 0];
    await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
    await page.route('**/research/institutions/TWO.json', route => route.fulfill({ status: 206, body, contentType: 'application/json' }));

    const panes = page.getByTestId('chart').locator('.tv-lightweight-charts tr:not(:last-child):has(td:nth-child(2) canvas)');
    const region = page.getByRole('region', { name: '外資買賣超' });
    await page.goto(`./?page=chart&symbol=${otc}&tf=1D`);
    await expect(region.locator('.foreign-pane-readout')).not.toHaveText('');
    await expect(panes).toHaveCount(3);
    for (const viewport of [...batch18Viewports, { width: 500, height: 844 }, { width: 834, height: 992 }]) {
      await page.setViewportSize(viewport);
      await settleLayout(page);
      // After a responsive portal remount, wait for all three native panes
      // and measure them in one frame instead of mixing two resize states.
      await expect.poll(() => panes.evaluateAll(rows => {
        const [price, foreign, volume] = rows.map(row => row.getBoundingClientRect());
        return {
          count: rows.length,
          priceAboveFlow: !!price && !!foreign && price.bottom <= foreign.top + 1,
          flowAboveVolume: !!foreign && !!volume && foreign.bottom <= volume.top + 1,
          usableVolumeHeight: (volume?.height ?? 0) > 20,
        };
      })).toEqual({ count: 3, priceAboveFlow: true, flowAboveVolume: true, usableVolumeHeight: true });
      if (viewport.width === 390 && browserName === 'chromium' && info.project.name.startsWith('desktop-')) {
        await page.getByTestId('chart').screenshot({ path: info.outputPath('batch18-foreign-volume-390.png'), scale: 'css' });
      }
    }
  } finally { await page.close(); }
});

test('[foreign-flow] quota and empty do not appear as zero; hidden listed indicator makes no request', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2330.TW';
  let requests = 0;
  await page.route('**/market-chart?listedFlow=*', route => route.fulfill({
    json: { symbol, status: ++requests === 1 ? 'quota' : 'empty' },
  }));
  await openPersonalChart(page);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  await expect(flow).toContainText('查詢額度不足');
  await Promise.all([page.waitForResponse('**/market-chart?listedFlow=2330.TW'), page.reload()]);
  await expect(flow).toContainText('期間無外資買賣超紀錄');
  await expect(flow).not.toContainText('0 張');
  const control = page.getByRole('checkbox', { name: '外資買賣超（日線副圖）' });
  if (!await control.isVisible()) await page.locator('.chart-toolbar').getByRole('button', { name: '管理指標', exact: true }).click();
  await control.uncheck();
  await expect(flow).toHaveCount(0);
  // A document reload alone is not a mounted, signed-in chart. Wait for its own
  // fresh quote, not the private request the disabled indicator must never send.
  await Promise.all([page.waitForResponse('**/market-chart?quotes=*'), page.reload()]);
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  await expect(flow).toHaveCount(0);
  expect(requests).toBe(2);
});

test('[foreign-flow] a signed-out visitor cannot inherit the previous private chart or request private rows', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '2330.TW';
  let queries = 0;
  await page.route('**/market-chart?listedFlow=*', route => {
    queries++;
    return route.fulfill({ json: { symbol, status: 'ok', flow: [{ date: '2026-10-08', net: 54321000 }], holdings: 'unavailable' } });
  });
  await openPersonalChart(page);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  await expect(flow.locator('button strong')).toHaveText('上市外資');
  await openForeignDetails(flow);
  await expect(flow).toContainText('FinMind · 臺灣證券交易所（TWSE）· 僅供本人研究');
  await expect(flow).toContainText('+54,321 張');
  await expect(flow).toContainText('持股暫時無法讀取');
  await page.evaluate(() => {
    (window as unknown as { __lineAccount: string | null }).__lineAccount = null;
    window.dispatchEvent(new Event('focus'));
  });
  await expect(flow).toContainText('授權待確認');
  await expect(flow).not.toContainText('FinMind');
  await expect(flow).not.toContainText('54,321');
  // The storage notice lives in 我的, not on the chart. Require the actual guest-only chart prompt.
  await page.getByRole('button', { name: '週期 5m', exact: true }).click();
  await expect(page.locator('.market-login-overlay')).toContainText('5m 需登入 Atlas（免費）後查看');
  expect(queries).toBe(1);
});

test('[foreign-flow] a slow or failed quote cannot delay listed data or announce a false denial', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.addInitScript(() => {
    const observer = new MutationObserver(() => {
      if (document.querySelector('.foreign-flow')?.textContent?.includes('授權待確認')) {
        document.documentElement.dataset.denialSeen = 'true';
      }
    });
    observer.observe(document, { childList: true, subtree: true, characterData: true });
  });
  let releaseQuote!: () => void, releaseFlow!: () => void;
  const quoteReady = new Promise<void>(resolve => { releaseQuote = resolve; });
  const flowReady = new Promise<void>(resolve => { releaseFlow = resolve; });
  await page.route('**/market-chart?quotes=*', async route => {
    await quoteReady;
    return route.fulfill({ status: 500, json: {} });
  });
  await page.route('**/market-chart?listedFlow=*', async route => {
    const symbol = new URL(route.request().url()).searchParams.get('listedFlow')!;
    await flowReady;
    return route.fulfill({ json: { symbol, status: 'ok', flow: [
      { date: '2026-10-08', net: symbol === '2330.TW' ? 12345000 : 23000 },
    ], holdings: [] } });
  });
  const flow = page.getByRole('region', { name: '外資買賣超' });
  try {
    await Promise.all([
      page.waitForRequest('**/market-chart?quotes=*'),
      page.waitForRequest('**/market-chart?listedFlow=2330.TW'),
      page.goto('./?page=chart&symbol=2330.TW&tf=1D'),
    ]);
    await expect(flow.getByRole('status')).toHaveText('上市外資買賣超載入中…');
    releaseFlow();
    await expect(flow.locator('.foreign-pane-readout')).toContainText('+12,345 張');
    const failed = page.waitForResponse(r => r.url().includes('market-chart?quotes=') && r.status() === 500);
    releaseQuote();
    await failed;
    await expect(flow.locator('.foreign-pane-readout')).toContainText('+12,345 張');
    await switchStock(page, '2317.TW');
    await expect(flow.locator('.foreign-pane-readout')).toContainText('+23 張');
    await expect(flow).not.toContainText('12,345');
    await expect(page.locator('html')).not.toHaveAttribute('data-denial-seen', 'true');
  } finally { releaseQuote(); releaseFlow(); }
});

test('[foreign-flow] a denial follows the signed-in account across stocks, not the next account', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON();
    if (body.action !== 'access.get') return route.fallback();
    return route.fulfill({ json: accessEnvelope(body.idToken === 'token-B' ? SECOND_USER_ID : DEVICE_USER_ID) });
  });
  const calls: string[] = [];
  let releaseB!: () => void;
  const answerB = new Promise<void>(resolve => { releaseB = resolve; });
  await page.route('**/market-chart?listedFlow=*', async route => {
    const symbol = new URL(route.request().url()).searchParams.get('listedFlow')!;
    const token = route.request().headers()['x-atlas-token'];
    calls.push(token + ':' + symbol);
    if (token === 'token-B') {
      await answerB;
      return route.fulfill({ status: 403, json: { status: 'denied' } });
    }
    return route.fulfill({ json: { symbol, status: 'ok', flow: [{ date: '2026-10-08', net: 65432000 }], holdings: [] } });
  });
  const identity = (id: string, token: string) => page.evaluate(([id, token]) => {
    const session = window as unknown as { __lineAccount: string; __lineToken: string };
    session.__lineAccount = id; session.__lineToken = token;
    window.dispatchEvent(new Event('focus'));
  }, [id, token] as const);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  try {
    // Establish A's real response and chart before checking its readout or changing
    // identity. A document load alone can precede the lazy chart and pane.
    await Promise.all([page.waitForResponse('**/market-chart?listedFlow=2330.TW'), page.goto('./?page=chart&symbol=2330.TW&tf=1D')]);
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await expect(flow.locator('.foreign-pane-readout')).toContainText('+65,432 張');
    await Promise.all([page.waitForRequest('**/market-chart?listedFlow=2330.TW'), identity(SECOND_USER_ID, 'token-B')]);
    await expect(flow.getByRole('status')).toHaveText('上市外資買賣超載入中…');
    await expect(flow).not.toContainText('65,432');
    await expect(page.getByTestId('chart').locator('[data-atlas-pane="foreign"]')).toHaveCount(0);
    releaseB();
    await expect(flow).toContainText('授權待確認');
    await switchStock(page, '2317.TW');
    await expect(flow).toContainText('授權待確認');
    await switchStock(page, '2454.TW');
    await expect(flow).toContainText('授權待確認');
    expect(calls).toEqual(['test-token:2330.TW', 'token-B:2330.TW']);
    await identity(DEVICE_USER_ID, 'test-token');
    await expect(flow.locator('.foreign-pane-readout')).toContainText('+65,432 張');
    expect(calls).toEqual(['test-token:2330.TW', 'token-B:2330.TW', 'test-token:2454.TW']);
  } finally { releaseB(); }
});

test('[foreign-flow] a private endpoint 401 shows the permission notice without retry', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  let calls = 0;
  await page.route('**/market-chart?listedFlow=*', route => {
    calls++;
    return route.fulfill({ status: 401, json: { code: 'LOGIN_REQUIRED' } });
  });
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const [refused] = await Promise.all([page.waitForResponse('**/market-chart?listedFlow=2330.TW'), page.goto('./?page=chart&symbol=2330.TW&tf=1D')]);
  expect(refused.status()).toBe(401);
  await expect(flow).toContainText('授權待確認');
  await expect(flow.getByRole('button', { name: '重試' })).toHaveCount(0);
  await switchStock(page, '2317.TW');
  await expect(flow).toContainText('授權待確認');
  expect(calls).toBe(1);
});

test('[foreign-flow] a fresh signed-out chart sends no private request', async ({ page }) => {
  await mockSite(page);
  const calls: string[] = [];
  page.on('request', req => { if (new URL(req.url()).searchParams.has('listedFlow')) calls.push(req.url()); });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1W');
  await expect(page.getByRole('region', { name: '外資買賣超' })).toContainText('授權待確認');
  expect(calls).toEqual([]);
});

test('[foreign-flow] 6488 sparse points, dated net lots, integer ticks and visible time axis above the dock', async ({ page }, info) => {
  await page.setViewportSize({ width: 600, height: 900 });
  await page.addInitScript(() => {
    document.addEventListener('DOMContentLoaded', () => document.documentElement.style.setProperty('--safe-area-inset-bottom', '27px'));
    // Read actual canvas calls instead of checking only the series options (global
    // localization used to override the right scale despite an integer formatter).
    const ctx = CanvasRenderingContext2D.prototype;
    const fill = ctx.fillText, arc = ctx.arc;
    ctx.fillText = function (text, ...args) {
      if (this.canvas.closest('td:is(:first-child, :nth-child(3))') && /^-?[\d,]+(?:\.\d+)?(?: (?:萬)?張)?$/.test(text)) {
        // Capture each numeric label, including a missing unit so the assertions below can reject it.
        const labels: string[] = JSON.parse(this.canvas.dataset.tickLabels ?? '[]');
        this.canvas.dataset.tickLabels = JSON.stringify([...labels.slice(-49), text]);
      }
      fill.call(this, text, ...args);
    };
    ctx.arc = function (x, y, ...args) {
      if (this.fillStyle === '#81bfff' && this.canvas.closest('td:nth-child(2)')) {
        this.canvas.dataset.pointY = ((this.canvas.dataset.pointY ?? '') + ' ' + y / this.canvas.height).slice(-500);
      }
      arc.call(this, x, y, ...args);
    };
  });
  await mockDeviceAccount(page);
  await mockSite(page);
  const symbol = '6488.TWO';
  const dates = dailyBars(symbol).slice(-61, -1).map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10));
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  record[field(record, 'symbol')] = symbol;
  const rowsAt = field(record, 'rows');
  const sample = record[rowsAt][1];
  record[rowsAt] = [null, ...dates.map((date, i) => {
    const row = structuredClone(sample);
    row[field(row, 'date')] = date;
    const flow = row[field(row, 'foreignExDealer')];
    const net = i === dates.length - 1 ? -2738000 : Math.round(8000000 * Math.sin(i));
    flow[field(flow, 'buy')] = 10000000 + net;
    flow[field(flow, 'sell')] = 10000000;
    flow[field(flow, 'net')] = net;
    return row;
  })];
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({ status: 206, contentType: 'application/json', body }));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, axes: { foreignShares: dates.slice(-3) }, sources: { tpex: { status: 'ok' }, tpexShares: { status: 'ok' } },
    stocks: { [symbol]: { foreign: { pct: 30.66, asOf: dates.at(-1) }, foreignShares: { count: 161958404, asOf: dates.at(-1), series: [160604105, 160880012, 161958404] } } },
  } }));
  await Promise.all([
    page.waitForResponse('**/report/tw-chips.json'),
    page.waitForResponse('**/research/institutions/TWO.json'),
    page.goto('./?page=chart&symbol=6488.TWO&tf=1D'),
  ]);
  await expect(page.locator('.foreign-pane-readout')).toHaveText('資料日 2026/10/07 外資 -2,738 張 · 持股 16.2 萬張（30.66%）');
  await expect(page.locator('.foreign-flow-disclosure')).toHaveAccessibleName(/-2,738 張（10\/07）/);
  const pane = page.getByTestId('chart').locator('.tv-lightweight-charts tr:has(td:nth-child(2) canvas)').nth(1);
  for (const height of [900, 992]) {
    await page.setViewportSize({ width: 600, height });
    await settleLayout(page);
    await expectForeignChartAboveDock(page);
    const axis = pane.locator('td:nth-child(3) canvas[data-tick-labels]').first();
    await expect(axis).toHaveAttribute('data-tick-labels', /\d+ 萬張/);
    const left = pane.locator('td:first-child canvas[data-tick-labels]').first();
    await expect(left).toHaveAttribute('data-tick-labels', /-\d{1,3}(?:,\d{3})+ 張/);
    const readLots = async (canvas: typeof axis) => {
      const labels: string[] = JSON.parse((await canvas.getAttribute('data-tick-labels'))!);
      return labels.map(label => {
        // The right axis abbreviates large holdings, but still represents only whole board lots.
        expect(label).toMatch(/^-?\d{1,3}(?:,\d{3})*(?: 張|(?:\.\d{1,4})? 萬張)$/);
        const lots = Number.parseFloat(label.replaceAll(',', '')) * (label.endsWith('萬張') ? 10000 : 1);
        expect(lots).toBeCloseTo(Math.round(lots), 8);
        return { label, lots };
      });
    };
    const holding = await readLots(axis);
    expect(holding.every(({ lots }) => lots >= 0)).toBe(true);
    expect(holding.some(({ label, lots }) => label.endsWith('萬張') && lots >= 10000)).toBe(true);
    expect((await readLots(left)).some(({ lots }) => lots <= -1000)).toBe(true);
    const credit = page.getByTestId('chart').locator('#tv-attr-logo');
    await expect(credit).toBeVisible();
    await expect(credit).toHaveAttribute('href', /^https:\/\/www\.tradingview\.com\//);
    const plot = (await pane.locator('td:nth-child(2)').boundingBox())!;
    expect((await credit.boundingBox())!.x).toBeGreaterThanOrEqual(plot.x + plot.width);
    const markers = pane.locator('td:nth-child(2) canvas[data-point-y]').first();
    await expect(markers).toHaveAttribute('data-point-y', / \S+ \S+ \S+$/);
    const y = (await markers.getAttribute('data-point-y'))!.trim().split(' ').slice(-3).map(Number);
    expect(new Set(y).size).toBe(3);
    expect(Math.min(...y)).toBeGreaterThan(0.2);
    expect(Math.max(...y)).toBeLessThan(0.9);
    expect(Math.max(...y) - Math.min(...y)).toBeLessThan(0.3);
  }
  if (info.project.name === 'desktop-chromium') {
    for (const width of [600, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await settleLayout(page);
      const path = info.outputPath(`pwa-atlas-b13-b-27-28-${width}.png`);
      await page.screenshot({ path, scale: 'css' });
      await info.attach(`外資獨立左右軸與單行圖例 ${width}px`, { path, contentType: 'image/png' });
    }
  }
  const otcFlow = page.getByRole('region', { name: '外資買賣超' });
  await openForeignDetails(otcFlow);
  await expect(otcFlow.locator('.foreign-flow-value')).toHaveText('資料至 2026-10-07 · -2,738 張');
  await expect(otcFlow.getByText(/資料自 .* · 買賣超資料至 2026-10-07/)).toBeVisible();
  await expect(otcFlow.getByTestId('otc-holding-range')).toHaveText('持股自 ' + dates.at(-3));
  await page.setViewportSize({ width: 600, height: 992 });
  await settleLayout(page);
  if (info.project.name === 'desktop-chromium') await page.screenshot({path: info.outputPath('pwa-b15-07-tpex-flow-600.png')});
  await page.getByRole('button', { name: '週期 1W', exact: true }).click();
  await expect(otcFlow.locator('.foreign-pane-readout')).toContainText('2026/10/05 外資（週）');
  await page.getByRole('button', { name: '週期 5m', exact: true }).click();
  await expect(otcFlow).toHaveCount(0);
  await expect(page.getByText('外資買賣超僅提供日線')).toHaveCount(0);
  await openPanel(page, 'indicators');
  await expect(page.getByRole('checkbox', {name:'外資買賣超（僅日、週、月線）'})).toBeDisabled();
  if (info.project.name === 'desktop-chromium') await page.screenshot({path: info.outputPath('pwa-b15-10-tpex-non-daily-600.png')});
  await closePanel(page);
  await page.getByRole('button', { name: '週期 1D', exact: true }).click();
  await expect(otcFlow.locator('.foreign-pane-readout')).toContainText('2026/10/07 外資 -2,738 張');
  if (info.project.name === 'mobile-chromium') {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.foreign-flow-disclosure').scrollIntoViewIfNeeded();
    await settleLayout(page);
    await expectForeignChartAboveDock(page);
    await page.screenshot({ path: info.outputPath('pwa-foreign-flow-390.png'), scale: 'css' });
  }
});


test('[foreign-flow] batch14 A1 6488 dated counts span the chart at both requested widths', async ({ page }, info) => {
  await page.addInitScript(() => {
    const ctx = CanvasRenderingContext2D.prototype;
    const paths = new WeakMap<CanvasRenderingContext2D, number[]>();
    const move = ctx.moveTo, line = ctx.lineTo, begin = ctx.beginPath, stroke = ctx.stroke;
    ctx.beginPath = function () { paths.set(this, []); begin.call(this); };
    ctx.moveTo = function (x, y) { paths.get(this)?.push(x); move.call(this, x, y); };
    ctx.lineTo = function (x, y) { paths.get(this)?.push(x); line.call(this, x, y); };
    ctx.stroke = function (...args: [] | [Path2D]) {
      const path = paths.get(this);
      if (path?.length && this.strokeStyle === '#81bfff' && this.canvas.closest('td:nth-child(2)')) {
        const span = (Math.max(...path) - Math.min(...path)) * Math.abs(this.getTransform().a) / this.canvas.width;
        const width = String(this.canvas.width);
        const previous = this.canvas.dataset.tpexWidth === width ? Number(this.canvas.dataset.tpexSpan ?? 0) : 0;
        this.canvas.dataset.tpexWidth = width;
        this.canvas.dataset.tpexSpan = String(Math.max(span, previous));
      }
      Reflect.apply(stroke, this, args);
    };
  });
  await mockDeviceAccount(page); await mockSite(page);
  const symbol = '6488.TWO';
  const dates = dailyBars(symbol).slice(-160).map(bar => new Date(bar.time * 1000).toISOString().slice(0, 10));
  const series = dates.map((_, i) => i === dates.length - 1 ? 161_958_404
    : 159_494_074 + Math.round((i + 1) * 15_000 + Math.sin(i / 7) * 950_000));
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  record[field(record, 'symbol')] = symbol;
  const rowsAt = field(record, 'rows'), sample = record[rowsAt][1];
  record[rowsAt] = [null, ...dates.map((date, i) => {
    const row = structuredClone(sample); row[field(row, 'date')] = date;
    const flow = row[field(row, 'foreignExDealer')];
    const net = Math.round(8_000_000 * Math.sin(i * 3.3) * Math.cos(i / 7));
    flow[field(flow, 'buy')] = 10_000_000 + net;
    flow[field(flow, 'sell')] = 10_000_000;
    flow[field(flow, 'net')] = net;
    return row;
  })];
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  await page.route('**/research/institutions.json', route => route.fulfill({ json: index }));
  await page.route('**/research/institutions/TWO.json', route => route.fulfill({ status: 206, contentType: 'application/json', body }));
  await page.route('**/report/tw-chips.json', route => route.fulfill({ json: {
    version: 1, axes: { foreignShares: dates }, sources: { tpexShares: { status: 'ok' } },
    stocks: { [symbol]: { foreignShares: { count: series.at(-1), asOf: dates.at(-1), series } } },
  } }));
  await page.setViewportSize({ width: 600, height: 900 });
  await Promise.all([
    page.waitForResponse('**/report/tw-chips.json'),
    page.waitForResponse('**/research/institutions/TWO.json'),
    page.goto('./?page=chart&symbol=6488.TWO&tf=1D'),
  ]);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  await expect(flow.locator('.foreign-pane-readout')).toContainText('16.2 萬張');
  let previousWidth = 0;
  for (const width of [600, 1440]) {
    await page.setViewportSize({ width, height: width === 600 ? 900 : 980 });
    await settleLayout(page);
    const trend = page.locator('canvas[data-tpex-span]').first();
    await expect.poll(async () => {
      const bounds = await trend.evaluate(canvas => ({
        renderedWidth: Number(canvas.dataset.tpexWidth), width: (canvas as HTMLCanvasElement).width,
        span: Number(canvas.dataset.tpexSpan),
      }));
      return bounds.renderedWidth === bounds.width && bounds.width > previousWidth ? bounds.span : 0;
    }).toBeGreaterThan(.9);
    previousWidth = Number(await trend.getAttribute('data-tpex-width'));
    await page.screenshot({ scale: 'css', path: info.outputPath(`pwa-atlas-b14-a-001-${width}.png`) });
  }
});
