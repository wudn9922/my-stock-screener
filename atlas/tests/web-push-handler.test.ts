import { manageFugleSelfGrant } from '../../supabase/functions/_shared/fugleSelfGrant';
import * as accountIdentity from '../../supabase/functions/_shared/accountIdentity';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { transformSync } from 'esbuild';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as policy from '../../supabase/functions/_shared/storageAccess';
import * as deviceSession from '../../supabase/functions/_shared/deviceSession';
import * as lineIdToken from '../../supabase/functions/_shared/lineIdToken';
import * as lineHandoff from '../../supabase/functions/_shared/lineLoginHandoff';
import { sendDigestWeb } from '../../supabase/functions/user-settings/eventDigest';
import * as webPush from '../../supabase/functions/user-settings/webPush';
import { createOwnerVolume } from '../../supabase/functions/user-settings/ownerVolume';
import { sendLinePushResult } from '../../supabase/functions/user-settings/linePush';
import { handleTradeReview } from '../../supabase/functions/user-settings/tradeReview';
import * as breakoutLine from '../../supabase/functions/user-settings/breakoutLine';
import { base64UrlDecode, base64UrlEncode } from '../../supabase/functions/user-settings/webPushCrypto';
import * as pushCrypto from '../../supabase/functions/user-settings/webPushCrypto';
import { pushRoutingScope } from '../src/push/pushConfig';

