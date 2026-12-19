import { ACCOUNT_KEY_PATTERN, LINE_USER_ID_PATTERN } from '../_shared/accountKeys.ts';
import type { PolicyDatabase } from '../_shared/storageAccess.ts';
import { ALERT_SETTINGS_DEFAULT, type AlertSettings } from './alertSettings.ts';
import { sendLinePushResult, type LineRetry } from './linePush.ts';
import { WebPushError, type PushMessage } from './webPush.ts';

const TABLE = 'atlas_alert_settings';
const FIELD = 'breakoutLine';
type Row = { settings: Record<string, unknown>; updated_at: string };
type Binding = { recipient: string; generation: string | null };
interface DeliveryDatabase extends PolicyDatabase {
  rpc(name: string, parameters: Record<string, unknown>): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
}
const LINK_GENERATION = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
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

async function lineBinding(db: PolicyDatabase, owner: string): Promise<Binding | null> {
  // Native LINE ownership persists when the optional email sign-in is removed.
  if (LINE_USER_ID_PATTERN.test(owner)) return { recipient: owner, generation: null };
  if (!ACCOUNT_KEY_PATTERN.test(owner)) return null;
  const { data, error } = await (db.from('atlas_account_links') as Query)
    .select('account_key,line_user_id,breakout_line_generation').eq('account_key', owner).maybeSingle();
  if (error) throw unavailable();
  const link = data as { account_key?: unknown; line_user_id?: unknown; breakout_line_generation?: unknown } | null;
  return link?.account_key === owner && typeof link.line_user_id === 'string' && LINE_USER_ID_PATTERN.test(link.line_user_id)
    && typeof link.breakout_line_generation === 'string' && LINK_GENERATION.test(link.breakout_line_generation)
    ? { recipient: link.line_user_id, generation: link.breakout_line_generation } : null;
}

async function destination(owner: string, { recipient, generation }: Binding) {
  const input = new TextEncoder().encode(JSON.stringify(['atlas-breakout-line-consent-v2', owner, recipient, generation]));
  const fingerprint = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', input)),
    byte => byte.toString(16).padStart(2, '0')).join('');
  // The old recipient-only proof deliberately does not carry over.
  return `v2:${fingerprint}`;
}

function storedConsent(row: Row | null): string | null {
  const value = row?.settings[FIELD];
  return typeof value === 'string' && /^v2:[a-f0-9]{64}$/.test(value) ? value : null;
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
    const available = transportConfigured && !!(await lineBinding(db, owner).catch(() => null));
    return { enabled: false, available };
  }
  const binding = transportConfigured ? await lineBinding(db, owner) : null;
  const fingerprint = binding ? await destination(owner, binding) : null;
  if (saving) {
    if (!fingerprint) throw new WebPushError(409, '請先確認此帳號已連結 LINE。', 'breakout_line_link');
    await write(db, owner, original, { ...(original?.settings ?? ALERT_SETTINGS_DEFAULT), [FIELD]: fingerprint });
  }
  const consent = storedConsent(original);
  // A temporary delivery outage must not prevent a previously opted-in
  // owner from revoking; a different actual recipient always requires consent.
  const enabled = saving || (fingerprint ? consent === fingerprint : !transportConfigured && consent !== null);
  return { enabled, available: !!fingerprint };
}

export function notifyBreakoutLine(
  db: DeliveryDatabase, owner: string, message: PushMessage, token: string, fetcher: typeof fetch, retry?: LineRetry,
) {
  return sendLinePushResult(db, owner, message, token, fetcher, retry, async recipient => {
    const binding = await lineBinding(db, owner);
    if (!binding || binding.recipient !== recipient) return false;
    // Final authorization is one database snapshot of the link, consent and
    // cloud grant, after resolving the destination and deriving the retry key.
    // The transport starts without another I/O step. An admitted send is
    // already in flight for the purpose of any later unlink or opt-out.
    const { data, error } = await db.rpc('atlas_breakout_line_admit', {
      owner_key: owner, line_recipient: recipient, link_generation: binding.generation,
      event_session_start: typeof retry === 'object' ? retry.sessionStartAt ?? null : null,
    });
    if (error) throw unavailable();
    return data === true;
  });
}
