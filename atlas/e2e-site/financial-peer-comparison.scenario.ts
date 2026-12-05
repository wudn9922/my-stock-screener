import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockSite } from './mocks';

test('peer median shows the valid count per metric and recalculates when a peer is removed', async ({ page }) => {
  const symbols = ['AAPL', 'AAA', 'BBB', 'CCC', 'DDD'];
  await mockSite(page, {
    universe: {
      fields: ['symbol', 'name', 'industry', 'marketCap'],
      markets: { US: { rows: symbols.map((symbol, index) => [symbol, symbol, 'Test hardware', 100 - index]) } },
    },
  });
  const statements = new Map(symbols.map((symbol, index) => {
    const revenue = 100 + index * 10;
    const grossMargin = index === 0 ? 90 : index * 10;
    return [symbol, {
      version: 1, symbol, market: 'US', currency: index === 3 ? 'EUR' : 'USD', fyEndMonth: 9,
      annual: {
        end: ['2024-09-28', '2025-09-27'],
        // The fourth peer looks aligned in the nominal report file, but its actual SEC end is older.
        ...(index === 4 ? { secEnd: [null, '2025-08-02'] } : {}),
        values: { revenue: [100, revenue], grossProfit: [20, revenue * grossMargin / 100] },
      },
    }] as const;
  }));
  const requests: string[] = [];
  await page.route('**/report/financials/*.json', (route) => {
    const symbol = new URL(route.request().url()).pathname.split('/').at(-1)!.replace(/\.json$/, '');
    requests.push(symbol);
    const json = statements.get(symbol);
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404 });
  });

  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await expect(page.locator('.fin-title')).toContainText('AAPL');
  await expect.poll(() => [...requests]).toEqual(['AAPL']);
  await page.locator('.fin-peers > summary').click();
  const table = page.getByRole('table', { name: '同業財報比較' });
  await expect(table).toBeVisible();
  await expect(table.getByRole('row', { name: /DDD.*2025-08-02/ })).toBeVisible();
  const median = table.getByRole('row', { name: /所選同業中位數/ });
  await expect(median.getByRole('cell').nth(0)).toHaveText('— （2 家）');
  await expect(median.getByRole('cell').nth(2)).toHaveText('+20.00% （3 家）');
  await expect(median.getByRole('cell').nth(4)).toHaveText('— （0 家）');
  expect([...requests].sort()).toEqual([...symbols].sort());

  await table.getByRole('button', { name: '移除比較 BBB' }).click();
  await expect(table.getByRole('button', { name: 'BBB' })).toHaveCount(0);
  await expect(median.getByRole('cell').nth(0)).toHaveText('— （1 家）');
  await expect(median.getByRole('cell').nth(2)).toHaveText('— （2 家）');
  expect([...requests].sort()).toEqual([...symbols].sort());
});
