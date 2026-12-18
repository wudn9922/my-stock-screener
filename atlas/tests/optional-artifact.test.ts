import { afterEach, expect, it, vi } from 'vitest';
import { dataHealth } from '../src/report/dataHealth';
import { forgetOptionalArtifactMissing, recordOptionalArtifactError, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from '../src/report/optionalArtifact';

afterEach(() => vi.unstubAllGlobals());
it('suppresses repeat 404s in the active page without writing to browser storage', () => {
  const blocked = { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn() };
  vi.stubGlobal('sessionStorage', blocked);
  vi.stubGlobal('localStorage', blocked);
  rememberOptionalArtifactMissing('report-a', 1000);
  expect(wasOptionalArtifactMissing('report-a', 899_999)).toBe(true);
  expect(wasOptionalArtifactMissing('report-a', 901_000)).toBe(false);
  expect(wasOptionalArtifactMissing('report-b', 1_001)).toBe(false);
  rememberOptionalArtifactMissing('report-a', 902_000);
  expect(wasOptionalArtifactMissing('report-a', 902_001)).toBe(true);
  forgetOptionalArtifactMissing('report-a');
  expect(wasOptionalArtifactMissing('report-a', 902_001)).toBe(false);
  for (const method of Object.values(blocked)) expect(method).not.toHaveBeenCalled();
});
it('reports real HTTP errors without suppressing subsequent requests', () => {
  vi.stubGlobal('sessionStorage', { getItem() { throw new Error('denied'); } });
  recordOptionalArtifactError('sample', 503);
  expect(wasOptionalArtifactMissing('sample')).toBe(false);
  expect(dataHealth.getSnapshot().find(e => e.label === 'sample')).toMatchObject({ status: 'error', detail: expect.stringContaining('503') });
});
