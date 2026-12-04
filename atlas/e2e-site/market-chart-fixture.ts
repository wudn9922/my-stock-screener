import type { Page } from '@playwright/test';

export const mockMarketChartEndpoint = 'https://edge.test/functions/v1/market-chart';
export const loopbackMarketChartPath = '/__atlas_e2e/functions/v1/market-chart';

export async function useLoopbackMarketChart(page: Page) {
  // Intercept before WebKit can speculatively open a TLS tunnel to the synthetic
  // host. Only the two Yahoo fixture reads move; the network guard is unchanged.
  await page.addInitScript(({ source, destination }) => {
    if (location.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)) return;
    const fetchOriginal = window.fetch.bind(window);
    window.fetch = (input, init) => {
      const href = input instanceof Request ? input.url : String(input);
      const method = init?.method ?? (input instanceof Request ? input.method : 'GET');
      if (method.toUpperCase() !== 'GET' || !href.startsWith(source + '?')) return fetchOriginal(input, init);

      const url = new URL(href);
      const selectors = ['symbol', 'quotes', 'mexcMarket', 'mexcPair'].flatMap(key => url.searchParams.getAll(key));
      if (selectors.length !== 1 || !selectors[0] || !(url.searchParams.has('symbol') || url.searchParams.has('quotes')))
        return fetchOriginal(input, init);

      const target = new URL(destination + url.search, location.origin).href;
      return fetchOriginal(input instanceof Request ? new Request(target, input) : target, init);
    };
  }, { source: mockMarketChartEndpoint, destination: loopbackMarketChartPath });
}
