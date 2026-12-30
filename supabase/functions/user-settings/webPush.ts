/**
 * Atlas phone notifications through standard Web Push (no Firebase project or third-party account).
 *
 * Browser actions (verified account identity + cloud grant, checked by index.ts):
 *   push.subscribe   { subscription: { endpoint, keys: { p256dh, auth } }, label }
 *   push.unsubscribe { id } | { endpoint }
 *   push.status      { endpoint? }      this account's devices, never endpoints or keys
 *   push.test        send a test notification to the caller's own devices
 * Server action (breakout_alert on Cloud Run, Authorization: Bearer <service-role key>):
 *   push.notify       { line_user_id, title, body, url, tag }
 *   push.notifyStable { line_user_id, title, body, url, tag, eventId, sessionStartAt, volume? }
 *     volume: { symbol, text } marks the volume part of a Taiwan alert's body, which may be replaced for the owner
 *     (see ownerVolume.ts) in web push and the inbox only.
 *
 * Subscriptions live in atlas_private.web_push_subscriptions behind public.atlas_web_push
 * (service_role only). The VAPID private key exists only as a Supabase secret.
 */
import { ACCOUNT_KEY_PATTERN } from '../_shared/accountKeys.ts';
import { encryptPushPayload, base64UrlDecode, base64UrlEncode, importP256Public, loadVapidKeys, vapidAuthorization, vapidJwt, type VapidKeys } from './webPushCrypto.ts';

export const MAX_SUBSCRIPTIONS_PER_USER = 10;
/** Push services accept 4 KB records; stay well below after encryption overhead. */
export const MAX_PAYLOAD_BYTES = 3072;
export const ATLAS_ORIGIN = 'https://wudn9922.github.io';
export const ATLAS_PATH = '/my-stock-screener/atlas/';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const TAG = /^[A-Za-z0-9._:^=-]{1,64}$/;
const SEND_TIMEOUT_MS = 8000;
const BAD_TOPIC_REASON = 'BadWebPushTopic';
const encoder = new TextEncoder();
const VAPID_REFRESH_SECONDS = 11 * 3600; // The signed token expires after 12 hours.
const vapidTokens = new Map<string, { refreshAt: number; jwt: Promise<string> }>();
const APPLE_FAILURE_REASONS = new Set([
  'BadTtl', 'BadUrgency', 'BadWebPushRequest', BAD_TOPIC_REASON, 'VapidPkHashMismatch',
  'IdleTimeout', 'BadAuthorizationHeader', 'BadJwtToken', 'BadVapidPublicKey', 'BadPath',
  'MethodNotAllowed', 'PayloadTooLarge', 'TooManyRequests',
]);

/** Browser push services only: no other host ever receives a server-side request (SSRF guard). */
const PUSH_HOSTS = new Set(['fcm.googleapis.com', 'updates.push.services.mozilla.com', 'web.push.apple.com']);
const PUSH_HOST_SUFFIXES = ['.push.apple.com', '.notify.windows.com', '.push.services.mozilla.com'];
const SERVICE_NAMES: [RegExp, string][] = [
  [/\.apple\.com$/, 'Apple'],
  [/^fcm\.googleapis\.com$/, 'Google'],
  [/\.mozilla\.com$/, 'Mozilla'],
  [/\.windows\.com$/, 'Microsoft'],
];

export class WebPushError extends Error {
  constructor(readonly status: number, message: string, readonly code = 'push') {
    super(message);
  }
}

export interface PushRpc {
  rpc(name: string, parameters: Record<string, unknown>): PromiseLike<{ data: unknown; error: { code?: string } | null }>;
}
export interface PushDeps {
  db: PushRpc;
  env: (name: string) => string | undefined;
  fetch: typeof fetch;
  now?: () => number;
}
export interface PushMessage { eventId?: string; title: string; body: string; url: string; tag: string }
interface Target { id: string; endpoint: string; p256dh: string; auth: string }
interface DeviceRow { id: string; label: string | null; host: string; created_at: string; last_success_at: string | null; failure_count: number; current: boolean }

