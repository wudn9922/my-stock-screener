import { ACCOUNT_KEY_PATTERN, LINE_USER_ID_PATTERN } from './accountKeys.ts';
import { requireStorageAdmin, StorageAccessError } from './storageAccess.ts';

const TABLE = 'atlas_fugle_self_grant';
type Result = { data: { secondary_key?: string } | null; error: unknown };
type Query = PromiseLike<Result> & {
  select(columns: string): Query;
  eq(column: string, value: string): Query;
  abortSignal(signal: AbortSignal): Query;
  maybeSingle(): Query;
  upsert(value: Record<string, string>): Query;
  delete(): Query;
};
export type GrantDatabase = { from(table: string): unknown };
const table = (database: GrantDatabase) => database.from(TABLE) as Query;
const unavailable = () => new StorageAccessError(
  503, '富果副帳號授權尚未就緒，請確認功能開關及資料表。', 'FUGLE_SELF_GRANT_UNAVAILABLE',
);

const isSecondaryIdentity = (owner: string, account: string) =>
  LINE_USER_ID_PATTERN.test(owner) && ACCOUNT_KEY_PATTERN.test(account) && owner !== account;

const secondaryRow = (database: GrantDatabase, owner: string, account: string, signal: AbortSignal) =>
  table(database).select('secondary_key').eq('owner_key', owner).eq('secondary_key', account).abortSignal(signal).maybeSingle();

export async function mayUseFugleAsSecondary(database: GrantDatabase, owner: string, account: string, signal: AbortSignal) {
  if (!isSecondaryIdentity(owner, account) || signal.aborted) return false;
  const { data, error } = await secondaryRow(database, owner, account, signal);
  return !signal.aborted && !error && data?.secondary_key === account;
}

type SecondaryGrantProof = 'allowed' | 'denied' | 'unavailable';

/** The volume feed can distinguish a successful empty lookup from loss of evidence.
 * Legacy chart and listed-flow callers still use the boolean helper above. */
export async function proveFugleSecondaryGrant(database: GrantDatabase, owner: string, account: string,
  signal: AbortSignal): Promise<SecondaryGrantProof> {
  if (!isSecondaryIdentity(owner, account)) return 'denied';
  if (signal.aborted) return 'unavailable';
  try {
    const result = await secondaryRow(database, owner, account, signal);
    if (signal.aborted || !result || typeof result !== 'object' || Array.isArray(result) ||
        !Object.hasOwn(result, 'error') || result.error !== null || !Object.hasOwn(result, 'data')) return 'unavailable';
    const { data } = result;
    if (data === null) return 'denied';
    // The query filtered on both keys. A nonempty result for another account isn't
    // normal absence, and neither that result nor its errors leave this boundary.
    return data && typeof data === 'object' && !Array.isArray(data) && Object.hasOwn(data, 'secondary_key') &&
      data.secondary_key === account ? 'allowed' : 'unavailable';
  } catch {
    return 'unavailable';
  }
}

export async function manageFugleSelfGrant(database: GrantDatabase, actor: string, owner: string,
  enabled: boolean, input?: { secondaryKey?: unknown; confirmedOwnAccount?: unknown }) {
  requireStorageAdmin(actor, owner);
  if (!enabled) {
    if (input) throw unavailable();
    return { enabled: false, secondaryKey: null };
  }
  if (!input) {
    const { data, error } = await table(database).select('secondary_key').eq('owner_key', owner).maybeSingle();
    const key = data?.secondary_key;
    if (error || (data && (!key || !ACCOUNT_KEY_PATTERN.test(key) || key === owner))) throw unavailable();
    return { enabled: true, secondaryKey: key ?? null };
  }
  const key = input.secondaryKey;
  if (key !== null && (typeof key !== 'string' || !ACCOUNT_KEY_PATTERN.test(key) || key === owner || input.confirmedOwnAccount !== true)) {
    throw new StorageAccessError(400, '請輸入你的另一個 Atlas 帳號 key，並確認是本人使用。', 'INVALID_FUGLE_SELF_GRANT');
  }
  const { error } = key === null
    ? await table(database).delete().eq('owner_key', owner)
    : await table(database).upsert({ owner_key: owner, secondary_key: key, granted_at: new Date().toISOString() });
  if (error) throw unavailable();
  return { enabled: true, secondaryKey: key };
}
