import { test as base, type BrowserContext, type BrowserContextOptions } from '@playwright/test';
import { networkBoundary } from './network-boundary.mjs';
import { traceResizeLoops } from './resize-loop';
import { retryWebKitInternalError } from './webkit-navigation';

export type Boundary = Awaited<ReturnType<typeof networkBoundary>>;
type NetworkFixtures = {
  networkGuard: Boundary;
  isolatedContext: (options?: BrowserContextOptions) => Promise<BrowserContext>;
};
export const test = base.extend<NetworkFixtures>({
  networkGuard: [async ({ baseURL }, use) => {
    if (baseURL && !['127.0.0.1', 'localhost', '[::1]'].includes(new URL(baseURL).hostname)) {
      throw new Error('Playwright requires a loopback baseURL.');
    }
    const guard = await networkBoundary();
    try { await use(guard); } finally {
      await guard.close();
      guard.assertClean();
    }
  }, { auto: true }],
  proxy: async ({ networkGuard }, use) => use(networkGuard.proxy),
  context: async ({ context, networkGuard, browserName }, use, testInfo) => {
    await networkGuard.register(context);
    if (browserName === 'webkit') context.on('page', page => retryWebKitInternalError(page));
    const report = browserName === 'webkit' ? await traceResizeLoops(context, testInfo) : null;
    await use(context);
    await report?.();
  },
  request: async ({ playwright, baseURL, networkGuard }, use) => {
    const request = await playwright.request.newContext({ baseURL, proxy: networkGuard.proxy });
    try { await use(request); } finally { await request.dispose(); }
  },
  isolatedContext: async ({ browser, browserName, networkGuard, serviceWorkers }, use) => {
    const contexts: BrowserContext[] = [];
    try {
      await use(async (options) => {
        const context = await browser.newContext({
          serviceWorkers: serviceWorkers ?? 'block', ...options, proxy: networkGuard.proxy,
        });
        contexts.push(context);
        await networkGuard.register(context);
        if (browserName === 'webkit') context.on('page', page => retryWebKitInternalError(page));
        return context;
      });
    } finally { await Promise.all(contexts.map(context => context.close())); }
  },
});

export { expect } from '@playwright/test';