export function validateEndpoint(value: unknown): string {
  if (typeof value !== 'string' || value.length > 1024) throw new WebPushError(400, '通知訂閱格式不正確。');
  let url: URL;
  try { url = new URL(value); } catch { throw new WebPushError(400, '通知訂閱格式不正確。'); }
  const host = url.hostname.toLowerCase();
  if (url.protocol !== 'https:' || url.username || url.password || (url.port && url.port !== '443')
    || !(PUSH_HOSTS.has(host) || PUSH_HOST_SUFFIXES.some((suffix) => host.endsWith(suffix) && host.length > suffix.length)))
    throw new WebPushError(400, '不支援這個瀏覽器的推播服務。', 'unsupported_service');
  return url.href;
}

function key(value: unknown, length: number) {
  try {
    const bytes = base64UrlDecode(String(value ?? ''));
    if (bytes.length === length) return bytes;
  } catch { /* reported below */ }
  throw new WebPushError(400, '通知訂閱金鑰不正確。');
}

export async function validateSubscription(value: unknown) {
  const raw = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  const keys = raw.keys && typeof raw.keys === 'object' ? raw.keys as Record<string, unknown> : {};
  const endpoint = validateEndpoint(raw.endpoint);
  const p256dh = key(keys.p256dh, 65);
  const auth = key(keys.auth, 16);
  // A point that is not on the curve can never be encrypted to; refuse it up front.
  try { await importP256Public(p256dh); } catch { throw new WebPushError(400, '通知訂閱金鑰不正確。'); }
  return { endpoint, p256dh: base64UrlEncode(p256dh), auth: base64UrlEncode(auth) };
}

export function deviceLabel(value: unknown) {
  const label = typeof value === 'string' ? value.replace(/[\u0000-\u001f\u007f]/g, '').trim().slice(0, 60) : '';
  return label || '未命名裝置';
}

/** Notifications open Atlas only: never another site, even if the alert payload says so. */
export function validateAtlasUrl(value: unknown): string {
  if (typeof value !== 'string' || value.length > 512) throw new WebPushError(400, '通知連結必須是 Atlas 網址。');
  let url: URL;
  try { url = new URL(value); } catch { throw new WebPushError(400, '通知連結必須是 Atlas 網址。'); }
  if (url.origin !== ATLAS_ORIGIN || !url.pathname.startsWith(ATLAS_PATH) || url.username || url.password)
    throw new WebPushError(400, '通知連結必須是 Atlas 網址。');
  return url.href;
}

const clip = (value: unknown, max: number) => String(value ?? '').replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, '').trim().slice(0, max);

export function buildPayload(message: Partial<PushMessage>, nowMs: number, routingScope?: string) {
  const title = clip(message.title, 100);
  const body = clip(message.body, 400);
  if (!title) throw new WebPushError(400, '通知標題不可空白。');
  const url = validateAtlasUrl(message.url);
  const tag = String(message.tag ?? '');
  // Reject missing/empty tags before generating or sending a Topic.
  if (!TAG.test(tag)) throw new WebPushError(400, '通知分類格式不正確。');
  const inboxMessage = { title, body, url, tag, ts: nowMs };
  const payload = encoder.encode(JSON.stringify({ ...inboxMessage, routingScope }));
  if (payload.length > MAX_PAYLOAD_BYTES) throw new WebPushError(413, '通知內容過長。');
  return { payload, tag, inboxMessage };
}

/** RFC 8030 §5.4: 24 hash bytes give exactly 32 unpadded base64url characters. */
export async function topicFor(tag: string) {
  // Hash the whole tag rather than coalescing different tags with the same sanitized prefix.
  return base64UrlEncode((await digest(tag)).subarray(0, 24));
}

async function digest(text: string) {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(text)));
}

/** The server keys Supabase gives every Edge Function; no extra shared secret is needed. */
export function serverKeys(env: (name: string) => string | undefined) {
  const keys = [env('SUPABASE_SERVICE_ROLE_KEY') ?? ''];
  try {
    const parsed = JSON.parse(env('SUPABASE_SECRET_KEYS') ?? '{}');
    if (parsed && typeof parsed === 'object') for (const value of Object.values(parsed)) if (typeof value === 'string') keys.push(value);
  } catch { /* absent or not JSON: the legacy service-role key still works */ }
  return keys.filter((value) => value.length >= 20);
}

