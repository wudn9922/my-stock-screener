import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockDeviceAccount } from './account-fixture';
import { dailyBars, mockSite } from './mocks';
import { settleLayout } from './layout';

test.use({ deviceScaleFactor: 2 });
for (const [width, height, tf] of [[390, 844, '1D'], [1440, 900, '1D'], [390, 844, '1W'], [1440, 900, '1W']] as const) test('foreign ' + width + tf, async ({ page }, info) => {
  const symbol = '9933.TW';
  await page.setViewportSize({ width, height });
  await mockDeviceAccount(page);
  await mockSite(page);
  // Invented figures: ordinary days of a few hundred lots, then a handful of block trades ten times as large.
  let held = 72_000;
  const days = dailyBars(symbol).slice(-240).map((bar, i) => {
    const block = i > 188 && i % 9 === 0 ? 9_000 + (i % 5) * 3_500 : 0;
    const net = block || Math.round(Math.sin(i * 1.7) * 900 + Math.cos(i * 0.31) * 500 + 420);
    held += net;
    return { date: new Date(bar.time * 1000).toISOString().slice(0, 10), net: net * 1000, count: held * 1000 };
  });
  await page.route('**/market-chart?listedFlow=' + symbol, route => route.fulfill({ json: { symbol, status: 'ok',
    flow: days.map(({ date, net }) => ({ date, net })), holdings: days.map(({ date, count }) => ({ date, count, pct: 38.5 })) } }));
  await page.goto('./?page=chart&symbol=' + symbol + '&tf=' + tf);
  await expect(page.getByRole('region', { name: '外資買賣超' }).locator('.foreign-pane-readout')).toContainText('持股');
  await page.mouse.move(0, 0);
  await settleLayout(page);
  await page.waitForTimeout(800);
  await page.screenshot({ path: info.outputPath('foreign-' + width + '-' + tf + '.png'), scale: 'device' });
  if (width === 390) await page.locator('[data-atlas-pane="foreign"]').screenshot({ path: info.outputPath('foreign-' + width + '-' + tf + '-pane.png') });
});
