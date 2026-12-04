import { defineConfig, devices } from '@playwright/test';
const chromiumLaunch = process.env.ATLAS_CHROMIUM_PATH ? { launchOptions: { executablePath: process.env.ATLAS_CHROMIUM_PATH } } : {};
export default defineConfig({
  testDir: 'e2e',
  timeout: 45000,
  expect: { timeout: 10000 },
  fullyParallel: false,
  workers: 1,
  outputDir: 'test-results/browser',
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report/browser' }]],
  use: {
    baseURL: 'http://127.0.0.1:5173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    {
      name: 'desktop-chromium',
      use: { ...devices['Desktop Chrome'], ...chromiumLaunch, viewport: { width: 1440, height: 900 } },
    },
    { name: 'mobile-chromium', use: { ...devices['iPhone 13'], ...chromiumLaunch, defaultBrowserType: 'chromium' } },
    { name: 'ipad-webkit', use: { ...devices['iPad Pro 11'] } },
    { name: 'iphone-webkit', use: { ...devices['iPhone 13'] } },
  ],
  webServer: {
    command: 'node node_modules/vite/bin/vite.js --host 127.0.0.1 --strictPort',
    env: { ATLAS_TEST_LOCAL_NETWORK: '1' },
    url: 'http://127.0.0.1:5173',
    reuseExistingServer: false,
  },
});
