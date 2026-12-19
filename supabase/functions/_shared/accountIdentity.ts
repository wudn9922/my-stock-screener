import { ACCOUNT_KEY_PATTERN, LINE_USER_ID_PATTERN } from './accountKeys.ts';
import { isDeviceToken, resolveLineUser } from './deviceSession.ts';

interface VerifiedUser {
  id: string;
  email?: string;
  email_confirmed_at?: string;
  is_anonymous?: boolean;
}
interface LinkRow {
  account_key: string;
  line_user_id: string | null;
  updated_at?: string;
}
interface Lookup {
  select(columns: string): Lookup;
  eq(column: string, value: string): Lookup;
  maybeSingle(): PromiseLike<{ data: LinkRow | null; error: { code?: string } | null }>;
}
interface Database {
  from(table: string): unknown;
  rpc(name: string, parameters: Record<string, unknown>): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
  auth: {
    getUser(jwt: string): Promise<{ data: { user: VerifiedUser | null }; error: { status?: number } | null }>;
  };
}
type VerifyLine = (token: string) => Promise<string>;
type Credential = { token: string; bearer: boolean };
export type AccountIdentity =
  | { needsLink: true; authUserId: string; method: 'email' }
  | { accountKey: string; lineUserId: string | null; authUserId: string | null; method: 'email' | 'line' | 'device' };

const AUTH_USER_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const TOKEN_FORMAT = /^[\x21-\x7e]{1,8192}$/;
const LINKS_TABLE = 'atlas_account_links';
const REAUTH_SECONDS = 300;

export class AccountIdentityError extends Error {
  constructor(readonly status: number, message: string, readonly code: string) {
    super(message);
  }
}

const unavailable = () => new AccountIdentityError(503, '帳號服務暫時無法使用，請稍後再試。', 'ACCOUNT_UNAVAILABLE');
const invalidToken = () => new AccountIdentityError(401, '登入已失效，請重新登入。', 'INVALID_TOKEN');

/** Authorization explicitly selects Supabase Auth. Legacy clients supply a LINE/device token. */
export function readAccountCredential(headers: Headers, legacyToken?: unknown): Credential {
  const authorization = headers.get('authorization');
  if (authorization !== null) {
    return { token: /^Bearer (\S+)$/i.exec(authorization)?.[1] ?? '', bearer: true };
  }
  return { token: typeof legacyToken === 'string' ? legacyToken.trim() : '', bearer: false };
}

async function readLink(database: Pick<Database, 'from'>, column: 'auth_user_id' | 'account_key', value: string, timestamp = false) {
  const { data, error } = await (database.from(LINKS_TABLE) as Lookup)
    .select(timestamp ? 'account_key,line_user_id,updated_at' : 'account_key,line_user_id').eq(column, value).maybeSingle();
  if (error) throw unavailable();
  if (data && (!ACCOUNT_KEY_PATTERN.test(data.account_key)
    || (data.line_user_id !== null && !LINE_USER_ID_PATTERN.test(data.line_user_id)))) throw unavailable();
  return data;
}

export async function resolveAccount(database: Database, { token, bearer }: Credential, verifyLine: VerifyLine): Promise<AccountIdentity> {
  if (!TOKEN_FORMAT.test(token)) throw invalidToken();
  if (!bearer) {
    const id = await resolveLineUser(database, token, verifyLine);
    if (!(isDeviceToken(token) ? ACCOUNT_KEY_PATTERN : LINE_USER_ID_PATTERN).test(id)) throw invalidToken();
    return { accountKey: id, lineUserId: LINE_USER_ID_PATTERN.test(id) ? id : null, authUserId: null, method: isDeviceToken(token) ? 'device' : 'line' };
  }

  const { data: { user }, error } = await database.auth.getUser(token).catch(() => { throw unavailable(); });
  if (error && (error.status === undefined || error.status === 429 || error.status >= 500)) throw unavailable();
  if (error || !user || !AUTH_USER_ID.test(user.id) || !user.email || !user.email_confirmed_at || user.is_anonymous) throw invalidToken();
  const link = await readLink(database, 'auth_user_id', user.id);
  if (!link) return { needsLink: true, authUserId: user.id, method: 'email' };
  return { accountKey: link.account_key, lineUserId: link.line_user_id, authUserId: user.id, method: 'email' };
}

export function requireAccountKey(identity: AccountIdentity): string {
  if ('needsLink' in identity) throw new AccountIdentityError(403, '請先連結 LINE 或建立新帳號。', 'ACCOUNT_LINK_REQUIRED');
  return identity.accountKey;
}