const OWNER = policy.DEFAULT_ADMIN_LINE_ID;
const A = 'U11111111111111111111111111111111';
const SERVICE_KEY = 'eyJhbGciOiJIUzI1NiJ9.service-role-offline-test-key.signature';
// A server key in the other format, held by Cloud Run but not exposed to the Edge runtime env.
const CLOUD_RUN_KEY = 'sb_secret_cloud_run_offline_test_key';
// RFC 8291 Appendix A keys: valid P-256 subscription keys, public test data.
const VAPID = { pub: 'BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8', priv: 'yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw' };
const UA = { p256dh: 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4', auth: 'BTBZMqHH6r4Tts7J_aSIgg' };
const CHART = 'https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&tf=1D&symbol=2330.TW';
type Row = Record<string, unknown>;
const STABLE_EVENT = 'faa01234-ff00-5000-aaaa-bb1234567890';
const STABLE_START = '2026-12-16T16:00:00.000Z';
const STABLE_NOW = Date.parse('2026-12-18T00:00:00.000Z');
const FIRST_LINK = '11111111-1111-4111-8111-111111111111';
const NEXT_LINK = '22222222-2222-4222-8222-222222222222';
const ENV: Record<string, string> = {
  SUPABASE_URL: 'https://offline.invalid', SUPABASE_SERVICE_ROLE_KEY: SERVICE_KEY, ADMIN_LINE_USER_ID: OWNER, LINE_LOGIN_CHANNEL_ID: '2000000000',
  WEB_PUSH_VAPID_PUBLIC_KEY: VAPID.pub, WEB_PUSH_VAPID_PRIVATE_KEY: VAPID.priv, WEB_PUSH_SUBJECT: 'mailto:alerts@example.invalid',
};

/** An offline stand-in for public.atlas_web_push plus the storage-policy table and the push services. */
function fixture(options: { grants?: Row[]; links?: Row[]; status?: number | ((endpoint: string, headers: Record<string, string>) => number); reason?: (endpoint: string) => string; env?: Record<string, string>; lineResponse?: (key: string) => Response; lostReservation?: boolean; missingClaim?: boolean; beforePush?: () => Promise<void>;
  inboxEnabled?: boolean; clock?: () => number; failClaimRelease?: boolean; legacyNotifyRouter?: boolean;
  scopeGrantQuery?: boolean; beforeLineAdmission?: () => Promise<void>;
  missingLineAdmission?: boolean; ownerVolume?: typeof createOwnerVolume } = {}) {
  const env = { ...ENV, ...options.env };
  const devices: Row[] = [];
  const rpcCalls: { operation: string; account: string; payload: Row }[] = [];
  const sent: { url: string; headers: Record<string, string>; body: Uint8Array }[] = [];
  const logs: unknown[][] = [];
  const probes: string[] = [];
  const lineCalls: { key: string; to: string }[] = [];
  const linePreferences = new Map<string, Row>();
  const stableClaims = new Map<string, unknown>();
  const inboxEvents = new Map<string, boolean>();
  const linkedRows = (options.links ?? []).map(row =>
    Object.assign(row, { breakout_line_generation: row.breakout_line_generation ?? FIRST_LINK }));
  const db = {
    // A Cloud Run credential is not a browser account token when a legacy
    // router falls through to its ordinary authenticated browser actions.
    auth: { getUser: async () => ({ data: { user: null }, error: { status: 401 } }) },
    from: (table: string) => {
      let requestedAccount: string | undefined;
      let revision: string | undefined;
      let change: Row | undefined;
      const query = {
        select: () => query, eq: (key: string, value: string) => {
          if (key === 'line_user_id' || key === 'account_key') requestedAccount = value;
          if (key === 'updated_at') revision = value;
          return query;
        }, maybeSingle: () => query,
        insert: (value: Row) => { change = value; requestedAccount = String(value.line_user_id); return query; },
        update: (value: Row) => { change = value; return query; },
        then: async (resolve: (value: unknown) => unknown) => {
          if (table === 'atlas_alert_settings') {
            const before = linePreferences.get(requestedAccount!);
            if (!change) {
              await options.beforeLineAdmission?.();
              return resolve({ data: before ?? null, error: null });
            }
            if (before?.updated_at !== revision) return resolve({ data: null, error: null });
            const data = { ...change, updated_at: String(Number(before?.updated_at ?? 0) + 1) };
            linePreferences.set(requestedAccount!, data);
            return resolve({ data, error: null });
          }
          return resolve({
            data: (table === 'atlas_account_links' ? linkedRows.filter(link => link.account_key === requestedAccount)
              : options.scopeGrantQuery ? options.grants?.filter(row => row.line_user_id === requestedAccount) : options.grants)?.[0] ?? null,
            error: null,
          });
        },
      };
      return query;
    },
    rpc: async (name: string, parameters: Row) => {
      if (name === 'atlas_breakout_line_admit') {
        if (options.missingLineAdmission) return { data: null, error: { code: 'PGRST202' } };
        await options.beforeLineAdmission?.();
        const { owner_key: owner, line_recipient: recipient, link_generation: generation,
          event_session_start: sessionStart } = parameters;
        const link = linkedRows.find(row => row.account_key === owner);
        const settings = linePreferences.get(String(owner))?.settings as Row | undefined;
        const matchesLink = /^U[0-9a-f]{32}$/.test(String(owner))
          ? owner === recipient && generation === null
          : link?.line_user_id === recipient && link?.breakout_line_generation === generation
            && (!sessionStart || Date.parse(String(link?.updated_at)) < Date.parse(String(sessionStart)));
        const fingerprint = await crypto.subtle.digest('SHA-256',
          new TextEncoder().encode(JSON.stringify(['atlas-breakout-line-consent-v2', owner, recipient, generation])));
        const proof = `v2:${Array.from(new Uint8Array(fingerprint), byte => byte.toString(16).padStart(2, '0')).join('')}`;
        return { data: !!matchesLink && settings?.breakoutLine === proof, error: null };
      }
      if (name === 'atlas_stable_alert_claim') {
        if (options.missingClaim) return { data: null, error: { code: 'PGRST202' } };
        expect(parameters.scope).toBe('edge');
        expect(Date.parse(String(parameters.session_start))).toBeLessThanOrEqual(options.clock?.() ?? STABLE_NOW);
        const key = JSON.stringify([parameters.account, parameters.event, parameters.scope]);
        if (parameters.operation === 'claim') {
          if (stableClaims.has(key)) return { data: false, error: null };
          stableClaims.set(key, parameters.attempt);
          return { data: true, error: null };
        }
        expect(parameters.operation).toBe('release');
        if (options.failClaimRelease) return { data: null, error: { code: 'offline' } };
        const owned = stableClaims.get(key) === parameters.attempt;
        if (owned) stableClaims.delete(key);
        return { data: owned, error: null };
      }
      if (name === 'atlas_notification_inbox') {
        if (options.inboxEnabled) {
          const payload = parameters.payload as Row;
          const key = String(payload.eventId);
          if (parameters.operation === 'offer') {
            if (!inboxEvents.has(key)) inboxEvents.set(key, false);
            return { data: true, error: null };
          }
          if (parameters.operation === 'readAll') {
            for (const event of inboxEvents.keys()) inboxEvents.set(event, true);
            return { data: true, error: null };
          }
          if (parameters.operation === 'reservePush') return { data: { handled: [], busy: [] }, error: null };
          return { data: true, error: null };
        }
        if (options.lostReservation) {
          if (parameters.operation === 'offer') return { data: true, error: null };
          expect(parameters.operation).toBe('reservePush');
          return { data: null, error: { code: '40001' } }; // A PostgREST RPC failure, not a missing inbox preference.
        }
        expect(parameters.operation).toBe('offer');
        return { data: null, error: null }; // Explicitly disabled, not an unavailable reservation.
      }
      expect(name).toBe('atlas_web_push');
      const { operation, account, payload } = parameters as { operation: string; account: string; payload: Row };
      rpcCalls.push({ operation, account, payload });
      if (operation === 'subscribe') {
        devices.push({ id: `00000000-0000-4000-8000-00000000000${devices.length}`, account, ...payload });
        return { data: { id: devices.at(-1)!.id, count: devices.length }, error: null };
      }
      if (operation === 'targets') return { data: devices.filter(d => d.account === account), error: null };
      if (operation === 'list') return { data: devices.map(d => ({ id: d.id, label: d.label, host: new URL(String(d.endpoint)).host, created_at: 'x', last_success_at: null, failure_count: 0, current: d.endpoint === payload.endpoint })), error: null };
      return { data: {}, error: null };
    },
  };
  const pushFetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    // Offline PostgREST: only the Cloud Run secret key may run the service_role-only RPC.
    if (url.endsWith('/rest/v1/rpc/atlas_web_push')) {
      probes.push((init!.headers as Record<string, string>).apikey);
      return new Response('[]', { status: (init!.headers as Record<string, string>).apikey === CLOUD_RUN_KEY ? 200 : 401 });
    }
    const headers = init!.headers as Record<string, string>;
    sent.push({ url, headers, body: new Uint8Array(init!.body as ArrayBuffer) });
    await options.beforePush?.();
    const status = typeof options.status === 'function' ? options.status(url, headers) : options.status ?? 201;
    return new Response(status >= 400 && options.reason ? JSON.stringify({ reason: options.reason(url) }) : null, { status });
  };
  const deps: webPush.PushDeps = { db, env: (name) => env[name], fetch: pushFetch, now: options.clock ?? (() => 1_800_000_000_000) };
  let serve!: (request: Request) => Promise<Response>;
  let source = readFileSync(new URL('../../supabase/functions/user-settings/index.ts', import.meta.url), 'utf8');
  if (options.legacyNotifyRouter) {
    const newRoute = 'if (action === "push.notify" || action === "push.notifyStable" || action === "push.lineRecipient")';
    const oldRoute = 'if (action === "push.notify" || action === "push.lineRecipient")';
    const legacySource = process.env.ATLAS_OFFLINE_PRE_STABLE_EDGE_SOURCE;
    if (legacySource) {
      // A local historical replay can supply the exact checked-out, pre-change Edge source.
      // CI needs no history/network download to exercise the old routing boundary.
      source = readFileSync(legacySource, 'utf8');
      expect(source).toContain(oldRoute);
      expect(source).not.toContain('push.notifyStable');
    } else {
      expect(source).toContain(newRoute);
      source = source.replace(newRoute, oldRoute);
    }
  }
  source = source.replace(/^import .*;\r?\n/gm, '');
  runInNewContext(transformSync(source, { loader: 'ts', target: 'es2022', format: 'cjs' }).code, {
      manageFugleSelfGrant, handleTradeReview,
    ...policy, ...accountIdentity, ...deviceSession, ...lineIdToken, ...lineHandoff, ...webPush,
    sendLinePushResult, ...breakoutLine, createOwnerVolume: options.ownerVolume ?? createOwnerVolume,
    handlePushNotify: (req: Request, body: Row, runtime: webPush.PushDeps,
      requireCloud: Parameters<typeof webPush.handlePushNotify>[3], line: Parameters<typeof webPush.handlePushNotify>[4],
      volume: Parameters<typeof webPush.handlePushNotify>[5]) =>
      webPush.handlePushNotify(req, body, { ...runtime, now: options.clock ?? (() => STABLE_NOW) }, requireCloud, line, volume),
    Deno: { env: { get: (name: string) => env[name] }, serve: (callback: typeof serve) => { serve = callback; } },
    createClient: () => db,
    // LINE verification for browser actions; every other fetch is a push service.

    fetch: async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === 'https://api.line.me/v2/bot/message/push') {
        const key = new Headers(init?.headers).get('X-Line-Retry-Key') ?? '';
        lineCalls.push({ key, to: JSON.parse(String(init?.body)).to });
        if (!options.lineResponse) throw new Error('Unexpected LINE call');
        return options.lineResponse(key);
      }
      return String(input).startsWith('https://api.line.me/')
        ? new Response(JSON.stringify({ sub: A }), { status: 200 }) : pushFetch(input, init);
    },
    Request, Response, URLSearchParams, TextEncoder, crypto, btoa, atob, setTimeout, clearTimeout, AbortController,
    console: { error: (...args: unknown[]) => { logs.push(args); } },
  });
  const request = async (body: Row, headers: Record<string, string> = {}) => {
    const response = await serve(new Request('https://offline.invalid/', { method: 'POST', headers, body: JSON.stringify(body) }));
    return { status: response.status, body: await response.json() };
  };
  const consent = (owner: string, enabled = true) =>
    breakoutLine.breakoutLinePreference(db, owner, true, true, { enabled });
  return { devices, rpcCalls, sent, logs, probes, deps, db, request, lineCalls, stableClaims, inboxEvents, consent, linePreferences };
}

const subscription = (endpoint = 'https://fcm.googleapis.com/fcm/send/abc') => ({ endpoint, keys: UA });
const notify = (overrides: Row = {}) => ({
  action: overrides.stableDelivery === true ? 'push.notifyStable' : 'push.notify',
  line_user_id: A, title: '🚨 2330.TW 台積電 向上突破 MA20', body: '現價 1,050.00｜量比 1.35', url: CHART, tag: '2330.TW:breakout_up:20', ...overrides,
});
const bearer = (key = SERVICE_KEY) => ({ authorization: `Bearer ${key}` });

