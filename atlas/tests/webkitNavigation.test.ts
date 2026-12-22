import { describe, expect, it, vi } from 'vitest';
import { retryWebKitInternalError } from '../e2e-support/webkit-navigation';

const internal = new Error('page.goto: WebKit encountered an internal error\nCall log: …');

function fakePage(...results: (Error | string)[]) {
  const native = vi.fn(async (..._args: unknown[]) => {
    const next = results.shift();
    if (next instanceof Error) throw next;
    return next;
  });
  const page = { goto: native, reload: native };
  retryWebKitInternalError(page, () => {});
  return { page: page as unknown as Record<'goto' | 'reload', (...args: unknown[]) => Promise<unknown>>, native };
}

describe('WebKit navigation retry', () => {
  it('navigates once more with the same arguments after a WebKit internal error', async () => {
    const { page, native } = fakePage(internal, 'loaded', internal, 'reloaded');
    expect(await page.goto('./?page=x', { waitUntil: 'commit' })).toBe('loaded');
    expect(native.mock.calls).toEqual([['./?page=x', { waitUntil: 'commit' }], ['./?page=x', { waitUntil: 'commit' }]]);
    expect(await page.reload()).toBe('reloaded');
  });

  it('keeps a repeated internal error and every other failure', async () => {
    await expect(fakePage(internal, internal).page.goto('./')).rejects.toBe(internal);
    const timeout = new Error('page.goto: Timeout 60000ms exceeded.');
    const { page, native } = fakePage(timeout, 'never');
    await expect(page.goto('./')).rejects.toBe(timeout);
    expect(native).toHaveBeenCalledTimes(1);
  });
});
