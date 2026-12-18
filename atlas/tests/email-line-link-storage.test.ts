import { afterEach, expect, it, vi } from 'vitest';
import { clearEmailLineLink, noteEmailLineLink } from '../src/auth/emailLineLink';

afterEach(() => vi.unstubAllGlobals());
it('does not start account linking without a durable intent for the original account', () => {
  vi.stubGlobal('sessionStorage', {
    setItem: () => { throw new Error('browser storage disabled'); },
    removeItem: () => { throw new Error('browser storage disabled'); },
  });
  expect(() => noteEmailLineLink('fixture-account')).toThrow('尚未開始連結');
  expect(() => clearEmailLineLink()).not.toThrow();
});
