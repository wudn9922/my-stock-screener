import { mkdtempSync, writeFileSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { afterEach, expect, it } from 'vitest';
import { prepareQuarantine } from '../scripts/prepare-kline-quarantine';

const dir = () => mkdtempSync(join(tmpdir(), 'atlas-quarantine-'));
const roots: string[] = [];
afterEach(() => { for (const path of roots.splice(0)) rmSync(path, { recursive: true, force: true }); });
it('compiles a v1 quarantine prefix without reading/parsing the large event array', () => {
  const root = dir(); roots.push(root);
  const out = join(root, 'input.json');
  writeFileSync(join(root, 'kline-corrections.json'), '{"version":1,"quarantined":[{"symbol":"ABC","date":"2026-01-01"}],"events":[' + 'invalid'.repeat(10_000));
  prepareQuarantine(root, out);
  expect(JSON.parse(readFileSync(out, 'utf8'))).toEqual({ version: 1, quarantined: [{ symbol:'ABC', date:'2026-01-01' }] });
});
it('requires the v2 quarantine digest and never reads the event shards', () => {
  const root = dir(); roots.push(root);
  const out = join(root, 'input.json'), small = '{"version":1,"quarantined":[]}';
  writeFileSync(join(root, 'kline-quarantine.json'), small);
  writeFileSync(join(root, 'kline-corrections.json'), JSON.stringify({ version:2, shards:[{ file:'not-fetched' }], quarantineSha256:createHash('sha256').update(small).digest('hex') }));
  prepareQuarantine(root, out);
  expect(readFileSync(out, 'utf8')).toBe(small);
  writeFileSync(join(root, 'kline-quarantine.json'), small + ' ');
  expect(() => prepareQuarantine(root, out)).toThrow('mismatch');
});

it('bootstraps a cold Vite config before bundling anything that needs the quarantine projection', async () => {
  const { build } = await import('esbuild');
  const { fileURLToPath } = await import('node:url');
  const result = await build({
    entryPoints:[fileURLToPath(new URL('../vite.config.ts', import.meta.url))], bundle:true,
    write:false, platform:'node', packages:'external', format:'esm',
    plugins:[{ name:'no-prepared-projection', setup(api) {
      api.onResolve({ filter:/compiled-kline-quarantine/ }, () => {
        throw new Error('config tried to import the projection before bootstrap');
      });
    } }],
  });
  expect(result.outputFiles[0].text).toContain('loadConfigFromFile');
});
