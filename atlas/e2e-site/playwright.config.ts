import { defineConfig, devices } from '@playwright/test';
const chromiumLaunch = process.env.ATLAS_CHROMIUM_PATH ? { launchOptions: { executablePath: process.env.ATLAS_CHROMIUM_PATH } } : {};

/** Screener-site shell (report pages, search, navigation) against mocked report and market data. */
export default defineConfig({
  testDir: '.',
  timeout: 60000,
  expect: { timeout: 10000 },
  workers: 1,
  fullyParallel: false,
  outputDir: '../test-results/site',
  reporter: [['list']],
  use: {
    baseURL: 'http://127.0.0.1:4177/my-stock-screener/atlas/',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    serviceWorkers: 'block',
    locale: 'zh-TW',
    timezoneId: 'Asia/Taipei',
  },
  projects: [
    { name: 'desktop-chromium', use: { ...devices['Desktop Chrome'], ...chromiumLaunch, viewport: { width: 1440, height: 900 } } },
    { name: 'mobile-chromium', use: { ...devices['iPhone 13'], ...chromiumLaunch, defaultBrowserType: 'chromium' } },
    { name: 'iphone-webkit', use: { ...devices['iPhone 13'] } },
    {
      name: 'ipad-air-portrait-webkit',
      testMatch: ['chart-resume.spec.ts', 'foreign-flow.spec.ts', 'rut-volume.spec.ts', 'mexc.spec.ts', 'mexc-drawings.spec.ts', 'financials.spec.ts', 'screener-monthly-revenue.spec.ts', 'screener-growth-source.spec.ts', 'screener-pe.spec.ts', 'breakout-warning.spec.ts'],
      grep: /\[P10-READER\]|\[foreign-flow\]|\[rut-volume\]|\[mexc-chart\]|\[chart-resume\]|\[PR419\]|\[MR-FAILSAFE\]|\[GROWTH-FAILSAFE\]|\[VALUATION-FAILSAFE\]|Taiwan statement table choices/,
      use: { ...devices['iPad (gen 7)'], viewport: { width: 820, height: 1180 }, contextOptions: { screen: { width: 820, height: 1180 } } },
    },
    {
      name: 'ipad-air-landscape-webkit',
      testMatch: ['chart-resume.spec.ts', 'foreign-flow.spec.ts', 'rut-volume.spec.ts', 'mexc.spec.ts', 'mexc-drawings.spec.ts', 'financials.spec.ts', 'screener-monthly-revenue.spec.ts', 'screener-growth-source.spec.ts', 'screener-pe.spec.ts', 'breakout-warning.spec.ts'],
      grep: /\[P10-READER\]|\[foreign-flow\]|\[rut-volume\]|\[mexc-chart\]|\[chart-resume\]|\[PR419\]|\[MR-FAILSAFE\]|\[GROWTH-FAILSAFE\]|\[VALUATION-FAILSAFE\]|Taiwan statement table choices/,
      use: { ...devices['iPad (gen 7) landscape'], viewport: { width: 1180, height: 820 }, contextOptions: { screen: { width: 1180, height: 820 } } },
    },
  ],
  webServer: {
    command: 'node e2e-site/serve.mjs',
    cwd: '..',
    url: 'http://127.0.0.1:4177/my-stock-screener/atlas/',
    reuseExistingServer: false,
    timeout: 180000,
  },
});
