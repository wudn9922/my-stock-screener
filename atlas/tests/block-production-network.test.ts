import { expect, it } from 'vitest';
import { isProductionFetch } from './block-production-network';

it('rejects deployed Supabase and GitHub Pages calls before any network transport', async () => {
  await expect(fetch('https://example.supabase.co/rest/v1/profile')).rejects.toThrow('live Atlas service fetch');
  await expect(fetch(new Request('https://wudn9922.github.io/my-stock-screener/'))).rejects.toThrow('live Atlas service fetch');
  expect(isProductionFetch('http://localhost:4395/report/status.json')).toBe(false);
  expect(isProductionFetch('https://supabase.co.example.test')).toBe(false);
});