it('only classifies a Web Push failure as unknown after actually issuing a device POST', async () => {
  const send = (offline: ReturnType<typeof fixture>) => sendDigestWeb(offline.deps, A, webPush.TEST_MESSAGE);
  const early = fixture({ env: { WEB_PUSH_VAPID_PUBLIC_KEY: '' } });
  expect(await send(early)).toBe('retryable');
  expect(early.sent).toHaveLength(0);
  const staleLease = fixture();
  staleLease.devices.push({ id: 'synthetic', account: A, endpoint: subscription().endpoint, ...UA });
  expect(await sendDigestWeb(staleLease.deps, A, webPush.TEST_MESSAGE, async () => { throw new Error('lease'); })).toBe('retryable');
  expect(staleLease.sent).toHaveLength(0);
  const rejected = fixture({ status: 500 });
  rejected.devices.push({ id: 'test-device', account: A, endpoint: subscription().endpoint, ...UA });
  expect(await send(rejected)).toBe('unknown');
  expect(rejected.sent).toHaveLength(1);
});

it('rejects non-boolean event digest opt-in as HTTP 400 before any write', async () => {
  const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
  const res = await offline.request({ action: 'push.eventDigest.save', idToken: 'line-token', enabled: 'true' });
  expect(res).toMatchObject({ status: 400, body: { ok: false, code: 'event_preference' } });
});

describe('web push endpoint and payload validation', () => {
  it('accepts only https endpoints of the browsers push services', () => {
    for (const endpoint of ['https://fcm.googleapis.com/fcm/send/x', 'https://web.push.apple.com/QA', 'https://api.push.apple.com/3/x',
      'https://updates.push.services.mozilla.com/wpush/v2/x', 'https://wns2-par02p.notify.windows.com/w/?token=x'])
      expect(webPush.validateEndpoint(endpoint)).toBe(new URL(endpoint).href);
    for (const endpoint of ['http://fcm.googleapis.com/fcm/send/x', 'https://fcm.googleapis.com:8443/x', 'https://user:pw@fcm.googleapis.com/x',
      'https://evil.example/fcm.googleapis.com', 'https://push.apple.com.evil.example/x', 'https://notify.windows.com/x', 'https://169.254.169.254/latest',
      'https://localhost/x', `https://fcm.googleapis.com/${'x'.repeat(1100)}`, 42])
      expect(() => webPush.validateEndpoint(endpoint)).toThrow();
  });

  it('normalizes subscription keys and refuses wrong lengths or points off the curve', async () => {
    const padded = { endpoint: 'https://fcm.googleapis.com/fcm/send/abc', keys: { p256dh: `${UA.p256dh}=`, auth: `${UA.auth}==` } };
    expect(await webPush.validateSubscription(padded)).toEqual({ endpoint: padded.endpoint, p256dh: UA.p256dh, auth: UA.auth });
    const offCurve = base64UrlEncode(new Uint8Array([4, ...new Uint8Array(64).fill(1)]));
    for (const keys of [{ ...UA, auth: 'AAAA' }, { ...UA, p256dh: UA.p256dh.slice(4) }, { ...UA, p256dh: offCurve }])
      await expect(webPush.validateSubscription({ endpoint: padded.endpoint, keys })).rejects.toThrow('金鑰');
  });

  it('opens only Atlas URLs and keeps the encrypted payload under the size limit', () => {
    expect(webPush.validateAtlasUrl(CHART)).toBe(CHART);
    for (const url of ['https://evil.example/my-stock-screener/atlas/', 'https://wudn9922.github.io/other/', 'http://wudn9922.github.io/my-stock-screener/atlas/', 'javascript:alert(1)'])
      expect(() => webPush.validateAtlasUrl(url)).toThrow('Atlas');
    const { payload } = webPush.buildPayload({ title: '標'.repeat(500), body: '長'.repeat(5000), url: CHART, tag: 'x' }, 1);
    const decoded = JSON.parse(new TextDecoder().decode(payload));
    expect(decoded.title).toHaveLength(100);
    expect(decoded.body).toHaveLength(400);
    expect(payload.length).toBeLessThanOrEqual(webPush.MAX_PAYLOAD_BYTES);
    for (const tag of ['', 'bad tag!'])
      expect(() => webPush.buildPayload({ title: 'x', url: CHART, tag }, 1)).toThrow();
    const withScope = webPush.buildPayload({ title: 'x', url: CHART, tag: 'x' }, 1, 's'.repeat(43));
    expect(JSON.parse(new TextDecoder().decode(withScope.payload))).toHaveProperty('routingScope', 's'.repeat(43));
    expect(withScope.inboxMessage).not.toHaveProperty('routingScope');
    expect(() => webPush.buildPayload({ title: 'x', url: CHART, tag: 'x' }, 1, 's'.repeat(webPush.MAX_PAYLOAD_BYTES)))
      .toThrow('通知內容過長');
  });

  it('uses a stable, canonical RFC 8030 Topic without collapsing punctuation or shared prefixes', async () => {
    const tags = ['2330.TW:ma20', '2330_TW:ma20', 'BRK-B:line', 'BRK.B:line', 'atlas-test',
      `${'x'.repeat(63)}a`, `${'x'.repeat(63)}b`, 'a'];
    const topics = await Promise.all(tags.map(webPush.topicFor));
    expect(new Set(topics).size).toBe(tags.length);
    for (const [i, topic] of topics.entries()) {
      expect(topic).toMatch(/^[A-Za-z0-9_-]{32}$/);
      expect(base64UrlDecode(topic)).toHaveLength(24);
      expect(base64UrlEncode(base64UrlDecode(topic))).toBe(topic);
      expect(await webPush.topicFor(tags[i])).toBe(topic);
    }
  });
});

