import { afterEach, expect, it, vi } from 'vitest';
import { dataHealth } from '../src/report/dataHealth';
import { forgetOptionalArtifactMissing, recordOptionalArtifactError, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from '../src/report/optionalArtifact';

afterEach(() => vi.unstubAllGlobals());
it('suppresses repeat 404s across same-session route reloads for a bounded time', () => {
  const receipt = new Map();
  vi.stubGlobal('sessionStorage', { getItem: (key: string) => receipt.get(key) ?? null, setItem: (key: string, value: string) => receipt.set(key, value), removeItem: (key: string) => receipt.delete(key) });
  rememberOptionalArtifactMissing('report-a', 1000);
  expect(wasOptionalArtifactMissing('report-a', 899_999)).toBe(true);
  expect(wasOptionalArtifactMissing('report-a', 901_000)).toBe(false);
  expect(wasOptionalArtifactMissing('report-b', 1_001)).toBe(false);
  forgetOptionalArtifactMissing('report-a');
  expect(wasOptionalArtifactMissing('report-a', 1_001)).toBe(false);
});
it('reports real HTTP errors without suppressing subsequent requests', () => {
  vi.stubGlobal('sessionStorage', { getItem() { throw new Error('denied'); } });
  recordOptionalArtifactError('sample', 503);
  expect(wasOptionalArtifactMissing('sample')).toBe(false);
  expect(dataHealth.getSnapshot().find(e => e.label === 'sample')).toMatchObject({ status: 'error', detail: expect.stringContaining('503') });
});
