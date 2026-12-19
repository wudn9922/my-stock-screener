/** Service-only DB adapter; no user information or upstream response is returned by the scheduler. */
import type { SupabaseClient } from '@supabase/supabase-js';
import { resolveLineRecipient } from '../_shared/accountIdentity.ts';
import { requireCloudStorage, StorageAccessError } from '../_shared/storageAccess.ts';
import { sendLinePushResult } from './linePush.ts';
import { sendDigestWeb, fetchDigestReport, type Delivery, type DigestDeps } from './eventDigest.ts';
import { WebPushError, type PushDeps } from './webPush.ts';

const PREFS = 'atlas_event_digest_preferences';
const DELIVERIES = 'atlas_event_digest_deliveries';
const RECEIPTS = 'atlas_event_digest_seen';
const SCANS = 'atlas_event_digest_scans';
const missing = (code?: string) => code === '42P01' || code === 'PGRST205';
const fail = () => new WebPushError(503, '事件通知服務暫時無法使用。', 'event_state');
type DbResult<T> = { data: T; error: { code?: string } | null };
function requireData<T>(result: DbResult<T>): T {
  if (result.error) throw fail();
  return result.data;
}

export async function eventPreference(db: SupabaseClient, owner: string, enabled?: unknown) {
  if (enabled !== undefined) {
    if (typeof enabled !== 'boolean') throw new WebPushError(400, '無效的提醒設定。', 'event_preference');
    const result = await db.from(PREFS).upsert({ line_user_id: owner, enabled, updated_at: new Date().toISOString() },
      { onConflict: 'line_user_id' });
    if (result.error && missing(result.error.code)) return { available: false, enabled: false };
    requireData(result);
  }
  const result = await db.from(PREFS).select('enabled').eq('line_user_id', owner).maybeSingle();
  if (result.error && missing(result.error.code)) return { available: false, enabled: false };
  const row = requireData(result) as { enabled?: boolean } | null;
  return { available: true, enabled: row?.enabled === true };
}

export function eventDigestStore(db: SupabaseClient, push: PushDeps, adminId: string): DigestDeps {
  const lineToken = push.env('ATLAS_LINE_CHANNEL_ACCESS_TOKEN');
  return {
    now: push.now ?? Date.now,
    report: () => fetchDigestReport(push.fetch),
    async due(day) {
      const result = await db.rpc('atlas_due_event_digests', { local_day: day, batch_limit: 40 });
      // A pre-migration deployment is inert even if the schedule was registered early.
      if (result.error?.code === 'PGRST202' || result.error?.code === '42883') return [];
      return (requireData(result) as { line_user_id: string }[]).map(row => row.line_user_id);
    },
    async startScan(owner, day) {
      return requireData(await db.rpc('atlas_start_event_digest_scan', { owner_id: owner, local_day: day })) === true;
    },
    async expire() {
      const result = await db.rpc('atlas_expire_event_digests');
      if (result.error?.code !== 'PGRST202' && result.error?.code !== '42883') requireData(result);
    },
    async allowed(owner) {
      try {
        const access = await requireCloudStorage(db, owner, adminId);
        return access.policyAvailable && (await eventPreference(db, owner)).enabled;
      } catch (error) {
        if (error instanceof StorageAccessError && error.code === 'STORAGE_NOT_CLOUD') return false;
        throw error;
      }
    },
    async owned(owner) {
      const holdings: unknown[] = [];
      for (let offset = 0; offset <= 2000; offset += 500) {
        const rows = requireData(await db.from('atlas_holdings').select('line_user_id,symbol,market,quantity')
          .eq('line_user_id', owner).in('market', ['TW', 'US']).gt('quantity', 0)
          .order('account_id').order('id').range(offset, offset + 499));
        if (!Array.isArray(rows)) throw fail();
        holdings.push(...rows);
        if (rows.length < 500) break;
      }
      if (holdings.length > 2000) throw fail();
      const watchlists = requireData(await db.from('atlas_watchlists').select('line_user_id,definition')
        .eq('line_user_id', owner).limit(31));
      if (!Array.isArray(watchlists) || watchlists.length > 30) throw fail();
      return { holdings, watchlists };
    },
    async canSend(owner, channel) {
      if (channel === 'line') return !!lineToken && !!(await resolveLineRecipient(db, owner));
      const preference = await db.rpc('atlas_notification_inbox', { operation: 'status', account: owner, payload: {} });
      if (!preference.error && preference.data?.enabled === true) return true;
      if (!push.env('WEB_PUSH_VAPID_PUBLIC_KEY') || !push.env('WEB_PUSH_VAPID_PRIVATE_KEY') || !push.env('WEB_PUSH_SUBJECT')) return false;
      const result = await db.rpc('atlas_web_push', { operation: 'list', account: owner, payload: {} });
      const devices = requireData(result);
      return Array.isArray(devices) && devices.length > 0;
    },
    async receipts(owner, keys) {
      const result: Awaited<ReturnType<DigestDeps['receipts']>> = [];
      // Request stays bounded even when an account watches the whole universe.
      for (let offset = 0; offset < keys.length; offset += 30) {
        const data = requireData(await db.from(RECEIPTS).select('channel,event_key')
          .eq('line_user_id', owner).in('event_key', keys.slice(offset, offset + 30)));
        if (!Array.isArray(data)) throw fail();
        result.push(...data as typeof result);
      }
      return result;
    },
    async deliveries(owner, day) {
      const rows = requireData(await db.from(DELIVERIES).select('id,channel,body,status,attempts,started_at,retry_at')
        .eq('line_user_id', owner).eq('digest_date', day));
      if (!Array.isArray(rows) || rows.length > 2) throw fail();
      return rows as Delivery[];
    },
    async reserve(owner, day, channel, keys, body) {
      return requireData(await db.rpc('atlas_reserve_event_digest',
        { owner_id: owner, local_day: day, delivery_channel: channel, event_keys: keys, message_body: body })) as string | null;
    },
    async claim(owner, id) {
      return requireData(await db.rpc('atlas_claim_event_digest', { owner_id: owner, delivery_id: id })) as number | null;
    },
    async finish(owner, id, attempt, status, at, lineUncertain) {
      requireData(await db.from(DELIVERIES).update({
        status, ...(lineUncertain ? { line_uncertain: true } : {}), finished_at: new Date(at).toISOString(),
        retry_at: status === 'retryable' ? new Date((Math.floor(at / 60_000) + 1) * 60_000).toISOString() : null,
      }).eq('line_user_id', owner).eq('id', id).eq('status', 'sending').eq('attempts', attempt));
    },
    async markScanned(owner, day) {
      requireData(await db.from(SCANS).update({ completed: true }).eq('line_user_id', owner).eq('digest_date', day));
    },
    async send(owner, channel, id, message, attempt) {
      // Persist the handoff immediately before the first external POST, after all DB/key preparation.
      // A stale worker whose lease has been reclaimed cannot begin sending.
      let preparation: Promise<void> | undefined;
      const beforePost = () => preparation ??= (async () => {
        const marker = requireData(await db.from(DELIVERIES).update({ transport_started_at: new Date((push.now ?? Date.now)()).toISOString() })
          .eq('line_user_id', owner).eq('id', id).eq('attempts', attempt).eq('status','sending').select('id').maybeSingle());
        if (!marker) throw fail();
      })();
      if (channel === 'line') return lineToken ? sendLinePushResult(db, owner, message, lineToken, push.fetch, id, beforePost) : 'no-target';
      return sendDigestWeb(push, owner, { ...message, eventId: id }, beforePost);
    },
  };
}
