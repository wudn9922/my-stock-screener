import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { accountDatabase, mockDeviceAccount } from './account-fixture';
import { clock, archives, live } from './archive-fixture';
import { mockSite } from './mocks';
import { openPanel } from '../e2e/site-helpers';

test('C4 visible sidebar TW/US rows share one batch and update once a minute', async ({ page }, info) => {
  await page.clock.install({ time: clock });
  await mockDeviceAccount(page);
  await mockSite(page);

  // Start both markets at the top, with more rows than even the desktop dock can show.
  // AAPL stays on the chart and cannot satisfy any sidebar assertion.
  const favorites = ['2330.TW', 'MSFT', ...Array.from({ length: 30 }, (_, i) => `S${i}`)];
  await page.route('**/__c4-favorites-fixture', route => route.fulfill({
    contentType: 'text/html',
    body: '<!doctype html><title>C4 favorites fixture</title>',
  }));
  await page.goto('./__c4-favorites-fixture');
  await page.evaluate(({ database, watchlist }) => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open(database, 4);
    request.onupgradeneeded = () => {
      request.result.createObjectStore('symbols', { keyPath: 'symbol' });
      request.result.createObjectStore('app');
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction('app', 'readwrite');
      transaction.objectStore('app').put({ watchlist, activeSymbol: 'AAPL', provider: 'market' }, 'settings');
      transaction.oncomplete = () => { db.close(); resolve(); };
      transaction.onabort = () => { db.close(); reject(transaction.error); };
    };
  }), { database: accountDatabase(), watchlist: favorites });

  await archives(page, [...favorites, 'AAPL']);
  const { batches, dailyFiveYears } = await live(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.locator('.data-source')).toContainText('GitHub 永久封存');
  await expect.poll(() => batches).toEqual([['AAPL']]);
  const before = batches.length;

  await openPanel(page, 'watchlist');
  const tw = page.locator('[data-watch-symbol="2330.TW"]');
  const us = page.locator('[data-watch-symbol="MSFT"]');
  await expect(tw).toBeInViewport();
  await expect(us).toBeInViewport();
  const tail = page.locator('[data-watch-symbol="S29"]');
  await expect(tail).not.toBeInViewport();
  await expect.poll(() => batches[before]).toEqual(expect.arrayContaining(['2330.TW', 'MSFT']));
  // Rows strictly outside the viewport cannot contribute to the initial quote batch.
  const offscreen = await page.locator('[data-watch-symbol]').evaluateAll(rows => new Promise<string[]>(resolve => {
    const observer = new IntersectionObserver(entries => {
      observer.disconnect();
      resolve(entries.filter(entry => !entry.isIntersecting).map(entry => (entry.target as HTMLElement).dataset.watchSymbol!));
    });
    rows.forEach(row => observer.observe(row));
  }));
  expect(offscreen).toContain('S29');
  const quote = us.locator('.watch-quote');
  await expect(quote).toBeVisible();
  // A visible archive quote and an intercepted request do not prove that the
  // first live batch has finished. Wait for MSFT's second mock batch price.
  await expect(quote).toHaveText(/^1,448\.21/);
  const old = await quote.textContent();
  expect(old).toBeTruthy();
  const beforeMinute = batches.length;
  await page.clock.fastForward(61_000);
  await expect.poll(() => batches.slice(beforeMinute).map(batch => batch.includes('MSFT'))).toEqual([true]);
  await expect(quote).not.toHaveText(old!);
  expect(batches.slice(before).flat().filter(symbol => offscreen.includes(symbol))).toEqual([]);
  await tail.scrollIntoViewIfNeeded();
  await expect(tail).toBeInViewport();
  await expect.poll(() => batches.slice(before).flat()).toContain('S29');
  await expect(tail.locator('.watch-quote')).toBeVisible();
  expect(dailyFiveYears).toEqual([]);
  await page.screenshot({ path: info.outputPath('batched-sidebar.png') });
});
