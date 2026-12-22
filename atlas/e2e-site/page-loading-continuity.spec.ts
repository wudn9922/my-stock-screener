import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';

const cases = [
  { page: 'screener', chunk: 'ScreenerPage', params: '&group=tw_all', waiting: '載入每日報告…', ready: '.screener-row' },
  { page: 'world', chunk: 'WorldPage', params: '&view=indices', waiting: '載入每日報告…', ready: '.world-chart-card' },
  { page: 'warrants', chunk: 'WarrantsPage', params: '&symbol=2330.TW', waiting: '載入官方權證清單…', ready: '.warrant-paging' },
] as const;

function latch() {
  let release!: () => void;
  const promise = new Promise<void>(resolve => { release = resolve; });
  return { promise, release };
}

for (const item of cases) {
  test(`page handoff: ${item.page} keeps visible loading until its content is painted`, async ({ page }) => {
    const chunk = latch(), data = latch();
    await mockSite(page, { report: buildReport(4) });
    await page.route(`**/assets/${item.chunk}-*.js`, async route => { await chunk.promise; await route.continue(); });
    await page.route(item.page === 'warrants' ? '**/report/warrants/2330.TW.json' : '**/report/latest.json', async route => {
      await data.promise;
      if (item.page === 'warrants') {
        await route.fulfill({ json: { version: 1, underlying: '2330.TW', asOf: { TWSE: '2026-12-21', TPEx: '2026-12-21' }, warrants: [] } });
      } else {
        await route.fallback();
      }
    });
    // Hold the actual browser's entrance animation at its first frame, if there is
    // one. This makes the slow first paint deterministic without sleeping or injecting CSS.
    await page.addInitScript((name) => {
      const seen = new WeakSet<Element>();
      new MutationObserver(() => {
        const panel = document.querySelector(`.kept-page[data-kept-page="${name}"] > .page`);
        if (!panel || seen.has(panel)) return;
        seen.add(panel);
        for (const animation of panel.getAnimations()) {
          animation.pause();
          animation.currentTime = 0;
        }
      }).observe(document, { childList: true, subtree: true });
    }, item.page);
    const active = page.locator(`.kept-page[data-kept-page="${item.page}"]`);
    const root = active.locator(':scope > .page');
    try {
      await page.goto(`./?page=${item.page}${item.params}`, { waitUntil: 'commit' });
      const loading = active.getByRole('status', { name: '' }).filter({ hasText: '載入中…' });
      await expect(loading).toBeInViewport();
      await expect(loading).toHaveCSS('opacity', '1');
      chunk.release();
      await expect(active.getByText(item.waiting, { exact: true })).toBeInViewport();
      // Playwright's toBeVisible alone also passes for an opacity-zero parent.
      await expect(root).toHaveCSS('opacity', '1');
      data.release();
      await expect(active.locator(item.ready).first()).toBeVisible();
      await expect(active.getByText(item.waiting, { exact: true })).toHaveCount(0);
      await expect(root).toHaveCSS('opacity', '1');
    } finally {
      chunk.release(); data.release();
    }
  });
}