describe('push.notify server-to-server authentication', () => {
  it('rejects a missing, wrong or publishable key, in constant time, without reading subscriptions', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
    for (const headers of [{}, bearer('sb_publishable_offline_test_key_value'), bearer(`${SERVICE_KEY}x`), { authorization: SERVICE_KEY }])
      expect((await offline.request(notify(), headers)).status).toBe(401);
    expect(offline.rpcCalls).toHaveLength(0);
    expect(await webPush.bearerMatches(`Bearer ${SERVICE_KEY}`, [SERVICE_KEY])).toBe(true);
    expect(await webPush.bearerMatches(`Bearer ${SERVICE_KEY}`, [])).toBe(false);
  });

  it('accepts a server key in the other format after PostgREST confirms it, and caches that answer', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
    offline.devices.push({ id: 'd1', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/ok', ...UA });
    const first = await offline.request(notify(), bearer(CLOUD_RUN_KEY));
    expect(first.status).toBe(200);
    expect(first.body.data.sent).toBe(1);
    await offline.request(notify(), bearer(CLOUD_RUN_KEY));
    expect(offline.probes).toEqual([CLOUD_RUN_KEY]);
    // A publishable / anon key is refused by PostgREST, so it still gets 401 without touching subscriptions.
    const rpcBefore = offline.rpcCalls.length;
    expect((await offline.request(notify(), bearer('sb_publishable_offline_test_key_value'))).status).toBe(401);
    expect(offline.rpcCalls).toHaveLength(rpcBefore);
  });

  it('also accepts a new-style secret key listed in SUPABASE_SECRET_KEYS', () => {
    const keys = webPush.serverKeys((name) => ({ SUPABASE_SERVICE_ROLE_KEY: SERVICE_KEY, SUPABASE_SECRET_KEYS: JSON.stringify({ default: 'sb_secret_offline_test_value_1234' }) })[name]);
    expect(keys).toEqual([SERVICE_KEY, 'sb_secret_offline_test_value_1234']);
    expect(webPush.serverKeys(() => undefined)).toEqual([]);
  });

  it('sends one encrypted VAPID message per device, deletes 404/410 devices and counts other failures', async () => {
    const offline = fixture({
      grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      status: (url) => url.includes('gone') ? 410 : url.includes('broken') ? 500 : 201,
    });
    for (const endpoint of ['https://fcm.googleapis.com/fcm/send/ok', 'https://web.push.apple.com/gone', 'https://updates.push.services.mozilla.com/broken'])
      offline.devices.push({ id: endpoint, account: A, endpoint, ...UA });
    const result = await offline.request(notify(), bearer());
    expect(result).toEqual({ status: 200, body: { ok: true, data: { devices: 3, sent: 1, removed: 1, failed: 1 } } });
    expect(offline.rpcCalls.at(-1)).toEqual({ operation: 'report', account: A, payload: {
      ok: ['https://fcm.googleapis.com/fcm/send/ok'], gone: ['https://web.push.apple.com/gone'], failed: ['https://updates.push.services.mozilla.com/broken'] } });
    const message = offline.sent.find(entry => entry.url.includes('googleapis'))!;
    expect(message.headers['Content-Encoding']).toBe('aes128gcm');
    expect(message.headers.TTL).toBe('3600');
    expect(message.headers.Topic).toBe(await webPush.topicFor('2330.TW:breakout_up:20'));
    expect(message.headers.Authorization).toMatch(new RegExp(`^vapid t=[\\w-]+\\.[\\w-]+\\.[\\w-]+, k=${VAPID.pub}$`));
    const claims = JSON.parse(new TextDecoder().decode(base64UrlDecode(message.headers.Authorization.split('.')[1])));
    expect(claims.aud).toBe('https://fcm.googleapis.com');
    expect(message.body.length).toBeLessThan(4096);
    // Logs carry only status codes: no endpoint, key or alert content.
    expect(JSON.stringify(offline.logs)).not.toMatch(/googleapis|mozilla|apple|2330|vapid/);
  });

  it('refuses non-Atlas links and skips accounts without a cloud grant', async () => {
    const granted = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
    expect((await granted.request(notify({ url: 'https://evil.example/' }), bearer())).status).toBe(400);
    const revoked = fixture({ grants: [{ line_user_id: A, storage_mode: 'device', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
    revoked.devices.push({ id: 'd', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/ok', ...UA });
    expect((await revoked.request(notify(), bearer())).body.data).toMatchObject({ sent: 0, skipped: 'storage' });
    expect(revoked.sent).toHaveLength(0);
  });


  it('rejects the versioned stable action on old Edge before any LINE or Web Push provider sends', async () => {
    const offline = fixture({ legacyNotifyRouter: true,
      grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: A },
      lineResponse: () => new Response(null, { status: 200 }),
    });
    offline.devices.push({ id: 'device-a', account: A, endpoint: subscription().endpoint, ...UA });
    const event = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    expect((await offline.request(notify(event), bearer())).status).toBe(401);
    expect(offline.sent).toHaveLength(0);
    expect(offline.lineCalls).toHaveLength(0);
    expect(offline.inboxEvents.size).toBe(0);
    expect(offline.stableClaims.size).toBe(0);
  });

  it('keeps a genuine legacy runner working with the new Edge but rejects a stable request sent to the legacy action', async () => {
    const offline = fixture({
      grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: A },
      lineResponse: () => new Response(null, { status: 200 }),
    });
    await offline.consent(A);
    offline.devices.push({ id: 'device-a', account: A, endpoint: subscription().endpoint, ...UA });
    const misrouted = notify({ action: 'push.notify', stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START });
    expect(await offline.request(misrouted, bearer())).toMatchObject({ status: 400, body: { ok: false, code: 'stable_notify_action' } });
    expect(offline.sent).toHaveLength(0);
    expect(offline.lineCalls).toHaveLength(0);
    expect((await offline.request(notify(), bearer())).body.data).toMatchObject({ sent: 1, devices: 1 });
    expect(offline.sent).toHaveLength(1);
    expect(offline.lineCalls).toHaveLength(1);
    expect(offline.stableClaims.size).toBe(0);
  });

  it('requires a valid UUID, market session clock, server key and matching cloud entitlement for the new action', async () => {
    const offline = fixture({ env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: A }, lineResponse: () => new Response(null, { status: 200 }),
      scopeGrantQuery: true, grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
    });
    const event = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    expect((await offline.request(notify(event))).status).toBe(401);
    expect((await offline.request(notify({ ...event, eventId: 'not-a-uuid' }), bearer())).status).toBe(400);
    expect((await offline.request(notify({ ...event, sessionStartAt: '2026-12-20T16:00:00.000Z' }), bearer())).status).toBe(400);
    const other = 'U22222222222222222222222222222222';
    expect((await offline.request(notify({ ...event, line_user_id: other }), bearer())).body.data)
      .toMatchObject({ skipped: 'storage', sent: 0 });
    expect(offline.stableClaims.size).toBe(0);
    expect(offline.lineCalls).toHaveLength(0);
    expect(offline.sent).toHaveLength(0);
    await offline.consent(A);
    expect((await offline.request(notify(event), bearer())).body.data).toMatchObject({ line: 'accepted', deliveryUnknown: false });
    expect(offline.lineCalls).toHaveLength(1);
    expect(offline.lineCalls[0].to).toBe(A);
  });

  it('counts only a real LINE acceptance and scopes the actual retry key to the recipient', async () => {
    const eventId = STABLE_EVENT;
    const settings = (account: string) => ({
      grants: [{ line_user_id: account, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: account },
    });
    const accepted = fixture({ ...settings(A), lineResponse: () => new Response(null, { status: 409,
      headers: { 'x-line-accepted-request-id': 'fixture-acceptance' } }) });
    const withoutReceipt = fixture({ ...settings(A), lineResponse: () => new Response(null, { status: 409 }) });
    await accepted.consent(A);
    await withoutReceipt.consent(A);
    const event = { stableDelivery: true, eventId, sessionStartAt: STABLE_START };
    const request = () => accepted.request(notify(event), bearer());
    expect((await request()).body.data).toMatchObject({ sent: 0, devices: 0, line: 'accepted', deliveryUnknown: false });
    expect((await request()).body.data).toMatchObject({ sent: 0, line: 'ambiguous', deliveryUnknown: true });
    expect(accepted.lineCalls).toHaveLength(1);
    expect(accepted.lineCalls[0].key).not.toBe(eventId);
    expect((await withoutReceipt.request(notify(event), bearer())).body.data.line).toBe('failed');
    expect(withoutReceipt.lineCalls[0]).toEqual(accepted.lineCalls[0]);
    const other = 'U22222222222222222222222222222222';
    const otherUser = fixture({ ...settings(other), lineResponse: () => new Response(null, { status: 200 }) });
    await otherUser.consent(other);
    const otherResult = await otherUser.request(notify({ ...event, line_user_id: other }), bearer());
    expect(otherResult.body.data.line).toBe('accepted');
    expect(otherUser.lineCalls[0].to).toBe(other);
    expect(otherUser.lineCalls[0].key).not.toBe(accepted.lineCalls[0].key);
    const linked = 'E33333333333333333333333333333333';
    const previousLink = fixture({ ...settings(linked), links: [{ account_key: linked, line_user_id: A, updated_at: '2026-12-15T00:00:00Z' }],
      lineResponse: () => new Response(null, { status: 200 }) });
    const nextLink = fixture({ ...settings(linked), links: [{ account_key: linked, line_user_id: other, updated_at: '2026-12-16T16:00:00.000001Z' }],
      lineResponse: () => new Response(null, { status: 200 }) });
    await previousLink.consent(linked);
    await nextLink.consent(linked);
    const linkedEvent = { ...event, line_user_id: linked };
    await previousLink.request(notify(linkedEvent), bearer());
    expect(previousLink.lineCalls[0].to).toBe(A);
    expect((await nextLink.request(notify(linkedEvent), bearer())).body.data.line).toBe('no-target');
    expect((await nextLink.request(notify({ ...linkedEvent, sessionStartAt: undefined }), bearer())).status).toBe(400);
    expect(nextLink.lineCalls).toHaveLength(0);
    await nextLink.request(notify({ ...linkedEvent, eventId: 'faa01234-ff00-5001-aaaa-bb1234567890',
      sessionStartAt: '2026-12-17T16:00:00.000Z' }), bearer());
    expect(nextLink.lineCalls[0].to).toBe(other);
    expect(previousLink.lineCalls[0].key).not.toBe(nextLink.lineCalls[0].key);
    expect((await accepted.request(notify({ ...event, eventId: 'invalid' }), bearer())).status).toBe(400);
    expect(accepted.sent).toHaveLength(0);
  });

  it('sends zero LINE by default, sends only after owner opt-in, then stops on revoke', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: A },
      lineResponse: () => new Response(null, { status: 200 }),
    });
    const stable = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    expect((await offline.request(notify(stable), bearer())).body.data.line).toBe('no-target');
    expect(offline.lineCalls).toHaveLength(0);
    expect((await offline.request({ action: 'push.breakoutLine.save', idToken: 'fixture-token', enabled: true })).status).toBe(200);
    expect((await offline.request(notify(stable), bearer())).body.data.line).toBe('accepted');
    expect(offline.lineCalls.map(call => call.to)).toEqual([A]);
    expect(await breakoutLine.breakoutLinePreference(offline.db, A, false, false, {}))
      .toEqual({ available: false, enabled: true });
    expect(await breakoutLine.breakoutLinePreference(offline.db, A, false, true, { enabled: false }))
      .toEqual({ available: false, enabled: false });
    expect((await offline.request(notify({ ...stable, eventId: 'faa01234-ff00-5001-aaaa-bb1234567890' }), bearer())).body.data.line).toBe('no-target');
    expect(offline.lineCalls).toHaveLength(1);
  });

  it('does not use proof issued for a previous recipient after the account is relinked', async () => {
    const owner = 'E33333333333333333333333333333333';
    const other = 'U22222222222222222222222222222222';
    const link: Row = { account_key: owner, line_user_id: A, updated_at: '2026-12-15T00:00:00Z' };
    const offline = fixture({ grants: [{ line_user_id: owner, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: owner },
      links: [link], lineResponse: () => new Response(null, { status: 200 }),
    });
    await offline.consent(owner);
    link.line_user_id = other;
    const event = { line_user_id: owner, stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    expect((await offline.request(notify(event), bearer())).body.data.line).toBe('no-target');
    expect(offline.lineCalls).toHaveLength(0);
    await offline.consent(owner);
    expect((await offline.request(notify(event), bearer())).body.data.line).toBe('accepted');
    expect(offline.lineCalls.map(call => call.to)).toEqual([other]);
  });

  for (const relinkTo of [A, 'U22222222222222222222222222222222']) {
    it(`checks the current link and consent together even after relink to ${relinkTo === A ? 'the same' : 'a different'} LINE ID during admission`, async () => {
      const owner = 'E33333333333333333333333333333333';
      const link: Row = { account_key: owner, line_user_id: A, updated_at: '2026-12-15T00:00:00Z' };
      let armed = false;
      const offline = fixture({
        grants: [{ line_user_id: owner, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
        env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: owner },
        links: [link], lineResponse: () => new Response(null, { status: 200 }),
        beforeLineAdmission: async () => {
          if (!armed) return;
          armed = false;
          link.line_user_id = null;
          link.line_user_id = relinkTo;
          link.breakout_line_generation = NEXT_LINK;
          // Keep this inside the eligible session window; the generation must
          // independently reject it, even with the same original destination.
          link.updated_at = '2026-12-16T00:00:00Z';
        },
      });
      await offline.consent(owner);
      armed = true;
      const event = { line_user_id: owner, stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
      expect((await offline.request(notify(event), bearer())).body.data.line).toBe('no-target');
      expect(offline.lineCalls).toHaveLength(0);
      expect(await breakoutLine.breakoutLinePreference(offline.db, owner, true, false, {}))
        .toEqual({ enabled: false, available: true });
      await offline.consent(owner);
      expect((await offline.request(notify(event), bearer())).body.data.line).toBe('accepted');
      expect(offline.lineCalls.map(call => call.to)).toEqual([relinkTo]);
    });
  }

  it('fails closed for an old consent or missing admission RPC without disabling browser push', async () => {
    const base = { grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: A },
      lineResponse: () => new Response(null, { status: 200 }) };
    const old = fixture(base);
    const legacyHash = new Uint8Array(await crypto.subtle.digest('SHA-256',
      new TextEncoder().encode(JSON.stringify(['atlas-breakout-line-consent-v1', A, A]))));
    old.linePreferences.set(A, { updated_at: '1', settings: { breakoutLine:
      Array.from(legacyHash, byte => byte.toString(16).padStart(2, '0')).join('') } });
    expect(await breakoutLine.breakoutLinePreference(old.db, A, true, false, {}))
      .toEqual({ enabled: false, available: true });
    const stable = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    expect((await old.request(notify(stable), bearer())).body.data.line).toBe('no-target');
    expect((await old.request(notify(), bearer())).status).toBe(200);
    expect(old.lineCalls).toHaveLength(0);

    const offline = fixture({ ...base, missingLineAdmission: true });
    await offline.consent(A);
    offline.devices.push({ id: 'device-a', account: A, endpoint: subscription().endpoint, ...UA });
    const event = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    expect((await offline.request(notify(event), bearer())).body.data).toMatchObject({ line: 'retryable', sent: 1 });
    expect(offline.lineCalls).toHaveLength(0);
    expect(offline.sent).toHaveLength(1);
  });

  it('admits exactly one concurrent physical push even with inbox disabled, with owner- and event-scoped receipts', async () => {
    let started!: () => void;
    let release!: () => void;
    const entered = new Promise<void>(resolve => { started = resolve; });
    const held = new Promise<void>(resolve => { release = resolve; });
    let at = STABLE_NOW;
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      clock: () => at, beforePush: async () => { started(); await held; } });
    offline.devices.push({ id: 'device-a', account: A, endpoint: subscription().endpoint, ...UA });
    const event = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    const first = offline.request(notify(event), bearer());
    try {
      await Promise.race([entered, first.then(result => { throw new Error(`provider POST was not entered: ${result.status}`); })]);
      const overlap = await offline.request(notify(event), bearer());
      expect(overlap.body.data).toMatchObject({ sent: 0, deliveryUnknown: true });
      expect(offline.sent).toHaveLength(1);
    } finally { release(); }
    expect((await first).body.data).toMatchObject({ sent: 1, deliveryUnknown: false });
    at += 5 * 60_000; // exceed the legacy inbox provider lease before retrying the same event
    expect((await offline.request(notify(event), bearer())).body.data.deliveryUnknown).toBe(true);
    expect(offline.sent).toHaveLength(1);
    expect(offline.inboxEvents.size).toBe(0);
    expect(offline.stableClaims.size).toBe(1);
  });

  it('offers the marked volume text of a stable alert to one reader for the whole isolate, tied to the configured owner', async () => {
    const read = vi.fn(async (account: string) => account === OWNER ? '估量較昨 +35.2%' : null);
    const ownerVolume = vi.fn((_deps: Parameters<typeof createOwnerVolume>[0]) => read);
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }], scopeGrantQuery: true, ownerVolume });
    offline.devices.push({ id: 'owner', account: OWNER, endpoint: subscription().endpoint, ...UA }, { id: 'a', account: A, endpoint: subscription().endpoint, ...UA });
    const encrypt = vi.spyOn(pushCrypto, 'encryptPushPayload');
    try {
      const event = { stableDelivery: true, sessionStartAt: STABLE_START, volume: { symbol: '2330.TW', text: '量比 1.35' } };
      for (const [index, account] of [OWNER, A].entries())
        expect((await offline.request(notify({ ...event, line_user_id: account, eventId: STABLE_EVENT.slice(0, -1) + index }), bearer())).body.data.sent).toBe(1);
      expect((await offline.request(notify({ line_user_id: OWNER, volume: event.volume }), bearer())).body.data.sent).toBe(1);
      expect(encrypt.mock.calls.map(call => JSON.parse(new TextDecoder().decode(call[0])).body))
        .toEqual(['現價 1,050.00｜估量較昨 +35.2%', '現價 1,050.00｜量比 1.35', '現價 1,050.00｜量比 1.35']);
    } finally { encrypt.mockRestore(); }
    expect(ownerVolume).toHaveBeenCalledTimes(1);
    expect(ownerVolume.mock.calls[0][0].ownerId).toBe(OWNER);
    expect(read.mock.calls.map(call => call.slice(0, 2))).toEqual([[OWNER, '2330.TW'], [A, '2330.TW']]);
  });

  it('does not reactivate read inbox-only events or report them as physical sends', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      inboxEnabled: true });
    const event = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    const first = await offline.request(notify(event), bearer());
    expect(first.body.data).toMatchObject({ devices: 0, sent: 0, inboxStored: true, deliveryUnknown: false });
    expect(offline.inboxEvents.get(STABLE_EVENT)).toBe(false);
    expect((await offline.request({ action: 'push.inbox.readAll', idToken: 'line-token' })).status).toBe(200);
    expect((await offline.request(notify(event), bearer())).body.data.deliveryUnknown).toBe(true);
    expect(offline.inboxEvents.get(STABLE_EVENT)).toBe(true);
    expect(offline.sent).toHaveLength(0);
    expect(offline.lineCalls).toHaveLength(0);
  });

  it('fails closed without the claim migration and retries only a confirmed pre-delivery failure', async () => {
    let status = 400;
    const event = { stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START };
    for (const mode of ['missing', 'release lost', 'released'] as const) {
      status = 400;
      const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
        missingClaim: mode === 'missing', failClaimRelease: mode === 'release lost', status: () => status });
      offline.devices.push({ id: 'device-a', account: A, endpoint: subscription().endpoint, ...UA });
      expect((await offline.request(notify(event), bearer())).body.data.deliveryUnknown).toBe(mode !== 'released');
      status = 201;
      expect((await offline.request(notify(event), bearer())).body.data.sent).toBe(mode === 'released' ? 1 : 0);
      expect(offline.sent).toHaveLength(mode === 'missing' ? 0 : mode === 'release lost' ? 1 : 2);
      expect((await offline.request(notify({ ...event, sessionStartAt: '2026-12-11T16:00:00.000Z' }), bearer())).status).toBe(400);
    }
  });

  describe('when the database answers a stable claim late or not at all', () => {
    type Loss = 'none' | 'slow' | 'before' | 'after' | 'error';
    /** An in-memory ledger; `losses` decides, per request, what happens to the reply. */
    const ledgerFixture = (losses: Loss[], idempotent: boolean, claims = new Map<string, unknown>()) => {
      const operations: string[] = [];
      const attempts = new Set<unknown>();
      const line: string[] = [];
      const db = { rpc: async (name: string, p: Row) => {
        if (name === 'atlas_notification_inbox') return { data: null, error: null }; // disabled
        if (name === 'atlas_web_push') return { data: p.operation === 'targets' ? [] : {}, error: null };
        expect(name).toBe('atlas_stable_alert_claim');
        operations.push(String(p.operation));
        attempts.add(p.attempt);
        const loss = losses.shift() ?? 'none';
        if (loss === 'before') return new Promise<never>(() => {});
        if (loss === 'error') return { data: null, error: { code: '' } };
        const key = `${p.account}|${p.event}|${p.scope}`;
        let data: boolean;
        if (p.operation === 'claim') {
          data = !claims.has(key) || (idempotent && claims.get(key) === p.attempt);
          if (!claims.has(key)) claims.set(key, p.attempt);
        } else {
          data = claims.get(key) === p.attempt;
          if (data) claims.delete(key);
        }
        if (loss === 'after') return new Promise<never>(() => {});
        if (loss === 'slow') await new Promise(resolve => setTimeout(resolve, 900));
        return { data, error: null };
      } } as unknown as webPush.PushRpc;
      const env: Record<string, string> = { SUPABASE_URL: 'https://offline.invalid', SUPABASE_SERVICE_ROLE_KEY: SERVICE_KEY };
      const deps: webPush.PushDeps = { db, env: name => env[name], fetch: async () => new Response(null, { status: 201 }), now: () => STABLE_NOW };
      const send = async (outcome: webPush.LineOutcome = 'accepted') => {
        const result = webPush.handlePushNotify(new Request('https://offline.invalid', { headers: bearer() }),
          notify({ stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START }), deps, async () => {},
          async () => { line.push(outcome); return outcome; });
        // Key digests settle outside the fake clock, so advance in small steps until the handler answers.
        let settled = false;
        const done = () => { settled = true; };
        result.then(done, done);
        while (!settled) {
          await vi.advanceTimersByTimeAsync(50);
          await new Promise<void>(resolve => setImmediate(resolve));
        }
        return result;
      };
      return { send, operations, attempts, claims, line };
    };
    beforeEach(() => { vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }); });
    afterEach(() => { vi.useRealTimers(); });

    for (const idempotent of [true, false]) {
      const schema = idempotent ? 'after' : 'before';
      it(`sends once when a claim is slow or its reply is lost, ${schema} the idempotent-claim migration`, async () => {
        for (const loss of ['slow', 'before', 'after', 'error'] as const) {
          const offline = ledgerFixture([loss], idempotent);
          expect(await offline.send(), loss).toMatchObject({ line: 'accepted', deliveryUnknown: false });
          expect(offline.operations, loss).toEqual(loss === 'slow' ? ['claim']
            : loss === 'after' && !idempotent ? ['claim', 'claim', 'release', 'claim'] : ['claim', 'claim']);
          expect(offline.attempts.size, loss).toBe(1);
          expect(await offline.send(), loss).toMatchObject({ line: 'ambiguous', deliveryUnknown: true });
          expect(offline.line, loss).toHaveLength(1);
        }
      });

      it(`reports an unanswered claim as not sent and lets one later run send, ${schema} the migration`, async () => {
        for (const loss of ['before', 'after'] as const) {
          const offline = ledgerFixture([loss, loss, loss], idempotent);
          expect(await offline.send(), loss).toMatchObject({ sent: 0, line: 'retryable', deliveryUnknown: false });
          expect(offline.line, loss).toHaveLength(0);
          expect(await offline.send(), loss).toMatchObject({ line: 'accepted', deliveryUnknown: false });
          expect((await offline.send()).deliveryUnknown, loss).toBe(true);
          expect(offline.line, loss).toHaveLength(1);
        }
      });

      it(`never takes over the claim of another sender, ${schema} the migration`, async () => {
        const claims = new Map<string, unknown>([[`${A}|${STABLE_EVENT}|edge`, 'another-sender']]);
        for (const losses of [[], ['after'], ['after', 'after', 'after']] as Loss[][]) {
          const offline = ledgerFixture([...losses], idempotent, claims);
          await offline.send();
          expect(offline.line).toHaveLength(0);
          expect([...claims.values()]).toEqual(['another-sender']);
        }
      });
    }

    it('accepts a lost release reply only when the second answer shows the claim is gone', async () => {
      const offline = ledgerFixture(['none', 'after'], true);
      expect(await offline.send('no-target')).toMatchObject({ line: 'no-target', deliveryUnknown: false });
      expect(offline.operations).toEqual(['claim', 'release', 'release']);
      const unanswered = ledgerFixture(['none', 'before', 'before'], true);
      expect(await unanswered.send('no-target')).toMatchObject({ deliveryUnknown: true });
    });
  });

  it('labels a post-send provider error as unconfirmed rather than a proven rejection', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }], status: 500 });
    offline.devices.push({ id: 'device-a', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/uncertain', ...UA });
    const { body } = await offline.request(notify({ stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START }), bearer());
    expect(body.data).toMatchObject({ devices: 1, sent: 0, line: 'not-configured', deliveryUnknown: true });
    expect(offline.sent).toHaveLength(1);
  });

  it('does not send an unreserved device push when the inbox reservation is unavailable', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      lostReservation: true,
      env: { ATLAS_LINE_CHANNEL_ACCESS_TOKEN: 'fixture-token', ATLAS_BREAKOUT_MONITOR_OWNER: A },
      lineResponse: () => new Response(null, { status: 200 }),
    });
    await offline.consent(A);
    offline.devices.push({ id: 'device-a', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/uncertain', ...UA });
    const { body } = await offline.request(notify({ stableDelivery: true, eventId: STABLE_EVENT, sessionStartAt: STABLE_START }), bearer());
    expect(body.data).toMatchObject({ sent: 0, line: 'accepted', deliveryUnknown: true });
    expect(offline.sent).toHaveLength(0);
    expect(offline.lineCalls).toHaveLength(1);
  });

  it('answers 503 without sending when the VAPID secrets are missing', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }], env: { WEB_PUSH_VAPID_PRIVATE_KEY: '' } });
    expect(await offline.request(notify(), bearer())).toMatchObject({ status: 503, body: { code: 'not_configured' } });
  });
});

