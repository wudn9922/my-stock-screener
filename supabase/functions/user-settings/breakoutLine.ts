import type { PolicyDatabase } from '../_shared/storageAccess.ts';
import { LINE_USER_ID_PATTERN } from '../_shared/accountKeys.ts';
import { resolveLineRecipient } from '../_shared/accountIdentity.ts';
import { ALERT_SETTINGS_DEFAULT, type AlertSettings } from './alertSettings.ts';
import { WebPushError, type PushMessage } from './webPush.ts';

const TABLE = 'atlas_alert_settings';
const COLUMN = 'breakoutLine';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const STATES = ['off', 'on', 'suspended'] as const;
type State = typeof STATES[number];
export type BreakoutLineOutcome = 'accepted' | 'disabled' | 'unlinked' | 'invalid' | 'forbidden' | 'rate-limited' | 'unavailable' | 'failed';
type Stored = { settings: Record<string, unknown>; updated_at: string };
type Preference = { available: boolean; enabled: boolean; suspended: boolean };
type LineBody = Pick<PushMessage, 'title' | 'body' | 'url'>;
type Store = {
  read(owner: string): Promise<Stored | null>;
  write(owner: string, original: Stored | null, settings: Record<string, unknown>): Promise<Stored | null>;
};

type LineState = { state: State; revision: string };
const stateOf = (value: unknown): LineState => {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const { state, revision } = value as Record<string, unknown>;
    if (STATES.includes(state as State) && typeof revision === 'string' && UUID.test(revision))
      return { state: state as State, revision };
  }
  return { state: 'off', revision: '' };
};
interface PreferenceQuery {
  select(columns: string): PreferenceQuery;
  eq(column: string, value: string): PreferenceQuery;
  update(value: Record<string, unknown>): PreferenceQuery;
  insert(value: Record<string, unknown>): PreferenceQuery;
  maybeSingle(): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
}
const table = (db: PolicyDatabase) => db.from(TABLE) as PreferenceQuery;

const unavailable = () => new WebPushError(503, 'LINE 突破提醒設定暫時無法使用。', 'breakout_line');
const conflict = () => new WebPushError(409, '通知設定已有更新，請重新載入後再試。', 'breakout_line_conflict');

export function breakoutLineStore(db: PolicyDatabase): Store {
  return {
    async read(owner) {
      const { data, error } = await table(db).select('settings,updated_at').eq('line_user_id', owner).maybeSingle();
      if (error) throw unavailable();
      return data as Stored | null;
    },
    async write(owner, original, settings) {
      // Compare-and-set prevents a delayed transport failure or another device
      // from overwriting a newer preference or unrelated per-list choices.
      const request = original ? table(db).update({ settings }).eq('line_user_id', owner).eq('updated_at', original.updated_at)
        : table(db).insert({ line_user_id: owner, settings });
      const { data, error } = await request.select('settings,updated_at').maybeSingle();
      if (error?.code === '23505') return null;
      if (error) throw unavailable();
      return data as Stored | null;
    },
  };
}

export async function writeListAlertSettings(store: Store, owner: string, value: AlertSettings) {
  const row = await store.read(owner);
  const existingLineState = stateOf(row?.settings[COLUMN]);
  // Keep the server-controlled field even for older clients that send V1 only.
  const saved = await store.write(owner, row, existingLineState.revision ? { ...value, [COLUMN]: existingLineState } : value);
  if (!saved) throw conflict();
  return { settings: value, updated_at: saved.updated_at };
}

export async function breakoutLinePreference(
  store: Store, owner: string, canDeliver: () => Promise<boolean>, enabled?: unknown,
): Promise<Preference> {
  if (enabled !== undefined && typeof enabled !== 'boolean')
    throw new WebPushError(400, '無效的 LINE 提醒設定。', 'breakout_line_preference');
  const available = await canDeliver();
  const row = await store.read(owner);
  let state = stateOf(row?.settings[COLUMN]);
  if (typeof enabled === 'boolean') {
    if (enabled && !available) throw new WebPushError(409, '請先確認此帳號已連結 LINE。', 'breakout_line_link');
    state = { state: enabled ? 'on' : 'off', revision: crypto.randomUUID() };
    const saved = await store.write(owner, row, { ...(row?.settings ?? ALERT_SETTINGS_DEFAULT), [COLUMN]: state });
    if (!saved) throw conflict();
  }
  return { available, enabled: state.state === 'on', suspended: state.state === 'suspended' };
}

export async function sendBreakoutLineBatch(
  store: Store, owner: string, knownRecipient: () => Promise<string | null>, token: string,
  fetcher: typeof fetch, eventId: string | undefined, messages: readonly LineBody[],
): Promise<BreakoutLineOutcome> {
  if (!eventId || !UUID.test(eventId) || !messages.length || messages.length > 5) return 'invalid';
  try {
    const row = await store.read(owner);
    const preference = stateOf(row?.settings[COLUMN]);
    if (!row || preference.state !== 'on') return 'disabled';
    const recipient = await knownRecipient();
    if (!recipient || !LINE_USER_ID_PATTERN.test(recipient)) return 'unlinked';
    const response = await fetcher('https://api.line.me/v2/bot/message/push', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(4000),
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', 'X-Line-Retry-Key': eventId },
      body: JSON.stringify({
        to: recipient,
        messages: messages.map(message => ({
          type: 'text',
          text: [message.title, message.body, message.url].filter(Boolean).join('\n'),
        })),
      }),
    });
    const accepted = response.ok || (response.status === 409 && !!response.headers.get('x-line-accepted-request-id')?.trim());
    await response.body?.cancel().catch(() => undefined);
    console.info('Atlas LINE breakout HTTP status', response.status);
    if (accepted) return 'accepted';
    if (response.status === 403) {
      // Suspend the exact opt-in, not newer explicit consent. Retry a tiny
      // compare-and-set only if a concurrent list edit kept the same opt-in ID.
      let prior: Stored | null = row;
      for (let i = 0; i < 3 && prior; i++) {
        const current = stateOf(prior.settings[COLUMN]);
        if (current.state !== 'on' || current.revision !== preference.revision) break;
        if (await store.write(owner, prior, { ...prior.settings, [COLUMN]: { ...current, state: 'suspended' } })) break;
        prior = await store.read(owner);
      }
      return 'forbidden';
    }
    if (response.status === 429) return 'rate-limited';
    return response.status >= 500 ? 'unavailable' : 'failed';
  } catch {
    console.warn('Atlas LINE breakout temporarily unavailable');
    return 'unavailable';
  }
}

export function notifyBreakoutLine(db: PolicyDatabase, owner: string, message: PushMessage, token: string, fetcher: typeof fetch) {
  return sendBreakoutLineBatch(breakoutLineStore(db), owner, () => resolveLineRecipient(db, owner), token, fetcher,
    message.eventId, [message]);
}