/** U accounts always keep their LINE destination, including after the email login is unlinked. */
export async function resolveLineRecipient(database: Pick<Database, 'from'>, accountKey: string): Promise<string | null> {
  if (LINE_USER_ID_PATTERN.test(accountKey)) return accountKey;
  if (!ACCOUNT_KEY_PATTERN.test(accountKey)) return null;
  return (await readLink(database, 'account_key', accountKey))?.line_user_id ?? null;
}

/** A stable event must never be replayed to a newly linked LINE account. */
export async function resolveStableLineRecipient(database: Pick<Database, 'from'>, accountKey: string, sessionStartAt?: string) {
  if (LINE_USER_ID_PATTERN.test(accountKey)) return accountKey; // Permanent native LINE owner key.
  if (!ACCOUNT_KEY_PATTERN.test(accountKey) || !sessionStartAt) return null;
  const start = Date.parse(sessionStartAt);
  if (!Number.isFinite(start) || new Date(start).toISOString() !== sessionStartAt) return null;
  const row = await readLink(database, 'account_key', accountKey, true);
  // Date.parse truncates sub-ms DB timestamps; equality is not proof the link predates midnight.
  const changed = Date.parse(row?.updated_at ?? '');
  return row?.account_key === accountKey && row.line_user_id && Number.isFinite(changed) && changed < start
    ? row.line_user_id : null;
}

function hasRecentEmailVerification(token: string, now: number) {
  // Only inspect the AMR claim after auth.getUser has verified this exact JWT.
  // Refreshing a token changes iat but preserves the original authentication timestamps.
  try {
    const payload = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    const { amr } = JSON.parse(atob(payload));
    return Array.isArray(amr) && amr.some((entry) => entry && (entry.method === 'otp' || entry.method === 'magiclink')
      && Number.isFinite(entry.timestamp) && entry.timestamp <= now && entry.timestamp >= now - REAUTH_SECONDS);
  } catch {
    return false;
  }
}

function status(identity: AccountIdentity) {
  if ('needsLink' in identity) return { needsLink: true };
  const { accountKey, lineUserId, method } = identity;
  return { needsLink: false, accountKey, lineUserId, method };
}

export async function handleAccountAction(
  database: Database, credential: Credential, verifyLine: VerifyLine, action: string, body: Record<string, unknown>,
  now = Math.floor(Date.now() / 1000),
) {
  const identity = await resolveAccount(database, credential, verifyLine);
  if (action === 'account.status') return status(identity);
  if (!identity.authUserId) throw new AccountIdentityError(403, '請先使用信箱登入。', 'EMAIL_LOGIN_REQUIRED');

  let lineId: string | null = null;
  if (action === 'account.linkLine') {
    if (typeof body.lineIdToken !== 'string' || !TOKEN_FORMAT.test(body.lineIdToken) || isDeviceToken(body.lineIdToken)) throw invalidToken();
    lineId = await verifyLine(body.lineIdToken);
    if (!LINE_USER_ID_PATTERN.test(lineId)) throw invalidToken();
  } else if (action === 'account.unlinkLine') {
    if (!hasRecentEmailVerification(credential.token, now))
      throw new AccountIdentityError(403, '請重新驗證信箱後再解除 LINE 連結。', 'ACCOUNT_REAUTH_REQUIRED');
    if ('needsLink' in identity || !identity.lineUserId) return status(identity);
    lineId = identity.lineUserId;
  } else if (action !== 'account.createEmailAccount') {
    throw new AccountIdentityError(400, '帳號操作不正確。', 'INVALID_ACCOUNT_ACTION');
  }

  const { data, error } = await database.rpc('atlas_update_account_link', {
    operation: action,
    auth_id: identity.authUserId,
    line_id: lineId,
  });
  if (error?.code === '23505')
    throw new AccountIdentityError(409, '此 LINE 帳號已連結其他信箱，或此帳號已連結另一個 LINE 帳號。', 'ACCOUNT_LINE_CONFLICT');
  if (error || !data || typeof data !== 'object') throw unavailable();
  const result = data as { accountKey?: string; lineUserId?: string | null; needsLink?: boolean };
  if (result.needsLink === true) return { needsLink: true };
  if (!result.accountKey || !ACCOUNT_KEY_PATTERN.test(result.accountKey)) throw unavailable();
  return status({
    accountKey: result.accountKey, lineUserId: result.lineUserId ?? null,
    authUserId: identity.authUserId, method: 'email',
  });
}