/** Constant-time comparison of SHA-256 digests, so timing reveals nothing about the key. */
export async function bearerMatches(header: string | null, secrets: string[]) {
  const match = /^Bearer\s+(\S+)$/i.exec((header ?? '').trim());
  if (!match || !secrets.length) return false;
  const given = await digest(match[1]);
  let matched = 0;
  for (const secret of secrets) {
    const expected = await digest(secret);
    let difference = 0;
    for (let index = 0; index < expected.length; index += 1) difference |= expected[index] ^ given[index];
    matched |= Number(difference === 0);
  }
  return matched === 1;
}

async function rpc(db: PushRpc, operation: string, lineUserId: string, payload: Record<string, unknown> = {}) {
  const { data, error } = await db.rpc('atlas_web_push', { operation, account: lineUserId, payload });
  if (error) {
    if (error.code === '42883' || error.code === 'PGRST202' || error.code === '42P01')
      throw new WebPushError(503, '手機通知資料表尚未部署，請先套用 web_push_subscriptions.sql。', 'schema_required');
    console.error('Web push RPC failed', error.code);
    throw new WebPushError(503, '手機通知服務暫時無法使用，請稍後再試。');
  }
  return data;
}

async function vapid(env: PushDeps['env']): Promise<VapidKeys> {
  try {
    return await loadVapidKeys(env('WEB_PUSH_VAPID_PUBLIC_KEY'), env('WEB_PUSH_VAPID_PRIVATE_KEY'), env('WEB_PUSH_SUBJECT'));
  } catch {
    throw new WebPushError(503, '手機通知尚未設定伺服器金鑰。', 'not_configured');
  }
}

/** Apple requires JWT reuse for at least an hour. Share the in-flight signature across sends. */
async function pushAuthorization(keys: VapidKeys, endpoint: URL, nowSeconds: number) {
  const cacheKey = JSON.stringify([endpoint.origin, keys.publicKeyText, keys.subject]);
  let entry = vapidTokens.get(cacheKey);
  if (!entry || entry.refreshAt <= nowSeconds) {
    for (const [key, token] of vapidTokens) {
      if (token.refreshAt <= nowSeconds) vapidTokens.delete(key);
    }
    const jwt = vapidJwt(keys, endpoint.href, nowSeconds).catch((error: unknown) => {
      if (vapidTokens.get(cacheKey)?.jwt === jwt) vapidTokens.delete(cacheKey);
      throw error;
    });
    entry = { refreshAt: nowSeconds + VAPID_REFRESH_SECONDS, jwt };
    vapidTokens.set(cacheKey, entry);
  }
  return vapidAuthorization(await entry.jwt, keys);
}

type Outcome = 'ok' | 'gone' | 'failed' | 'uncertain';
export type LineOutcome = 'accepted' | 'no-target' | 'retryable' | 'ambiguous' | 'failed';

function pushHostForLog(host: string) {
  // Never log arbitrary subdomains, which may include an opaque identifier.
  if (PUSH_HOSTS.has(host) || host === 'api.push.apple.com') return host;
  return PUSH_HOST_SUFFIXES.find((suffix) => host.endsWith(suffix))?.slice(1) ?? 'unknown';
}

function tagForLog(tag: string) {
  // A tag is supplied by the sender and may contain account or alert content.
  if (tag === 'atlas-test') return 'test';
  if (/^[^:]+:(?:ma[0-9]+|breakout_(?:up|down):[0-9]+)$/.test(tag)) return 'ma';
  if (/^[^:]+:line$/.test(tag)) return 'drawing';
  return 'other';
}

async function readDelivery(response: Response, host: string) {
  const { status } = response;
  const failure = status >= 500 || status === 408 ? 'uncertain' as const : 'failed' as const;
  if (response.ok || status === 404 || status === 410) {
    await response.body?.cancel().catch(() => {});
    return { status, outcome: response.ok ? 'ok' as const : 'gone' as const };
  }
  if (status === 400 || host.endsWith('.push.apple.com')) {
    const error = await response.json().catch(() => null) as { reason?: unknown } | null;
    if (typeof error?.reason === 'string' && (error.reason === BAD_TOPIC_REASON
      || (host.endsWith('.push.apple.com') && APPLE_FAILURE_REASONS.has(error.reason))))
      return { status, outcome: failure, reason: error.reason };
  } else {
    await response.body?.cancel().catch(() => {});
  }
  return { status, outcome: failure };
}

