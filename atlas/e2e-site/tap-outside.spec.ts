import { expect, type Locator, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { settleLayout } from './layout';
import { dailyBars, mockSite, yahooChart } from './mocks';

async function openChart(page: Page, symbol: string) {
  await mockDeviceAccount(page);
  await mockSite(page);
  const bars = dailyBars(symbol);
  await page.route('**/market-chart**', route => {
    const params = new URL(route.request().url()).searchParams;
    if (params.has('listedFlow')) return route.fulfill({ json: { symbol, status: 'ok',
      flow: bars.slice(-60).map((bar, i) => ({ date: new Date(bar.time * 1000).toISOString().slice(0, 10), net: (i % 7 - 2) * 500_000 })),
      holdings: bars.slice(-60).map((bar, i) => ({ date: new Date(bar.time * 1000).toISOString().slice(0, 10), count: 9e7 + i * 5e5, pct: 38.5 })) } });
    if (params.get('symbol') !== symbol || params.has('quotes')) return route.fallback();
    const raw = yahooChart(symbol, params.get('interval') || '1d');
    Object.assign(raw.chart.result[0]!, { events: { dividends: Object.fromEntries([-30, -12].map(i =>
      [bars.at(i)!.time, { date: bars.at(i)!.time, amount: 1.25, currency: symbol.endsWith('.TW') ? 'TWD' : 'USD' }])) } });
    return route.fulfill({ json: raw });
  });
  await page.goto('./?page=chart&symbol=' + symbol + '&tf=1D');
  const rail = page.getByRole('group', { name: '除息與分割事件時間軸' });
  await expect(rail.getByRole('button')).toHaveCount(2);
  await settleLayout(page);
  // Counts what the chart itself receives, beneath every control that floats over it.
  await page.getByTestId('chart').evaluate(host => {
    host.dataset.pressed = '0';
    for (const type of ['pointerdown', 'touchstart', 'mousedown', 'click'])
      host.addEventListener(type, () => { host.dataset.pressed = String(Number(host.dataset.pressed) + 1); }, true);
  });
  return rail;
}
const press = (page: Page, x: number, y: number) => test.info().project.use.hasTouch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y);
async function pressChart(page: Page) {
  const box = (await page.getByTestId('chart').boundingBox())!;
  await press(page, box.x + box.width * 0.4, box.y + box.height * 0.3);
}
const pressed = (page: Page) => page.getByTestId('chart').getAttribute('data-pressed').then(Number);
async function closesByPressingTheChart(page: Page, panel: Locator) {
  const before = await pressed(page);
  await pressChart(page);
  await expect(panel).toBeHidden();
  expect(await pressed(page)).toBe(before);
}

test('the dividend note closes on a press anywhere on the chart, which does nothing else, or with Escape', async ({ page }) => {
  const rail = await openChart(page, '2308.TW'), note = rail.getByRole('status');
  const [older, newer] = [rail.getByRole('button').first(), rail.getByRole('button').last()];
  await newer.click();
  await expect(note).toContainText('除息 1.25');
  await note.click();
  await expect(note).toBeVisible();
  await closesByPressingTheChart(page, note);
  // A mouse resting on the chart shows the ordinary crosshair; once it leaves, nothing stays pinned.
  if (!test.info().project.use.hasTouch) await page.mouse.move(1, 1);
  await expect(page.getByTestId('chart')).not.toHaveAttribute('data-inspecting');
  // The press that closed it is used up; the next one reaches the chart as usual.
  await page.waitForTimeout(500);
  await pressChart(page);
  expect(await pressed(page)).toBeGreaterThan(0);
  await newer.click();
  await expect(note).toBeVisible();
  const text = await note.textContent();
  await older.click();
  await expect(note).not.toHaveText(text!);
  await expect(note).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(note).toBeHidden();
});

test('foreign details close the same way as a card and as a row', async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 1440) > 480, 'Desktop always shows these details in the pane caption.');
  for (const width of [390, 560]) {
    await page.setViewportSize({ width, height: 844 });
    await openChart(page, '2308.TW');
    const toggle = page.locator('.foreign-flow-disclosure'), details = page.locator('.foreign-flow-details');
    await toggle.click();
    await expect(details).toBeVisible();
    await closesByPressingTheChart(page, details);
    await page.waitForTimeout(500);
    await toggle.click();
    await expect(details).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(details).toBeHidden();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  }
});

test('extended-hours prices and header menus close on the chart; a tapped button still acts', async ({ page }) => {
  await page.route('**/report/extended-quotes/AAPL.json', route => route.fulfill({ json: { version: 1, symbol: 'AAPL', checkedAt: '2026-11-03T14:00Z',
    source: 'Nasdaq 公開快照（非即時）', pre: { status: 'ok', price: 123.45, asOf: '2026-11-03T14:20:00Z' }, post: { status: 'unavailable', price: null, asOf: null, reason: '來源未提供' } } }));
  await openChart(page, 'AAPL');
  const toggle = page.getByTestId('extended-quotes-toggle').filter({ visible: true }), quotes = page.getByRole('region', { name: '盤前盤後報價' });
  await toggle.click();
  await expect(quotes).toBeVisible();
  await closesByPressingTheChart(page, quotes);
  await page.waitForTimeout(500);
  await toggle.click();
  await expect(quotes).toBeVisible();
  const weekly = page.getByRole('button', { name: '週期 1W', exact: true }).filter({ visible: true });
  await weekly.click();
  await expect(weekly).toHaveAttribute('aria-pressed', 'true');
  await expect(quotes).toBeHidden();
});

test('a dialog closes on its backdrop but not on its own padding', async ({ page }) => {
  await openChart(page, '2308.TW');
  await page.getByRole('button', { name: '跳到日期', exact: true }).filter({ visible: true }).click();
  const dialog = page.getByRole('dialog', { name: '跳到日期' });
  const box = (await dialog.boundingBox())!;
  await press(page, box.x + 4, box.y + 4);
  await expect(dialog).toBeVisible();
  await press(page, box.x + box.width / 2, box.y / 2);
  await expect(dialog).toBeHidden();
});
