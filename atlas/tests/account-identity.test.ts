import { describe, expect, it, vi } from 'vitest';
import { handleAccountAction, readAccountCredential, requireAccountKey, resolveAccount, resolveLineRecipient } from '../../supabase/functions/_shared/accountIdentity';
import { adminLineId, parseStorageUserId } from '../../supabase/functions/_shared/storageAccess';
import { verifyLineIdTokenWith } from '../../supabase/functions/_shared/lineIdToken';
import { sendLinePush } from '../../supabase/functions/user-settings/linePush';

const authUserId = '0eb52619-8d76-4549-96f4-a06414637842';
const E = 'E' + authUserId.replaceAll('-', '');
const U = 'U' + '1'.repeat(32);
const legacy = { token: 'line-fixture', bearer: false };
const email = { token: 'email-fixture', bearer: true };
const verifyLine = async () => U;

function fixture(row: { account_key: string; line_user_id: string | null } | null = null) {
  const query = {
    select: vi.fn(() => query),
    eq: vi.fn(() => query),
    maybeSingle: vi.fn(async () => ({ data: row, error: null })),
  };
  const from = vi.fn((_table: string) => query);
  const rpc = vi.fn(async (_name: string, _params: Record<string, unknown>) => ({
    data: { accountKey: E, lineUserId: null } as unknown,
    error: null as { code?: string } | null,
  }));
  const getUser = vi.fn(async (_token: string) => ({
    data: { user: { id: authUserId, email: 'fixture@example.invalid', email_confirmed_at: 'fixture' } },
    error: null,
  }));
  return { from, rpc, auth: { getUser }, query };
}

describe('Atlas account identity', () => {
  it('keeps LINE and remembered device on the same account without looking up links', async () => {
    const db = fixture();
    db.rpc.mockResolvedValueOnce({ data: { status: 'active', userId: U }, error: null });
    expect(await resolveAccount(db, legacy, verifyLine)).toEqual({ accountKey: U, lineUserId: U, method: 'line', authUserId: null });
    expect(await resolveAccount(db, { token: 'atlasdev.' + 'a'.repeat(43), bearer: false }, verifyLine))
      .toEqual({ accountKey: U, lineUserId: U, method: 'device', authUserId: null });
    expect(db.from).not.toHaveBeenCalled();
    expect(db.auth.getUser).not.toHaveBeenCalled();
  });

  it('verifies bearer with Supabase and matches the link by auth user ID', async () => {
    const db = fixture({ account_key: E, line_user_id: U });
    const credential = readAccountCredential(new Headers({ authorization: 'Bearer email-fixture' }), 'other-token');
    expect(await resolveAccount(db, credential, verifyLine)).toEqual({ accountKey: E, lineUserId: U, method: 'email', authUserId });
    expect(db.auth.getUser).toHaveBeenCalledWith('email-fixture');
    expect(db.query.eq).toHaveBeenCalledWith('auth_user_id', authUserId);
  });

  it('blocks all ownership lookups for an unlinked verified email and reports needsLink', async () => {
    const db = fixture();
    const identity = await resolveAccount(db, email, verifyLine);
    expect(() => requireAccountKey(identity)).toThrow(expect.objectContaining({ status: 403, code: 'ACCOUNT_LINK_REQUIRED' }));
    expect(await handleAccountAction(db, email, verifyLine, 'account.status', {})).toEqual({ needsLink: true });
    expect(db.from.mock.calls.flat()).toEqual(['atlas_account_links', 'atlas_account_links']);
    expect(db.rpc).not.toHaveBeenCalled();
  });

  it('maps a database uniqueness conflict to a 409, with no caller-supplied ownership', async () => {
    const db = fixture();
    db.rpc.mockResolvedValueOnce({ data: null, error: { code: '23505' } });
    await expect(handleAccountAction(db, email, verifyLine, 'account.linkLine', { accountKey: E, lineIdToken: 'line-fixture' }))
      .rejects.toMatchObject({ status: 409, code: 'ACCOUNT_LINE_CONFLICT' });
    expect(db.rpc).toHaveBeenCalledWith('atlas_update_account_link', { operation: 'account.linkLine', auth_id: authUserId, line_id: U });
  });

  it('requires a recent OTP sign-in for unlinking, even when the access token was refreshed recently', async () => {
    const db = fixture({ account_key: E, line_user_id: U });
    const credential = (timestamp: number) => ({
      token: 'header.' + btoa(JSON.stringify({ iat: 1000, amr: [{ method: 'otp', timestamp }] })) + '.signature',
      bearer: true,
    });
    await expect(handleAccountAction(db, credential(600), verifyLine, 'account.unlinkLine', {}, 1000))
      .rejects.toMatchObject({ status: 403, code: 'ACCOUNT_REAUTH_REQUIRED' });
    expect(db.rpc).not.toHaveBeenCalled();
    expect(await handleAccountAction(db, credential(995), verifyLine, 'account.unlinkLine', {}, 1000))
      .toEqual({ needsLink: false, accountKey: E, lineUserId: null, method: 'email' });
    expect(db.rpc).toHaveBeenCalledWith('atlas_update_account_link', { operation: 'account.unlinkLine', auth_id: authUserId, line_id: U });
  });

  it('accepts E for storage ownership while requiring U for LINE proofs and the admin override', async () => {
    expect(parseStorageUserId(E)).toBe(E);
    expect(() => adminLineId(E)).toThrow();
    await expect(verifyLineIdTokenWith(legacy.token, { channelId: 'test', fetcher: async () => Response.json({ sub: E }) }))
      .rejects.toMatchObject({ status: 401 });
    const db = fixture({ account_key: E, line_user_id: U });
    expect(await resolveLineRecipient(db, U)).toBe(U);
    expect(db.from).not.toHaveBeenCalled();
    expect(await resolveLineRecipient(db, E)).toBe(U);
    expect(db.query.eq).toHaveBeenCalledWith('account_key', E);
  });

  it('sends LINE only for a resolved LINE recipient', async () => {
    const message = { title: 'Atlas', body: '測試通知', url: '' };
    const fetcher = vi.fn<typeof fetch>(async () => new Response(null, { status: 200 }));
    await sendLinePush(fixture({ account_key: E, line_user_id: null }), E, message, 'fixture', fetcher);
    expect(fetcher).not.toHaveBeenCalled();
    await sendLinePush(fixture({ account_key: E, line_user_id: U }), E, message, 'fixture', fetcher);
    expect(JSON.parse(String(fetcher.mock.calls[0]?.[1]?.body))).toMatchObject({ to: U });
  });
});