async function deliver(deps: PushDeps, keys: VapidKeys, target: Target, payload: Uint8Array, topic: string, tagClass: string): Promise<Outcome> {
  let endpoint: URL;
  try { endpoint = new URL(validateEndpoint(target.endpoint)); } catch { return 'gone'; }
  const controller = new AbortController();
  // Both attempts share the existing per-device deadline.
  const timer = setTimeout(() => controller.abort(), SEND_TIMEOUT_MS);
  let attempted = false;
  try {
    const body = await encryptPushPayload(payload, base64UrlDecode(target.p256dh), base64UrlDecode(target.auth));
    const headers = {
      Authorization: await pushAuthorization(keys, endpoint, Math.floor((deps.now?.() ?? Date.now()) / 1000)),
      'Content-Encoding': 'aes128gcm',
      'Content-Type': 'application/octet-stream',
      TTL: '3600',
      Urgency: 'high',
    };
    const post = async (topic?: string) => readDelivery(await deps.fetch(endpoint, {
      method: 'POST',
      redirect: 'manual',
      signal: controller.signal,
      headers: topic ? { ...headers, Topic: topic } : headers,
      body: body.slice().buffer as ArrayBuffer,
    }), endpoint.hostname);

    attempted = true;
    let result = await post(topic);
    if (result.status === 400 && result.reason === BAD_TOPIC_REASON && !controller.signal.aborted) {
      const host = pushHostForLog(endpoint.hostname);
      console.info('Web push retry without Topic', host, tagClass, result.status, BAD_TOPIC_REASON);
      // The service explicitly rejected the first request; retry only once without the optional header.
      result = await post();
      console.info('Web push retry result', host, tagClass, result.status);
    }
    if (result.outcome === 'failed' || result.outcome === 'uncertain') {
      if (result.reason) console.error('Web push delivery failed', result.status, result.reason);
      else console.error('Web push delivery failed', result.status);
    }
    return result.outcome;
  } catch (error) {
    // Never log endpoints (they are bearer capabilities) or payloads.
    console.error('Web push delivery error', error instanceof Error ? error.name : 'unknown');
    return attempted ? 'uncertain' : 'failed';
  } finally {
    clearTimeout(timer);
  }
}

async function inbox(deps: PushDeps, account: string, operation: string, payload: Record<string, unknown>, timeout = 10000) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const unavailable = () => new WebPushError(503, '站內通知暫時無法使用。');
  try {
    const result = await Promise.race([
      deps.db.rpc('atlas_notification_inbox', { account, operation, payload }),
      new Promise<never>((_, reject) => { timer = setTimeout(() => reject(unavailable()), timeout); }),
    ]);
    if (result.error) throw unavailable();
    return result.data;
  } finally { clearTimeout(timer); }
}

