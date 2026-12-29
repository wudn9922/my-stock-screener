import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { touchSequence } from '../e2e-support/candle-touch';
import { indexCharts } from '../e2e-support/index-chart-fixture';
import { settleLayout } from './layout';

const frames = (page: Page) => page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));

for (const symbol of ['^TWII', '^TWOII', '^GSPC']) {
  test(`${symbol} on a phone: a two-row legend and a narrow axis in short points; exact values stay in the text`, async ({ page, isMobile }, info) => {
    test.skip(!isMobile, 'The compact index layout is for phones.');
    await page.setViewportSize({ width: 390, height: 844 });
    await indexCharts(page);
    await page.goto('./?page=chart&symbol=' + encodeURIComponent(symbol) + '&tf=1D');
    const header = page.getByTestId('ohlc-header'), legend = page.locator('.chart-stage .chart-plot-frame > .chart-overlay');
    await expect(header).toContainText('O ');
    await expect(legend.locator('.indicator-chip')).toHaveCount(3);
    await settleLayout(page);
    await page.screenshot({ path: info.outputPath('index-phone.png') });
    await expect(page.getByTestId('chart')).toHaveAttribute('data-compact-volume-pane', '');
    const axis = page.locator('.chart-host tr').first().locator('td').last();
    await expect.poll(async () => (await axis.boundingBox())!.width).toBeLessThanOrEqual(58); // was 76, 68 for ^GSPC
    const measured = await legend.evaluate(el => ({ height: el.getBoundingClientRect().height,
      fields: [...el.querySelectorAll('.inspection-prices,.inspection-change,.indicator-chip,.legacy-volume-chip,.inspection-more')]
        .map(node => ({ label:node.textContent, width:Math.round(node.getBoundingClientRect().width),
          row:Math.round(node.getBoundingClientRect().top - el.getBoundingClientRect().top) })) }));
    expect(measured.height, JSON.stringify(measured.fields)).toBeLessThan(34); // two 14px rows
    if (symbol === '^TWII') {
      const label = legend.locator('[data-indicator-volume-label]');
      await expect(label).toHaveText('成交量（參考）');
      await expect(label).toHaveAttribute('data-short', '成交量（參考）');
      const amount = legend.locator('[data-volume-value]');
      await expect(amount).toBeVisible();
      // If a long set of values cannot fit, each additional average must still be accessible.
      for (const study of await legend.locator('[data-inspection-folded] .indicator-name').all())
        await expect(legend.locator('.inspection-more')).toHaveAttribute('aria-label', new RegExp((await study.textContent())!.trim()));
    }
    // The phone wording is only a wording: text and title keep every decimal.
    await expect(header.locator('.inspection-prices')).toHaveText(/O [\d,]+\.\d\d .*C [\d,]+\.\d\d/);
    await expect(header).toHaveAttribute('title', /O [\d,]+\.\d\d/);
    await expect(header.locator('.inspection-token').last()).toHaveAttribute('data-short', symbol === '^TWOII' ? /^C \d+\.\d$/ : /^C [\d,]+$/);
    expect(await legend.locator('.indicator-name').evaluateAll(names => names.map(name => name.getAttribute('data-short'))))
      .toEqual(expect.arrayContaining(symbol === '^GSPC' ? ['MA20', 'MA60', 'MA120'] : ['MA23', 'MA29', 'MA62']));
  });
}

test('a small index chart reads the held candle: the cursor stays, drags and goes away with a tap', async ({ page, isMobile, browserName }, info) => {
  await indexCharts(page);
  await page.goto('./?page=markets&market=tw');
  const chart = page.getByRole('article', { name: '台灣加權指數', exact: true }).locator('.mini-chart');
  await expect(chart).toHaveAttribute('data-status', 'ready');
  await chart.scrollIntoViewIfNeeded();
  await settleLayout(page);
  const readout = chart.getByTestId('mini-chart-readout'), date = readout.locator('span').first();
  await expect(readout).toBeEmpty();
  const canvas = chart.locator('.mini-chart-canvas tr:first-child td:nth-child(2) canvas').last();
  const plot = (await canvas.boundingBox())!;
  const at = (x: number, y: number) => ({ x: Math.round(plot.x + plot.width * x), y: Math.round(plot.y + plot.height * y) });
  const complete = /^\S+ O [\d,]+ H [\d,]+ L [\d,]+ C [\d,]+ [+-]?[\d,.]+ \([+-]?[\d.]+%\) MA23 [\d,]+ MA29 [\d,]+ MA62 [\d,]+ 成交量（參考） [\d.]+萬/;
  if (!isMobile) {
    const spot = at(.6, .5);
    await page.mouse.move(spot.x, spot.y);
    await expect(readout).toHaveText(complete);
    await page.mouse.move(1, 1);
    await expect(readout).toBeEmpty();
    return;
  }
  const { point, send, close } = await touchSequence(page, browserName === 'chromium', canvas);
  const press = point(at(.6, .5), 1);
  await send('touchStart', [press]);
  await expect(readout).toHaveText(complete);
  const held = await date.textContent();
  await send('touchEnd', [], [press]);
  await frames(page);
  await expect(date, 'lifting the finger keeps the cursor').toHaveText(held!);
  await page.screenshot({ path: info.outputPath('small-chart-held.png') });
  const box = (await readout.boundingBox())!, frame = (await chart.boundingBox())!;
  expect(box.x + box.width).toBeLessThanOrEqual(frame.x + frame.width);
  expect(box.height, 'the readout leaves the small plot most of its height').toBeLessThan(plot.height / 2);
  let finger = point(at(.7, .7), 1);
  await send('touchStart', [finger]);
  for (const x of [.6, .5, .4]) { finger = point(at(x, .7), 1); await send('touchMove', [finger]); }
  await expect(date, 'dragging anywhere moves it').not.toHaveText(held!);
  const moved = await date.textContent();
  await send('touchEnd', [], [finger]);
  await frames(page);
  await expect(date).toHaveText(moved!);
  finger = point(at(.3, .6), 1);
  await send('touchStart', [finger]);
  await send('touchEnd', [], [finger]);
  await expect(readout, 'a tap puts it away').toBeEmpty();
  await close();
});