describe('push delivery', () => {
  it('checks actual scoped bytes before making any inbox or subscription call', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
    const encode = TextEncoder.prototype.encode;
    const mock = vi.spyOn(TextEncoder.prototype, 'encode').mockImplementation(function (this: TextEncoder, input) {
      if (input?.includes('"routingScope":')) return new Uint8Array(webPush.MAX_PAYLOAD_BYTES + 1);
      return encode.call(this, input);
    });
    try {
      expect(await offline.request(notify({ eventId: crypto.randomUUID() }), bearer()))
        .toMatchObject({ status: 413, body: { ok: false } });
      expect(offline.rpcCalls).toHaveLength(0);
      expect(offline.sent).toHaveLength(0);
    } finally { mock.mockRestore(); }
  });

  it('encrypts the authorized recipient scope, not a provided scope or raw identity', async () => {
    const offline = fixture({ grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] });
    const B = 'U' + '2'.repeat(32);
    offline.devices.push({ id: 'recipient-a', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/fixture-a', ...UA },
      { id: 'recipient-b', account: B, endpoint: 'https://fcm.googleapis.com/fcm/send/fixture-b', ...UA });
    const encrypt = vi.spyOn(pushCrypto, 'encryptPushPayload');
    try {
      const callerScope = await pushRoutingScope(B);
      expect(await offline.request(notify({ routingScope: callerScope }), bearer()))
        .toMatchObject({ status: 200, body: { data: { devices: 1, sent: 1 } } });
      expect(encrypt).toHaveBeenCalledTimes(1);
      const plaintext = new TextDecoder().decode(encrypt.mock.calls[0][0]);
      expect(JSON.parse(plaintext)).toMatchObject({ url: CHART, routingScope: await pushRoutingScope(A) });
      expect(plaintext).not.toContain(A);
      expect(plaintext).not.toContain(callerScope);
      expect(offline.sent.map(row => row.url)).toEqual(['https://fcm.googleapis.com/fcm/send/fixture-a']);
    } finally { encrypt.mockRestore(); }
  });

  it('reuses the VAPID JWT across sends to the same service and refreshes it before expiry', async () => {
    const offline = fixture({ env: { WEB_PUSH_SUBJECT: 'mailto:cache-test@example.invalid' } });
    const message = { title: 'test', url: CHART, tag: 'test' };
    offline.devices.push({ id: 'a1', account: A, endpoint: 'https://web.push.apple.com/QA', ...UA },
      { id: 'a2', account: A, endpoint: 'https://web.push.apple.com/QB', ...UA },
      { id: 'g1', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/QC', ...UA });
    let now = 1_800_000_000_000;
    offline.deps.now = () => now;
    const send = () => webPush.sendToUser(offline.deps, A, message);
    await Promise.all([send(), send()]);
    const appleTokens = () => offline.sent.filter(entry => entry.url.includes('push.apple.com')).map(entry => entry.headers.Authorization);
    const initial = appleTokens()[0];
    expect(appleTokens()).toEqual(Array(4).fill(initial));
    expect(offline.sent.find(entry => entry.url.includes('googleapis'))?.headers.Authorization).not.toBe(initial);
    now += 30 * 60 * 1000;
    await send();
    expect(appleTokens().at(-1)).toBe(initial);
    now += 11 * 3600 * 1000;
    await send();
    expect(appleTokens().at(-1)).not.toBe(initial);
    expect(appleTokens().at(-2)).toBe(appleTokens().at(-1));
  });

  it('retries exact 400 BadWebPushTopic once without Topic through push.notify', async () => {
    const offline = fixture({
      grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }],
      status: (url, headers) => url.includes('apple.com') && headers.Topic ? 400 : 201,
      reason: () => 'BadWebPushTopic',
    });
    const endpoint = 'https://web.push.apple.com/private-endpoint?token=private-token';
    offline.devices.push({ id: 'a1', account: A, endpoint, ...UA },
      { id: 'g1', account: A, endpoint: 'https://fcm.googleapis.com/fcm/send/one', ...UA });
    const tag = `${A}:breakout_up:20`;
    const info = vi.spyOn(console, 'info').mockImplementation(() => {});
    try {
      const result = await offline.request(notify({ tag }), bearer());
      expect(result.body.data).toEqual({ devices: 2, sent: 2, removed: 0, failed: 0 });
      const apple = offline.sent.filter(entry => entry.url === endpoint);
      expect(apple).toHaveLength(2);
      expect(apple[0].headers.Topic).toBe(await webPush.topicFor(tag));
      const remainingHeaders = { ...apple[0].headers };
      delete remainingHeaders.Topic;
      expect(apple[1].headers).toEqual(remainingHeaders);
      expect(apple[1].body).toEqual(apple[0].body);
      expect(offline.sent.filter(entry => entry.url.includes('googleapis'))).toHaveLength(1);
      const reports = offline.rpcCalls.filter(call => call.operation === 'report');
      expect(reports).toHaveLength(1);
      expect(reports[0].payload).toEqual({ ok: ['a1', 'g1'], gone: [], failed: [] });
      expect(info.mock.calls).toEqual([
        ['Web push retry without Topic', 'web.push.apple.com', 'ma', 400, 'BadWebPushTopic'],
        ['Web push retry result', 'web.push.apple.com', 'ma', 201],
      ]);
      const logs = JSON.stringify(info.mock.calls);
      for (const sensitive of [A, endpoint, 'private-token', apple[0].headers.Topic, SERVICE_KEY, VAPID.pub, CHART])
        expect(logs).not.toContain(sensitive);
    } finally { info.mockRestore(); }
  });

  it('counts an explicitly rejected retry once and only logs a safe provider family and tag class', async () => {
    const offline = fixture({ status: 400, reason: () => 'BadWebPushTopic' });
    offline.devices.push({ id: 'a1', account: A, endpoint: 'https://opaque-id.push.apple.com/private-id', ...UA });
    const info = vi.spyOn(console, 'info').mockImplementation(() => {});
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      const result = await webPush.sendToUser(offline.deps, A, { title: 'test', url: CHART, tag: A });
      expect(result).toEqual({ devices: 1, sent: 0, removed: 0, failed: 1 });
      expect(offline.sent).toHaveLength(2);
      expect(offline.sent[1].headers).not.toHaveProperty('Topic');
      expect(offline.rpcCalls.at(-1)?.payload).toEqual({ ok: [], gone: [], failed: ['a1'] });
      expect(info.mock.calls).toEqual([
        ['Web push retry without Topic', 'push.apple.com', 'other', 400, 'BadWebPushTopic'],
        ['Web push retry result', 'push.apple.com', 'other', 400],
      ]);
      expect(error.mock.calls).toEqual([['Web push delivery failed', 400, 'BadWebPushTopic']]);
    } finally { info.mockRestore(); error.mockRestore(); }
  });

  it.each([
    [400, undefined], [400, 'BadUrgency'], [400, 'BadWebPushTopic '], [401, 'BadWebPushTopic'],
    [413, 'PayloadTooLarge'], [429, 'TooManyRequests'], [503, 'BadWebPushTopic'],
  ])('does not retry %s with reason %s', async (status, reason) => {
    const offline = fixture({ status, reason: reason === undefined ? undefined : () => reason });
    offline.devices.push({ id: 'a1', account: A, endpoint: 'https://web.push.apple.com/private', ...UA });
    const info = vi.spyOn(console, 'info').mockImplementation(() => {});
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      expect(await webPush.sendToUser(offline.deps, A, { title: 'test', url: CHART, tag: 'atlas-test' }))
        .toEqual({ devices: 1, sent: 0, removed: 0, failed: 1 });
      expect(offline.sent).toHaveLength(1);
      expect(info).not.toHaveBeenCalled();
    } finally { info.mockRestore(); error.mockRestore(); }
  });

  it('logs a known Apple rejection reason without copying response text or subscription URLs', async () => {
    const offline = fixture({ status: 400, reason: endpoint => endpoint.endsWith('QA') ? 'BadJwtToken' : endpoint });
    offline.devices.push({ id: 'a1', account: A, endpoint: 'https://web.push.apple.com/QA', ...UA },
      { id: 'a2', account: A, endpoint: 'https://web.push.apple.com/QB', ...UA });
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      await expect(webPush.sendToUser(offline.deps, A, { title: 'test', url: CHART, tag: 'test' }))
        .resolves.toEqual({ devices: 2, sent: 0, removed: 0, failed: 2 });
      expect(error).toHaveBeenCalledWith('Web push delivery failed', 400, 'BadJwtToken');
      expect(error).toHaveBeenCalledWith('Web push delivery failed', 400);
      expect(JSON.stringify(error.mock.calls)).not.toContain('push.apple.com');
    } finally { error.mockRestore(); }
  });
});