/** Send one message to every device of one account and record the outcome per device. */
export async function sendToUser(deps: PushDeps, lineUserId: string, message: Partial<PushMessage>, stable = false) {
  const sentAt = deps.now?.() ?? Date.now();
  // Check the actual encrypted-input bytes before sending or creating any inbox/reservation side effects.
  // The proof stays out of the inbox and is derived from the authorized recipient, not the caller's body.
  const routingScope = base64UrlEncode(await digest(`atlas-push-route-v1:${lineUserId}`));
  const { payload, tag, inboxMessage } = buildPayload(message, sentAt, routingScope);
  const eventId = message.eventId;
  let offered = false;
  if (eventId && UUID.test(eventId)) {
    try {
      offered = await inbox(deps, lineUserId, 'offer', { eventId, message: inboxMessage }, 750) === true;
    } catch (error) {
      if (stable) throw error; // Unknown inbox status must not start unreserved delivery.
    }
  }
  // Preserve legacy preflight, including its not-configured result.
  const inboxOnly = { devices: 0, sent: 0, removed: 0, failed: 0, inboxStored: true, deliveryUnknown: true };
  const legacyKeys = !stable && !offered ? await vapid(deps.env) : null;
  if (offered) await new Promise(resolve => setTimeout(resolve, 3000));
  // Resolve subscriptions after the offer window so a removed subscription cannot receive a fallback.
  const targets = await rpc(deps.db, 'targets', lineUserId).catch(error => {
    if (stable && offered) return undefined; // Preserve the successful inbox offer independently of push.
    throw error;
  }) as Target[] | null | undefined;
  if (targets === undefined && stable && offered) return inboxOnly;
  const devices = Array.isArray(targets) ? targets.slice(0, MAX_SUBSCRIPTIONS_PER_USER) : [];
  const attempt = crypto.randomUUID();
  let handled: unknown, busy: unknown;
  if (offered && devices.length) {
    try {
      const reservation = await inbox(deps, lineUserId, 'reservePush', { eventId, attempt, ids: devices.map(d => d.id) }, 750) as { handled: string[]; busy: string[] } | null;
      handled = reservation?.handled;
      busy = reservation?.busy;
      if (stable && (!Array.isArray(handled) || !Array.isArray(busy)))
        throw new WebPushError(503, '站內通知暫時無法確認。');
    }
    catch { if (stable) return { ...inboxOnly, devices: devices.length }; }
  }
  const pending = devices.filter(device => !(Array.isArray(handled) && handled.includes(device.id)));
  const list = pending.filter(device => !(Array.isArray(busy) && busy.includes(device.id)));
  const displayed = devices.length - pending.length;
  const inFlight = pending.length - list.length;
  if (!list.length) return { devices: devices.length, sent: displayed, removed: 0, failed: inFlight,
    ...(offered ? { inboxStored: true } : {}), ...(stable ? { deliveryUnknown: inFlight > 0 } : {}) };
  const keys = legacyKeys ?? await vapid(deps.env).catch(error => {
    if (stable) return null; // No provider POST can have happened at this point.
    throw error;
  });
  if (!keys) {
    if (offered) {
      try { await inbox(deps, lineUserId, 'release', { eventId, attempt }); } catch { /* no provider POST */ }
    }
    return { devices: devices.length, sent: displayed, removed: 0, failed: list.length + inFlight,
      deliveryUnknown: inFlight > 0, ...(offered ? { inboxStored: true } : {}) };
  }
  const topic = await topicFor(tag);
  const tagClass = tagForLog(tag);
  const outcomes = await Promise.all(list.map((target) => deliver(deps, keys, target, payload, topic, tagClass)));
  const ids = (kind: Outcome) => list.filter((_, index) => outcomes[index] === kind).map((target) => target.id);
  const uncertain = ids('uncertain');
  const report = { ok: ids('ok'), gone: ids('gone'), failed: [...ids('failed'), ...uncertain] };
  if (offered && report.ok.length) {
    try { await inbox(deps, lineUserId, 'pushed', { eventId, ids: report.ok }); }
    catch { /* A missing receipt must not suppress a later retry. */ }
  }
  if (offered && report.failed.length && !(stable && uncertain.length)) {
    try { await inbox(deps, lineUserId, 'release', { eventId, attempt }); } catch { /* lease expires */ }
  }
  try { await rpc(deps.db, 'report', lineUserId, report); } catch { /* delivery already happened; bookkeeping retries next time */ }
  return { devices: devices.length, sent: displayed + report.ok.length, removed: report.gone.length,
    failed: inFlight + report.failed.length, ...(stable ? {
      deliveryUnknown: inFlight > 0 || uncertain.length > 0, ...(offered ? { inboxStored: true } : {}),
    } : {}) };
}

const serviceName = (host: string) => SERVICE_NAMES.find(([pattern]) => pattern.test(host))?.[1] ?? '瀏覽器';

export const TEST_MESSAGE: PushMessage = {
  title: 'Atlas 測試通知',
  body: '點一下這則通知，會開啟 2330.TW 台積電的日線圖。',
  url: `${ATLAS_ORIGIN}${ATLAS_PATH}?page=chart&tf=1D&symbol=2330.TW`,
  tag: 'atlas-test',
};

