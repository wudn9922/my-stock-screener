import { secProxy } from './src/fundamentals/secProxy';
import { defineConfig } from 'vitest/config';
import { prepareQuarantine } from './scripts/prepare-kline-quarantine';
import { fileURLToPath } from 'node:url';
import { loadEnv } from 'vite';
import { marketProxyCsp } from './src/app/marketProxyCsp';
import react from '@vitejs/plugin-react';
import { versionedServiceWorker } from './src/app/buildPlugins';
import { yahooProxy } from './src/market-data/yahooProxy';
export default defineConfig(({ mode }) => {
  prepareQuarantine();
  const env = loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), 'VITE_');
  const isStaticHosting = process.env.VITE_STATIC_HOSTING === '1';
  // Playwright can serve local fixtures, but local dev API paths must never
  // silently forward to Yahoo or SEC from a test.
  const allowUpstream = !isStaticHosting && process.env.ATLAS_TEST_LOCAL_NETWORK !== '1';
  return {
  base: process.env.VITE_PUBLIC_BASE || '/',
  plugins: [
    react(),
    marketProxyCsp(process.env.VITE_MARKET_PROXY_URL || env.VITE_MARKET_PROXY_URL),
    ...(allowUpstream ? [yahooProxy(), secProxy()] : []),
    versionedServiceWorker(),
  ],
  test: {
    include: ['tests/**/*.test.ts', 'tests/**/*.test.tsx'],
    // Shared CI runners can stall a worker for several seconds (a pure fixture
    // parse once took 5.27s); 5s defaults turned that into spurious failures.
    testTimeout: 20_000,
    setupFiles: ['./tests/block-production-network.ts'],
  },
  server: { host: '0.0.0.0', port: 5173 },
  preview: { port: 4173 },
  build: {
    rollupOptions: {
      input: {
        index: fileURLToPath(new URL('./index.html', import.meta.url)),
        lineLogin: fileURLToPath(new URL('./line-login-launch.html', import.meta.url)),
      },
      onwarn(warning, warn) {
        // Lazy routes must not ship execution-order-dependent module cycles.
        if (warning.code === 'CYCLIC_CROSS_CHUNK_REEXPORT') throw new Error(warning.message);
        warn(warning);
      },
      output: {
        manualChunks: {
          chart: [
            'lightweight-charts',
            '@tradingview/lwc-toolkit/plugin-base',
            '@tradingview/lwc-toolkit/dimensions/positions',
          ],
          react: ['react', 'react-dom'],
          storage: ['zod', 'idb'],
          supabase: ['@supabase/supabase-js'],
        },
      },
    },
  },
  };
});
