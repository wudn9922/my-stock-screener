import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { buildReport, mockSite } from './mocks';

async function fixtures(page: Page) {
  await mockSite(page, { report: buildReport(20), fundamentals: true });
  for (const market of ['', '-tw']) {
    const body = readFileSync(resolve(import.meta.dirname, `../src/report/fixtures/themes${market}.sample.json`), 'utf8');
    await page.route(`**/my-stock-screener/report/themes${market}.json`, route => route.fulfill({ contentType: 'application/json', body }));
  }
}

async function openDestination(page: Page, nav: ReturnType<Page['getByRole']>, label: string) {
  if (label === '全球' || label === '題材' || label === '大盤') {
    await nav.getByRole('button', { name: '市場', exact: true }).click();
    await page.getByRole('navigation', { name: '市場分頁' }).getByRole('link', { name: label, exact: true }).click();
  } else await nav.getByRole('button', { name: label, exact: true }).click();
}

test('cold lazy pages and repeated bottom navigation retain a usable shell', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await fixtures(page);
  await page.goto('./?page=markets&market=tw');
  const nav = page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
  for (const [label, route, content] of [
    ['全球', 'world', '.research-world-tabs'], ['題材', 'themes', '.theme-tile'],
    ['選股', 'screener', '.screener-row'], ['大盤', 'markets', '.index-card'],
    ['選股', 'screener', '.screener-row'], ['題材', 'themes', '.theme-tile'],
    ['全球', 'world', '.research-world-tabs'],
  ]) {
    await openDestination(page, nav, label!);
    await expect(page.locator('.site')).toHaveAttribute('data-page', route!);
    await expect(page.locator(content!).first()).toBeVisible();
    await expect(page.getByRole('alert').filter({ hasText: '此頁暫時無法開啟' })).toHaveCount(0);
  }
  expect(errors).toEqual([]);
});

test('a missing old deployment bundle offers reload into the new deployment and leaves navigation usable', async ({ page }) => {
  await fixtures(page);
  let fail = true;
  let newDeployment = false;
  let newWorldPageRequested = false;
  page.on('request', request => {
    if (/\/WorldPage-[\w-]+\.js\?deployment=new$/.test(request.url())) newWorldPageRequested = true;
  });
  // Model an open old tab across a deployment: reload serves the new graph's
  // fresh lazy URL. WebKit retains failed module URLs even across reloads, so
  // merely making the exact old URL available again does not model a release.
  await page.route('**/assets/index-*.js', async route => {
    const response = await route.fetch();
    let body = await response.text();
    if (!fail) {
      body = body.replace(/WorldPage-[\w-]+\.js/g, match => `${match}?deployment=new`);
      // Vite also emits dependency chunks named index-*.js. A later dependency
      // response must not erase evidence that the fresh entry was already served.
      newDeployment ||= body.includes('?deployment=new');
    }
    await route.fulfill({ response, body });
  });
  await page.route('**/assets/WorldPage-*.js', route => fail
    ? route.fulfill({ status: 404, headers: { 'cache-control': 'no-store' }, body: 'temporary bundle unavailable' }) : route.continue());
  await page.goto('./?page=markets&market=tw');
  const nav = page.getByRole('navigation', { name: '主要頁面' }).filter({ visible: true });
  await openDestination(page, nav, '全球');
  const fallback = page.getByRole('alert').filter({ hasText: '此頁暫時無法開啟' });
  await expect(fallback).toBeVisible();
  await nav.getByRole('button', { name: '選股', exact: true }).click();
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await openDestination(page, nav, '全球');
  await expect(fallback).toBeVisible();
  fail = false;
  await fallback.getByRole('button', { name: '重新載入', exact: true }).click();
  await expect.poll(() => newDeployment).toBe(true);
  await expect.poll(() => newWorldPageRequested).toBe(true);
  await expect(page.locator('.research-world-tabs')).toBeVisible();
  await expect(fallback).toHaveCount(0);
});