/** Browser actions; the caller has verified the account identity and the cloud grant. */
export async function handlePushAction(action: string, lineUserId: string, body: Record<string, unknown>, deps: PushDeps) {
  if (!ACCOUNT_KEY_PATTERN.test(lineUserId)) throw new WebPushError(401, '帳號驗證失敗。');
  if (action.startsWith('push.inbox.')) {
    const operation = action.slice('push.inbox.'.length);
    if (!['save','status','unread','read','readAll','claim','shown'].includes(operation)
        || (operation === 'save' && typeof body.enabled !== 'boolean')
        || (['shown','read'].includes(operation) && !UUID.test(String(body.eventId)))
        || (operation === 'shown' && !UUID.test(String(body.ticket))))
      throw new WebPushError(400, '站內通知操作格式錯誤。');
    return inbox(deps, lineUserId, operation, { enabled: body.enabled, eventId: body.eventId,
      ticket: body.ticket, browserId: UUID.test(String(body.browserId)) ? body.browserId : null, endpoint: body.endpoint == null ? null : validateEndpoint(body.endpoint) });
  }
  if (action === 'push.subscribe') {
    const subscription = await validateSubscription(body.subscription);
    const result = await rpc(deps.db, 'subscribe', lineUserId, { ...subscription, label: deviceLabel(body.label), limit: MAX_SUBSCRIPTIONS_PER_USER }) as { id?: string; count?: number } | null;
    return { id: result?.id ?? null, devices: result?.count ?? null };
  }
  if (action === 'push.unsubscribe') {
    const payload = typeof body.id === 'string' && UUID.test(body.id) ? { id: body.id } : { endpoint: validateEndpoint(body.endpoint) };
    const result = await rpc(deps.db, 'unsubscribe', lineUserId, payload) as { removed?: number } | null;
    return { removed: result?.removed ?? 0 };
  }
  if (action === 'push.status') {
    let endpoint: string | null = null;
    try { endpoint = body.endpoint == null ? null : validateEndpoint(body.endpoint); } catch { endpoint = null; }
    const rows = await rpc(deps.db, 'list', lineUserId, { endpoint }) as DeviceRow[] | null;
    const devices = (Array.isArray(rows) ? rows : []).map((row) => ({
      id: row.id, label: row.label || '未命名裝置', service: serviceName(String(row.host ?? '')), createdAt: row.created_at,
      lastSuccessAt: row.last_success_at, failureCount: Number(row.failure_count) || 0, current: row.current === true,
    }));
    return { devices, limit: MAX_SUBSCRIPTIONS_PER_USER, configured: !!(deps.env('WEB_PUSH_VAPID_PUBLIC_KEY') && deps.env('WEB_PUSH_VAPID_PRIVATE_KEY') && deps.env('WEB_PUSH_SUBJECT')) };
  }
  if (action === 'push.test') return sendToUser(deps, lineUserId, TEST_MESSAGE);
  throw new WebPushError(400, '未知的通知操作。');
}

const acceptedServerKeys = new Map<string, number>();
const ACCEPTED_KEY_TTL_MS = 10 * 60_000;
const PROBE_ACCOUNT = 'U' + '0'.repeat(32);

/**
 * Fallback when the bearer is not byte-identical to this runtime's service-role key (e.g. Cloud Run holds the
 * other key format, legacy JWT vs sb_secret_): ask PostgREST itself whether the key may run the service_role-only
 * RPC. anon/authenticated keys are refused there, so only a real server key passes. Accepted keys are cached by
 * digest for 10 minutes; nothing about the key is logged.
 */
export async function serverKeyAccepted(header: string | null, deps: PushDeps) {
  const match = /^Bearer\s+(\S+)$/i.exec((header ?? '').trim());
  const base = deps.env('SUPABASE_URL');
  if (!match || match[1].length < 20 || !base) return false;
  const key = match[1];
  const id = Array.from(await digest(key), (byte) => byte.toString(16).padStart(2, '0')).join('');
  const now = (deps.now ?? Date.now)();
  if ((acceptedServerKeys.get(id) ?? 0) > now) return true;
  try {
    const headers: Record<string, string> = { apikey: key, 'Content-Type': 'application/json' };
    if (!key.startsWith('sb_secret_')) headers.Authorization = `Bearer ${key}`;
    const response = await deps.fetch(new URL('/rest/v1/rpc/atlas_web_push', base), {
      method: 'POST', headers, redirect: 'error', signal: AbortSignal.timeout(5000),
      body: JSON.stringify({ operation: 'list', account: PROBE_ACCOUNT, payload: {} }),
    });
    await response.body?.cancel();
    if (!response.ok) return false;
  } catch {
    return false;
  }
  acceptedServerKeys.set(id, now + ACCEPTED_KEY_TTL_MS);
  return true;
}