describe('browser push actions', () => {
  const cloud = { grants: [{ line_user_id: A, storage_mode: 'cloud', label: '', updated_at: '2026-11-01T00:00:00Z' }] };
  it('subscribes with the device cap, lists devices without endpoints and sends a test to the callers own devices', async () => {
    const offline = fixture(cloud);
    const subscribed = await offline.request({ action: 'push.subscribe', idToken: 'line-token', subscription: subscription(), label: 'iPhone\u0000 主畫面 App' });
    expect(subscribed).toMatchObject({ status: 200, body: { ok: true, data: { devices: 1 } } });
    expect(offline.rpcCalls[0]).toMatchObject({ operation: 'subscribe', account: A, payload: { limit: webPush.MAX_SUBSCRIPTIONS_PER_USER, label: 'iPhone 主畫面 App' } });
    const status = await offline.request({ action: 'push.status', idToken: 'line-token', endpoint: subscription().endpoint });
    expect(status.body.data.devices).toEqual([expect.objectContaining({ service: 'Google', current: true, label: 'iPhone 主畫面 App' })]);
    expect(JSON.stringify(status.body)).not.toContain('fcm/send');
    expect(status.body.data.configured).toBe(true);
    const test = await offline.request({ action: 'push.test', idToken: 'line-token' });
    expect(test.body.data).toMatchObject({ devices: 1, sent: 1 });
  });

  it('requires a verified LINE identity with a cloud grant and validates the endpoint', async () => {
    expect((await fixture(cloud).request({ action: 'push.status' })).status).toBe(401);
    expect((await fixture({ grants: [] }).request({ action: 'push.status', idToken: 'line-token' })).status).toBe(403);
    const bad = await fixture(cloud).request({ action: 'push.subscribe', idToken: 'line-token', subscription: subscription('https://169.254.169.254/x') });
    expect(bad).toMatchObject({ status: 400, body: { code: 'unsupported_service' } });
  });
});