for (const stillBroken of [false, true]) {
  test(`expired chart chunks reload the same symbol and timeframe only once (new build broken: ${stillBroken})`, async ({ page }) => {
    await fixtures(page);
    // Keep the same absent archive, before speculative connections can leave a
    // torn-down document. The normal network guard still blocks all else.
    await page.addInitScript(() => {
      const originalFetch = window.fetch.bind(window);
      window.fetch = (input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.startsWith('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/')) {
          return Promise.resolve(new Response(null, { status: 404 }));
        }
        return originalFetch(input, init);
      };
    });
    const oldEntry = 'index-OLDTEST1.js';
    const newEntry = 'index-NEWTEST1.js';
    const latestEntry = 'index-NEWTEST2.js';
    const latestChart = 'ChartPage-NEWTEST2.js';
    const oldFinancials = 'FinancialsPage-OLDTEST1.js';
    const newFinancials = 'FinancialsPage-NEWTEST2.js';
    let publishedEntry = stillBroken ? latestEntry : newEntry;
    let servedEntry = newEntry;
    let consumedReleaseSeen = false;
    if (stillBroken) {
      await page.exposeFunction('atlasTestReadConsumedRelease', () => { consumedReleaseSeen = true; });
      await page.addInitScript(() => {
        const get = Storage.prototype.getItem;
        Storage.prototype.getItem = function (key) {
          const value = get.call(this, key);
          if (this === sessionStorage && key.startsWith('atlas:screener:expired-build-reload:release:') && value === '1') {
            void (window as Window & { atlasTestReadConsumedRelease?: () => Promise<void> }).atlasTestReadConsumedRelease?.();
          }
          return value;
        };
      });
    }
    const oldChart = 'ChartPage-OLDTEST1.js';
    const newChart = 'ChartPage-NEWTEST1.js';
    let actualEntry = '';
    let actualChart = '';
    let actualFinancials = '';
    // Vite preload and the dynamic import can both request the same URL.
    const chartVisits = new Set<string>();
    const navigations: string[] = [];
    const probes: Array<{ url: string; referrer: string | null }> = [];
    const headers = (url: string) => ({ url: new URL('asset-generations.json', url).href, referrer: null });
    await page.route('**/asset-generations.json', async route => {
      probes.push({ url: route.request().url(), referrer: route.request().headers().referer ?? null });
      await route.fulfill({ json: { version: 1, generations: [[publishedEntry, publishedEntry === latestEntry && !stillBroken ? newFinancials : newChart]] } });
    });
    await page.route(url => url.pathname.endsWith('/atlas/') && url.searchParams.has('page'), async route => {
      navigations.push(route.request().url());
      const response = await route.fetch();
      const html = await response.text();
      const entry = /src="([^"]*\/assets\/index-[\w-]+\.js)"/.exec(html)?.[1];
      if (!entry) throw new Error('Could not locate the production entry script');
      actualEntry = entry;
      const alias = navigations.length > 1 ? servedEntry : oldEntry;
      await route.fulfill({ response, body: html.replace(entry, entry.replace(/[^/]+$/, alias)) });
    });
    await page.route(url => [oldEntry, newEntry, latestEntry].some(entry => url.pathname.endsWith('/' + entry)), async route => {
      const response = await route.fetch({ url: new URL(actualEntry, route.request().url()).href });
      const requestEntry = new URL(route.request().url()).pathname.split('/').pop();
      const alias = requestEntry === latestEntry ? latestChart : requestEntry === newEntry ? newChart : oldChart;
      const body = (await response.text())
        .replace(/ChartPage-[\w-]+\.js/g, match => { actualChart = match; return alias; })
        .replace(/FinancialsPage-[\w-]+\.js/g, match => {
          actualFinancials = match;
          return requestEntry === latestEntry ? newFinancials : oldFinancials;
        });
      await route.fulfill({ response, body });
    });
    await page.route(url => [oldChart, newChart, latestChart].some(chart => url.pathname.endsWith('/' + chart)), async route => {
      const alias = new URL(route.request().url()).pathname.split('/').pop()!;
      chartVisits.add(navigations.length + ':' + alias);
      if (alias === oldChart || (alias === newChart && stillBroken)) await route.fulfill({ status: 404, body: 'fixture: expired chart bundle' });
      else await route.fulfill({ response: await route.fetch({ url: new URL(actualChart, route.request().url()).href }) });
    });
    await page.route(url => [oldFinancials, newFinancials].some(asset => url.pathname.endsWith('/' + asset)), async route => {
      const alias = new URL(route.request().url()).pathname.split('/').pop()!;
      chartVisits.add(navigations.length + ':' + alias);
      if (alias === oldFinancials) await route.fulfill({ status: 404, body: 'fixture: expired financials bundle' });
      else await route.fulfill({ response: await route.fetch({ url: new URL(actualFinancials, route.request().url()).href }) });
    });
    await page.goto('./?page=markets&market=tw');
    await expect(page.locator('.site')).toHaveAttribute('data-page', 'markets');
    // Deliver the already-resolved chart target into the open tab through its
    // normal history listener (no real push, no auth/token fixtures needed).
    const target = await page.evaluate(() => {
      history.replaceState(history.state, '', '?page=chart&symbol=2330.TW&tf=1W#mock-opaque-handoff');
      dispatchEvent(new PopStateEvent('popstate', { state: history.state }));
      return location.href;
    });
    await expect.poll(() => navigations.length).toBe(2);
    await expect.poll(() => [...chartVisits]).toEqual(['1:' + oldChart, '2:' + newChart]);
    const reloadedTarget = new URL(target);
    reloadedTarget.hash = ''; // HTTP requests never transmit a fragment.
    expect(navigations[1]).toBe(reloadedTarget.href);
    await expect(page).toHaveURL(target);
    if (stillBroken) {
      await expect(page.getByRole('alert').filter({ hasText: '此頁暫時無法開啟' })
        .getByRole('button', { name: '重新載入', exact: true })).toBeVisible();
    } else {
      await expect(page.locator('.site')).toHaveAttribute('data-page', 'chart');
      await expect(page.locator('canvas').first()).toBeVisible();
    }
    if (stillBroken) {
      // A different stale entry was served, but the release manifest is unchanged.
      // Let the second proof request finish, then require exactly one navigation.
      await expect.poll(() => consumedReleaseSeen).toBe(true);
      expect(probes).toEqual([headers(navigations[0]), headers(navigations[0])]);
      expect(navigations).toHaveLength(2);
      return;
    }
    expect(probes).toEqual([headers(navigations[0])]);
    expect(navigations).toHaveLength(2);

    // Leave the same B document and chart open. C publishes, then the user
    // opens a different lazy route that B never loaded, so a cache hit of the
    // successfully loaded chart can't hide the new expired-module failure.
    publishedEntry = servedEntry = latestEntry;
    const nextTarget = await page.evaluate(() => {
      history.replaceState(history.state, '', '?page=financials&symbol=2317.TW&tf=1M#second-opaque-handoff');
      dispatchEvent(new PopStateEvent('popstate', { state: history.state }));
      return location.href;
    });
    await expect.poll(() => navigations.length).toBe(3);
    await expect.poll(() => [...chartVisits]).toEqual(['1:' + oldChart, '2:' + newChart, '2:' + oldFinancials, '3:' + newFinancials]);
    await expect(page).toHaveURL(nextTarget);
    await expect(page.locator('.site')).toHaveAttribute('data-page', 'financials');
    await expect(page.getByRole('button', { name: '切換股票（目前 2317.TW）' })).toBeVisible();
    expect(probes).toEqual([headers(navigations[0]), headers(navigations[1])]);
    expect(navigations).toHaveLength(3);
  });
}
