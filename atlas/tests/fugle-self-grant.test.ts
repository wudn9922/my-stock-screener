import { describe, expect, it, vi } from 'vitest';
import { manageFugleSelfGrant, mayUseFugleAsSecondary, proveFugleSecondaryGrant } from '../../supabase/functions/_shared/fugleSelfGrant';

const owner = 'U' + '1'.repeat(32);
const secondary = 'E' + '2'.repeat(32);
const other = 'U' + '3'.repeat(32);

function database(lookup?: () => unknown) {
  const rows = new Map<string, string>();
  let missing = false;
  const from = vi.fn((name: string) => {
    expect(name).toBe('atlas_fugle_self_grant');
    const filter = new Map<string, string>();
    let remove = false;
    const result = () => {
      if (lookup) return lookup();
      if (missing) return { data: null, error: { code: '42P01' } };
      const actor = filter.get('owner_key') ?? '';
      if (remove) rows.delete(actor);
      const key = rows.get(actor);
      return { data: key && (!filter.has('secondary_key') || filter.get('secondary_key') === key) ? { secondary_key: key } : null, error: null };
    };
    const q = {
      select: () => q, eq: (column: string, value: string) => { filter.set(column, value); return q; },
      abortSignal: (signal: AbortSignal) => { expect(signal.aborted).toBe(false); return q; },
      delete: () => { remove = true; return q; }, maybeSingle: () => q,
      upsert: ({ owner_key, secondary_key }: { owner_key: string; secondary_key: string }) => {
        if (missing) return Promise.resolve({ data: null, error: { code: '42P01' } });
        rows.set(owner_key, secondary_key);
        return Promise.resolve({ data: null, error: null });
      },
      then: <T>(resolve: (r: ReturnType<typeof result>) => T) => Promise.resolve(result()).then(resolve),
    };
    return q;
  });
  return { from, rows, missing: () => { missing = true; } };
}

describe('Fugle self-only secondary grant', () => {
  it('rejects forged admins, absent owner confirmation and granting the primary account', async () => {
    const db = database();
    await expect(manageFugleSelfGrant(db, other, owner, true, { secondaryKey: other, confirmedOwnAccount: true })).rejects.toMatchObject({ status: 403 });
    await expect(manageFugleSelfGrant(db, owner, owner, true, { secondaryKey: secondary })).rejects.toMatchObject({ status: 400 });
    await expect(manageFugleSelfGrant(db, owner, owner, true, { secondaryKey: owner, confirmedOwnAccount: true })).rejects.toMatchObject({ status: 400 });
    await expect(manageFugleSelfGrant(db, owner, owner, false)).resolves.toEqual({ enabled: false, secondaryKey: null });
    await expect(manageFugleSelfGrant(db, owner, owner, false, { secondaryKey: null })).rejects.toMatchObject({ status: 503 });
    expect(db.from).not.toHaveBeenCalled();
  });
  it('only proves the exact secondary and distinguishes clean absence from a failed lookup', async () => {
    const db = database(), signal = new AbortController().signal;
    await expect(proveFugleSecondaryGrant(db, owner, owner, signal)).resolves.toBe('denied');
    await expect(proveFugleSecondaryGrant(db, owner, 'bad-key', signal)).resolves.toBe('denied');
    expect(db.from).not.toHaveBeenCalled();
    await expect(proveFugleSecondaryGrant(db, owner, secondary, signal)).resolves.toBe('denied');
    db.rows.set(owner, secondary);
    await expect(proveFugleSecondaryGrant(db, owner, secondary, signal)).resolves.toBe('allowed');
    await expect(proveFugleSecondaryGrant(db, owner, other, signal)).resolves.toBe('denied');
    db.missing();
    await expect(proveFugleSecondaryGrant(db, owner, secondary, signal)).resolves.toBe('unavailable');
  });
  it.each([
    ['missing fields', {}],
    ['no proof object', null],
    ['missing error field even with a key', { data:{ secondary_key:secondary } }],
    ['an array instead of the selected row', { data:[{ secondary_key:secondary }], error:null }],
    ['a row with no selected key', { data:{}, error:null }],
    ['an unrelated row despite the exact filter', { data:{ secondary_key:other }, error:null }],
    ['a successful-looking key beside an error', { data:{ secondary_key:secondary }, error:{ code:'offline' } }],
  ] as const)('does not grant or definitively deny %s', async (_why, output) => {
    const db = database(() => output);
    await expect(proveFugleSecondaryGrant(db, owner, secondary, new AbortController().signal)).resolves.toBe('unavailable');
  });
  it('does not authorize a row after abort or start an already-aborted lookup', async () => {
    const controller = new AbortController();
    const db = database(() => {
      controller.abort();
      return { data:{ secondary_key:secondary }, error:null };
    });
    await expect(proveFugleSecondaryGrant(db, owner, secondary, controller.signal)).resolves.toBe('unavailable');
    await expect(proveFugleSecondaryGrant(db, owner, secondary, controller.signal)).resolves.toBe('unavailable');
    expect(db.from).toHaveBeenCalledTimes(1);
  });
  it('checks the exact Atlas identity and replaces or revokes one grant without changing any storage grant', async () => {
    const db = database(), signal = new AbortController().signal;
    await manageFugleSelfGrant(db, owner, owner, true, { secondaryKey: secondary, confirmedOwnAccount: true });
    await expect(manageFugleSelfGrant(db, owner, owner, true)).resolves.toEqual({ enabled: true, secondaryKey: secondary });
    await expect(mayUseFugleAsSecondary(db, owner, secondary, signal)).resolves.toBe(true);
    await expect(mayUseFugleAsSecondary(db, other, secondary, signal)).resolves.toBe(false);
    await expect(mayUseFugleAsSecondary(db, owner, other, signal)).resolves.toBe(false);
    await manageFugleSelfGrant(db, owner, owner, true, { secondaryKey: other, confirmedOwnAccount: true });
    expect(db.rows.size).toBe(1);
    await expect(mayUseFugleAsSecondary(db, owner, secondary, signal)).resolves.toBe(false);
    await manageFugleSelfGrant(db, owner, owner, true, { secondaryKey: null });
    await expect(mayUseFugleAsSecondary(db, owner, other, signal)).resolves.toBe(false);
    db.missing();
    await expect(mayUseFugleAsSecondary(db, owner, secondary, signal)).resolves.toBe(false);
  });
});
