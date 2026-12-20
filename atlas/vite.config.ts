import { fileURLToPath } from 'node:url';
import { defineConfig, loadConfigFromFile } from 'vite';
import { prepareQuarantine } from './scripts/prepare-kline-quarantine';

// Vite bundles its config *before* invoking the exported function. The Yahoo
// dev proxy imports KlineIntegrity, so importing it statically here would fail
// in a clean checkout before its verified projection could be materialized.
export default defineConfig(async env => {
  prepareQuarantine();
  const path = fileURLToPath(new URL('./vite.atlas.config.ts', import.meta.url));
  const loaded = await loadConfigFromFile(env, path);
  if (!loaded) throw new Error('Cannot load Atlas Vite configuration');
  return loaded.config;
});
