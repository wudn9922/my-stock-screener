import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite } from './mocks';
import { archives } from './archive-fixture';

test('初次進場：研究頁的純試算計入雙邊成本，不顯示虛構加碼', async ({ page }) => {
  await mockSite(page); await archives(page, ['AAPL']);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D&view=research');
  await page.getByText('進場模擬計算器', { exact:true }).click();
  await page.getByLabel('進場策略').selectOption('manual');
  await page.getByLabel('總資金（USD）').fill('100000');
  await page.getByLabel('預計進場價').fill('100');
  await page.getByLabel('手動停損價').fill('95');
  const result = page.getByRole('region',{name:'初次進場試算結果'});
  await expect(result).toContainText('可買 192 股');
  await expect(result).toContainText('5,792.64 USD');
  await expect(page.getByRole('button',{name:/加碼|下單/})).toHaveCount(0);
  await page.getByLabel('手動停損價').fill('100');
  await expect(result).toHaveCount(0);
  await expect(page.getByText('停損價必須大於零且低於預計進場價。')).toBeVisible();
});
