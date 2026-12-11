import { test, expect } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { mockSite } from './mocks';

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
  await trigger.click();
  await date.fill('');
  await dialog.getByRole('button', { name: '前往日期' }).click();
  await expect(dialog.getByRole('status')).toHaveText('請輸入有效日期。');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(trigger).toBeFocused();
});