export async function requirePushServerKey(request: Request, deps: PushDeps) {
  const authorization = request.headers.get('authorization');
  if (!(await bearerMatches(authorization, serverKeys(deps.env))) && !(await serverKeyAccepted(authorization, deps)))
    throw new WebPushError(401, 'Unauthorized', 'unauthorized');
}

/** One slow answer must not lose an alert; breakout_alert/web_push.py waits long enough for four of these. */
const CLAIM_TIMEOUT_MS = 2000;
/** `unknown`: no answer. The database may or may not have recorded this attempt, and nothing was sent for it. */
type ClaimAnswer = 'yes' | 'no' | 'unknown' | 'not-installed';

async function stableClaim(deps: PushDeps, parameters: Record<string, unknown>, operation: 'claim' | 'release'): Promise<ClaimAnswer> {
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    const result = await Promise.race([
      deps.db.rpc('atlas_stable_alert_claim', { ...parameters, operation }),
      new Promise<null>(resolve => { timeout = setTimeout(() => resolve(null), CLAIM_TIMEOUT_MS); }),
    ]);
    if (result?.error?.code === 'PGRST202' || result?.error?.code === '42883') return 'not-installed';
    if (!result || result.error || typeof result.data !== 'boolean') return 'unknown';
    return result.data ? 'yes' : 'no';
  } catch {
    return 'unknown';
  } finally { clearTimeout(timeout); }
}

/** Ask once more with the same attempt when the answer was lost. */
async function holdStableClaim(deps: PushDeps, parameters: Record<string, unknown>): Promise<ClaimAnswer> {
  const first = await stableClaim(deps, parameters, 'claim');
  if (first !== 'unknown') return first;
  const second = await stableClaim(deps, parameters, 'claim');
  if (second === 'yes' || second === 'not-installed') return second;
  // Without the idempotent-claim migration the owner itself is refused. Only the attempt that owns the row can
  // release it, so a successful release proves it was ours; another sender's claim is never touched.
  const released = await stableClaim(deps, parameters, 'release');
  if (second === 'no' && released === 'yes') return stableClaim(deps, parameters, 'claim');
  // After two lost answers the release only clears a claim that nobody will use, so that a later run can send.
  return second === 'no' && released === 'no' ? 'no' : 'unknown';
}

async function releaseStableClaim(deps: PushDeps, parameters: Record<string, unknown>) {
  const first = await stableClaim(deps, parameters, 'release');
  if (first !== 'unknown') return first === 'yes';
  // The lost request may already have released it: then the owner is told "no" now.
  return ['yes', 'no'].includes(await stableClaim(deps, parameters, 'release'));
}

/**
 * The better volume text may only use time that a slow claim could have used anyway: at most 2.5 seconds, all within
 * the first five of the request. The longest total that breakout_alert/web_push.py allows for is therefore unchanged.
 */
const VOLUME_LIMIT_MS = 2500;
const VOLUME_WINDOW_MS = 5000;
export type OwnerVolume = (accountKey: string, symbol: string, limitMs: number) => Promise<string | null>;

async function withOwnerVolume(message: PushMessage, accountKey: string, volume: unknown, limitMs: number, read: OwnerVolume) {
  const { symbol, text } = (volume && typeof volume === 'object' ? volume : {}) as { symbol?: unknown; text?: unknown };
  if (typeof symbol !== 'string' || typeof text !== 'string' || !message.body.endsWith(text)) return message;
  const better = await read(accountKey, symbol, limitMs).catch(() => null);
  if (!better) return message;
  const rest = message.body.slice(0, message.body.length - text.length).replace(/｜$/, '');
  return { ...message, body: clip(rest ? `${rest}｜${better}` : better, 400) };
}