it('exposes LINE recipients only to a verified notification service', async () => {
  const emailKey = 'E' + '2'.repeat(32);
  const fx = fixture({ links: [{ account_key: emailKey, line_user_id: A }] });
  const request = { action: 'push.lineRecipient', accountKey: emailKey };
  expect((await fx.request(request, bearer('not-a-service-token'))).status).toBe(401);
  expect(await fx.request(request, bearer())).toMatchObject({ status: 200, body: { data: { lineUserId: A } } });
});

it.each([
  { name: 'only this subscription acknowledged', receipts: ['first'], expected: ['second'] },
  { name: 'page backgrounded before paint', receipts: [], expected: ['first', 'second'] },
  { name: 'ack lookup offline', receipts: null, expected: ['first', 'second'] },
])('keeps per-device push fallback: $name', async ({ receipts, expected }) => {
  const offline = fixture();
  const rpc = offline.deps.db.rpc.bind(offline.deps.db);
  const endpoints = ['first', 'second'].map(id => 'https://web.push.apple.com/' + id);
  endpoints.forEach((endpoint, i) => offline.devices.push({ id: i ? 'second' : 'first', account: A, endpoint, ...UA }));
  offline.deps.db.rpc = async (name, params) => {
    if (name !== 'atlas_notification_inbox') return rpc(name, params);
    expect(params.account).toBe(A);
    if (params.operation === 'reservePush' && !receipts) throw new Error('offline');
    return { data: params.operation === 'reservePush' ? { handled: receipts, busy: [] } : true, error: null };
  };
  await webPush.sendToUser(offline.deps, A, { ...webPush.TEST_MESSAGE, eventId: crypto.randomUUID() });
  expect(offline.sent.map(post => new URL(post.url).pathname.slice(1)).sort()).toEqual(expected);
});

it('stores an opted-in digest with no subscriptions and performs no external push', async () => {
  const offline = fixture({ env: { WEB_PUSH_VAPID_PUBLIC_KEY: '' } });
  const rpc = offline.deps.db.rpc.bind(offline.deps.db);
  const offers: unknown[] = [];
  offline.deps.db.rpc = async (name, params) => {
    if (name !== 'atlas_notification_inbox') return rpc(name, params);
    expect(params.operation).toBe('offer');
    offers.push(params.account);
    return { data: true, error: null };
  };
  expect(await sendDigestWeb(offline.deps, A, { ...webPush.TEST_MESSAGE, eventId: crypto.randomUUID() })).toBe('accepted');
  expect(offers).toEqual([A]);
  expect(offline.sent).toEqual([]);
});
