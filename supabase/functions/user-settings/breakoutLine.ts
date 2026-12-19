import { ACCOUNT_KEY_PATTERN } from '../_shared/accountKeys.ts';
import type { PolicyDatabase } from '../_shared/storageAccess.ts';
import { resolveLineRecipient } from '../_shared/accountIdentity.ts';
import { ALERT_SETTINGS_DEFAULT, type AlertSettings } from './alertSettings.ts';
import { sendLinePushResult, type LineRetry } from './linePush.ts';
import { WebPushError, type PushMessage } from './webPush.ts';

const TABLE = 'atlas_alert_settings';
const FIELD = 'breakoutLine';
type Row = { settings: Record<string, unknown>; updated_at: string };
interface Query {
  select(columns: string): Query;
  eq(column: string, value: string): Query;
  update(value: Record<string, unknown>): Query;
  insert(value: Record<string, unknown>): Query;
  maybeSingle(): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
}
const unavailable = () => new WebPushError(503, 'LINE 突破提醒設定暫時無法使用。', 'breakout_line');
const conflict = () => new WebPushError(409, '通知設定已有更新，請重新載入後再試。', 'breakout_line_conflict');
const table = (db: PolicyDatabase) => db.from(TABLE) as Query;

// Deployment attests which account the existing Cloud Run monitor actually
// watches. Cloud storage and administrator rank alone do not attest this.
export function configuredBreakoutMonitor(owner: string, configured: string | undefined): boolean {
  return !!configured && ACCOUNT_KEY_PATTERN.test(configured) && configured === owner;
}

async function read(db: PolicyDatabase, owner: string) {
  const { data, error } = await table(db).select('settings,updated_at').eq('line_user_id', owner).maybeSingle();
  if (error) throw unavailable();
  return data as Row | null;
}

async function write(db: PolicyDatabase, owner: string, previous: Row | null, settings: Record<string, unknown>) {
  const query = previous
    ? table(db).update({ settings }).eq('line_user_id', owner).eq('updated_at', previous.updated_at)
    : table(db).insert({ line_user_id: owner, settings });
  const { data, error } = await query.select('settings,updated_at').maybeSingle();
  if (error?.code === '23505' || (!data && !error)) throw conflict();
  if (error) throw unavailable();
  return data as Row;
}

// Only a match against the current server-resolved LINE recipient is consent;
// an account re-linked to somebody else must opt in again. Don't store their ID.
async function destination(owner: string, recipient: string) {
  const input = new TextEncoder().encode(JSON.stringify(['atlas-breakout-line-consent-v1', owner, recipient]));
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', input)),
    byte => byte.toString(16).padStart(2, '0')).join('');
}

function storedConsent(row: Row | null): string | null {
  const value = row?.settings[FIELD];
  return typeof value === 'string' && /^[a-f0-9]{64}$/.test(value) ? value : null;
}

export async function writeListAlertSettings(db: PolicyDatabase, owner: string, settings: AlertSettings) {
  const original = await read(db, owner);
  const consent = storedConsent(original);
  // The allowlisted, legacy per-list document cannot supply or erase consent.
  const saved = await write(db, owner, original, consent ? { ...settings, [FIELD]: consent } : settings);
  return { settings, updated_at: saved.updated_at };
}

export async function breakoutLinePreference(
  db: PolicyDatabase, owner: string, transportConfigured: boolean, saving: boolean, body: Record<string, unknown>,
) {
  // Explicitly refuse target accounts in direct API requests. Even an admin
  // can only change the account already verified by the shared Edge handler.
  if (Object.keys(body).some(key => key !== 'action' && key !== 'idToken' && !(saving && key === 'enabled'))
      || (saving && typeof body.enabled !== 'boolean'))
    throw new WebPushError(400, 'LINE 突破提醒只能設定自己的帳號。', 'breakout_line_preference');
  const original = await read(db, owner);
  if (saving && body.enabled === false) {
    // An owner can always revoke, even if LINE or account linking is temporarily unavailable.
    await write(db, owner, original, { ...(original?.settings ?? ALERT_SETTINGS_DEFAULT), [FIELD]: null });
    const available = transportConfigured && !!(await resolveLineRecipient(db, owner).catch(() => null));
    return { enabled: false, available };
  }
  const recipient = transportConfigured ? await resolveLineRecipient(db, owner) : null;
  const fingerprint = recipient ? await destination(owner, recipient) : null;
  if (saving) {
    if (!fingerprint) throw new WebPushError(409, '請先確認此帳號已連結 LINE。', 'breakout_line_link');
    await write(db, owner, original, { ...(original?.settings ?? ALERT_SETTINGS_DEFAULT), [FIELD]: fingerprint });
  }
  const consent = storedConsent(original);
  // A temporary delivery outage must not prevent a previously opted-in
  // owner from revoking; a different actual recipient always requires consent.
  const enabled = saving || (fingerprint ? consent === fingerprint : consent !== null);
  return { enabled, available: !!fingerprint };
}

export function notifyBreakoutLine(
  db: PolicyDatabase, owner: string, message: PushMessage, token: string, fetcher: typeof fetch, retry?: LineRetry,
) {
  return sendLinePushResult(db, owner, message, token, fetcher, retry, async recipient => {
    const fingerprint = await destination(owner, recipient);
    return storedConsent(await read(db, owner)) === fingerprint;
  });
}