/** Cloud Run alert sender. Authorization is a Supabase server key: constant-time match, else verified by PostgREST. */
export async function handlePushNotify(
  request: Request, body: Record<string, unknown>, deps: PushDeps,
  requireCloud: (accountKey: string) => Promise<unknown>,
  sendLine?: (accountKey: string, message: PushMessage, stableEventId?: string, sessionStartAt?: string) => Promise<LineOutcome | void>,
  ownerVolume?: OwnerVolume,
) {
  const received = Date.now();
  await requirePushServerKey(request, deps);
  const lineUserId = String(body.line_user_id ?? '');
  if (!ACCOUNT_KEY_PATTERN.test(lineUserId)) throw new WebPushError(400, 'Invalid line_user_id');
  // Same rule as every private table: a revoked cloud grant also stops notifications.
  try { await requireCloud(lineUserId); }
  catch { return { devices: 0, sent: 0, removed: 0, failed: 0, skipped: 'storage' }; }
  const message = { ...(typeof body.eventId === 'string' && UUID.test(body.eventId) ? { eventId: body.eventId } : {}), title: clip(body.title, 100), body: clip(body.body, 400), url: validateAtlasUrl(body.url), tag: String(body.tag ?? '') };
  const stable = body.action === 'push.notifyStable';
  if (!stable && body.stableDelivery === true)
    throw new WebPushError(400, 'Stable notification requires push.notifyStable', 'stable_notify_action');
  if (stable && !message.eventId) throw new WebPushError(400, 'Stable eventId required');
  if (!stable && !sendLine) return sendToUser(deps, lineUserId, message);
  const now = deps.now?.() ?? Date.now();
  buildPayload(message, now);
  const stableEventId = stable ? message.eventId : undefined;
  const start = typeof body.sessionStartAt === 'string' ? body.sessionStartAt : '';
  const clock = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00\.000Z$/.test(start) ? Date.parse(start) : NaN;
  if (stable && (!Number.isFinite(clock) || new Date(clock).toISOString() !== start
      || clock > now || now - clock > 72 * 60 * 60_000))
    throw new WebPushError(400, 'Valid stable sessionStartAt required');
  const claim = stable ? { account: lineUserId, event: stableEventId, scope: 'edge', session_start: start, attempt: crypto.randomUUID() } : null;
  const held = claim ? await holdStableClaim(deps, claim) : 'yes';
  // This request certainly sent nothing, so the monitor may try again later: the ledger still admits only one sender.
  if (held === 'unknown') return { devices: 0, sent: 0, removed: 0, failed: 0, line: 'retryable', deliveryUnknown: false };
  // A concurrent attempt is not a proven provider delivery.
  if (held !== 'yes') return { devices: 0, sent: 0, removed: 0, failed: 0, line: 'ambiguous', deliveryUnknown: true };
  const limit = Math.min(VOLUME_LIMIT_MS, received + VOLUME_WINDOW_MS - Date.now());
  const [web, line] = await Promise.allSettled([
    // LINE below keeps the monitor's own text and does not wait.
    (stable && ownerVolume ? withOwnerVolume(message, lineUserId, body.volume, limit, ownerVolume) : Promise.resolve(message))
      .then(ready => sendToUser(deps, lineUserId, ready, stable)),
    sendLine ? sendLine(lineUserId, message, stableEventId, stable ? start : undefined) : Promise.resolve('not-configured' as const),
  ]);
  if (!stable) {
    if (web.status === 'rejected') throw web.reason;
    return web.value;
  }
  const outcome = line.status === 'fulfilled' && line.value ? line.value : 'ambiguous';
  const result = web.status === 'fulfilled' ? web.value : {
    devices: 0, sent: 0, removed: 0, failed: 0, deliveryUnknown: true, inboxStored: false,
  };
  let unknown = result.deliveryUnknown === true || outcome === 'ambiguous';
  if (claim && !unknown && !result.inboxStored && !result.sent && outcome !== 'accepted') {
    // Only the request that owns the claim can release it; no expiry-based resend of a possibly accepted event.
    unknown = !await releaseStableClaim(deps, claim);
  }
  return { ...result, line: outcome, deliveryUnknown: unknown };
}
