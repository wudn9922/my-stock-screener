import { test, expect } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { archives, clock } from './archive-fixture';
import { dailyBars, mockSite } from './mocks';

test('date dialog stays centered and one tap reveals the historical chart', async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockSite(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ');
  const trigger = page.getByRole('button', { name: '跳到日期', exact: true });
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: '跳到日期' });
  const date = dialog.getByLabel('圖表日期');
  await expect(date).toBeInViewport({ ratio: 1 });
  const geometry = await dialog.evaluate(el => {
    const box = el.getBoundingClientRect(), field = el.querySelector('input')!.getBoundingClientRect();
    const viewport = visualViewport!;
    return {
      horizontalOffset: box.left + box.width / 2 - (viewport.offsetLeft + viewport.width / 2),
      verticalOffset: box.top + box.height / 2 - (viewport.offsetTop + viewport.height / 2),
      leftInset: field.left - box.left, rightInset: box.right - field.right,
      overflow: el.scrollWidth - el.clientWidth,
    };
  });
  expect(Math.abs(geometry.horizontalOffset)).toBeLessThanOrEqual(2);
  expect(Math.abs(geometry.verticalOffset)).toBeLessThanOrEqual(2);
  expect(geometry.leftInset).toBeGreaterThan(12);
  expect(Math.abs(geometry.leftInset - geometry.rightInset)).toBeLessThanOrEqual(2);
  expect(geometry.overflow).toBe(0);
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await info.attach('date-dialog-390px', { body: await page.screenshot(), contentType: 'image/png' });
  }
  // The target is well outside the initial viewport: checking the real chart's
  // historical-position control ensures a success message alone cannot pass.
  const latest = page.getByRole('button', { name: /回到最新 K 棒/ });
  await expect(latest).toBeHidden();
  await date.fill('2025-08-12');
  await dialog.getByRole('button', { name: '前往日期' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await expect(latest).toBeVisible();
  await expect(page.locator('.notice')).toContainText('已定位至 2025-08-12');
  // Inspect the center of the actual price plot, not the date text in the notice.
  const plot = await page.getByTestId('chart').locator('tr').first().locator('canvas').evaluateAll(elements => {
    const canvas = elements.map(element => element.getBoundingClientRect()).sort((a, b) => b.width - a.width)[0]!;
    return { x: canvas.left + canvas.width / 2, y: canvas.top + canvas.height / 2 };
  });
  const expected = dailyBars('AAPL').find(b => new Date(b.time * 1000).toISOString().startsWith('2025-08-12'))!;
  const readouts: string[] = [];
  // At phone width candles can be less than two CSS pixels apart. Probe the
  // central five pixels to account for pointer-coordinate rounding in WebKit.
  for (const dx of [0, -1, 1, -2, 2]) {
    await page.mouse.move(plot.x + dx, plot.y);
    await page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    readouts.push(await page.getByTestId('ohlc-header').innerText());
  }
  expect(readouts.some(text => text.includes(`O ${expected.open.toFixed(2)}`) && text.includes(`C ${expected.close.toFixed(2)}`))).toBe(true);
  await trigger.click();
  await date.fill('');
  await dialog.getByRole('button', { name: '前往日期' }).click();
  await expect(dialog.getByRole('status')).toHaveText('請輸入有效日期。');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

test('date jump resolves the last weekly and monthly buckets only through their loaded daily data', async ({ page }) => {
  await page.clock.setFixedTime(clock);
  await mockDeviceAccount(page);
  await mockSite(page);
  await archives(page, ['AAPL']);
  for (const [tf, start] of [['1W', '2026-10-05'], ['1M', '2026-10-01']]) {
    await page.goto(`./?page=chart&symbol=AAPL&tf=${tf}`);
    await expect(page.getByTestId('ohlc-header')).toContainText('O ');
    await page.getByRole('button', { name: '跳到日期', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '跳到日期' });
    const date = dialog.getByLabel('圖表日期');
    await date.fill('2026-10-09');
    await dialog.getByRole('button', { name: '前往日期' }).click();
    await expect(dialog.getByRole('status')).toContainText('至 2026-10-08');
    await date.fill('2026-10-08');
    await dialog.getByRole('button', { name: '前往日期' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.locator('.notice')).toContainText(`已定位至 2026-10-08 所在的${tf === '1W' ? '週' : '月'} K（${start} 起）`);
  }
});
