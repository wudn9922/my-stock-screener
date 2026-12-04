import type { Page } from '@playwright/test';

export const optionalTaiwanArchiveIndex =
  'https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/index/tw/2330.TW.json';

const missingArchiveFixture = '/__atlas_e2e/2330-tw-archive-index.json';

export async function mockMissingTaiwanArchiveIndex(page: Page) {
  await page.route(
    url => url.protocol === 'http:' &&
      ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) &&
      url.pathname === missingArchiveFixture && !url.search,
    route => route.request().method() === 'GET'
      ? route.fulfill({ status: 404, headers: { 'x-atlas-test-fixture': 'archive-unavailable' } })
      : route.fallback(),
  );
  // These financial-table tests use the retained financial records, not this
  // optional K-line archive. Redirect its exact GET before WebKit can open an
  // external TLS connection, even if the visitor closes before the GET settles.
  // Keep the fetch lifecycle (including AbortSignal), and redirect nothing else.
  await page.addInitScript(({ archive, local }) => {
    const fetchOriginal = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const href = input instanceof Request ? input.url : String(input);
      const method = init?.method ?? (input instanceof Request ? input.method : 'GET');
      if (href !== archive || method.toUpperCase() !== 'GET') return fetchOriginal(input, init);

      const destination = new URL(local, location.href).href;
      return fetchOriginal(
        input instanceof Request ? new Request(destination, input) : destination,
        init,
      );
    };
  }, { archive: optionalTaiwanArchiveIndex, local: missingArchiveFixture });
}
