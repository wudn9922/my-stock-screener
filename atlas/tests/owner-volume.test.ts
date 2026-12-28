import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_ADMIN_LINE_ID as OWNER } from '../../supabase/functions/_shared/storageAccess';
import { createOwnerVolume } from '../../supabase/functions/user-settings/ownerVolume';
import { volumeAlertText } from '../../supabase/functions/_shared/volumeForecastText';
import * as webPush from '../../supabase/functions/user-settings/webPush';
import * as pushCrypto from '../../supabase/functions/user-settings/webPushCrypto';
import { MarketCalendarStore, type CalendarSession } from '../src/market-data/MarketCalendar';
import { forecastVolume, type VolumeForecast } from '../src/market-data/VolumeEstimator';
import { fugleVolumeEvidence } from '../src/market-data/volumeForecastFeed';
import { StockVolumeForecastChip } from '../src/ui/StockVolumeForecast';
import { createFugleIntraday } from '../../supabase/functions/market-chart/fugle';

// The synthetic volumes and real calendar that the estimator and its Python port share.
const shared = JSON.parse(readFileSync(new URL('../../tests/fixtures/volume-forecast/parity.json', import.meta.url), 'utf8')) as {
  calendars: Record<'US' | 'TW', { validFrom: string; validTo: string; sessions: Record<string, CalendarSession> }>;
  volumes: Record<'TW', Record<string, number[]>>;
};
const SECONDARY = 'U' + '2'.repeat(32), OTHER = 'U' + '3'.repeat(32);
const SERVICE_KEY = 'offline-service-role-key-for-tests';
const FUGLE_KEY = 'offline-fugle-key';
const VAPID = { WEB_PUSH_VAPID_PUBLIC_KEY: 'BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8',
  WEB_PUSH_VAPID_PRIVATE_KEY: 'yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw', WEB_PUSH_SUBJECT: 'mailto:alerts@example.invalid' };
const DEVICE = { id: 'device', endpoint: 'https://fcm.googleapis.com/fcm/send/abc',
  p256dh: 'BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4', auth: 'BTBZMqHH6r4Tts7J_aSIgg' };
const YAHOO = '20日同期 1.35 倍（不含集合競價）', PRICE = '現價 1,050.00（距 MA20 +5.00%）';
const BASIC = `${PRICE}｜${YAHOO}`;
const at = (day: string, clock: string) => Date.parse(`${day}T${clock}:00+08:00`);
const DAY = '2026-12-16', NOW = at(DAY, '10:32');
type Row = Record<string, unknown>;
type Grant = 'granted' | 'none' | 'error' | 'throws' | 'other-account' | 'hangs';
type Fault = 'hangs' | 'http' | 'malformed' | 'no-history';

function fugleBody({ pathname: path, searchParams }: URL, now: number, fault?: Fault) {
  const today = new Date(now + 28_800_000).toISOString().slice(0, 10), sessions = shared.calendars.TW.sessions;
  const base = { date: today, symbol: '2330', type: 'EQUITY', exchange: 'TWSE', market: 'TSE' };
  if (path.includes('/intraday/ticker/')) return { ...base, tradingCurrency: 'TWD', securityStatus: 'NORMAL', boardLot: 1000, securityType: '01' };
  // Fugle has no 13:25 bucket: the closing auction is its own 13:30 row.
  const rows = (day: string) => (shared.volumes.TW[day] ?? []).map((shares, slot) => ({
    at: sessions[day]!.open + (slot === 53 ? 54 : slot) * 300, volume: Math.floor(shares / 1000) }));
  if (path.includes('/intraday/candles/')) return fault === 'malformed' ? { ...base, timeframe: '5', data: [{ date: 'x' }] } : { ...base, timeframe: '5',
    data: rows(today).filter(row => row.at * 1000 <= now)
      .map(row => ({ date: new Date(row.at * 1000).toISOString(), open: 1050, high: 1050, low: 1050, close: 1050, volume: row.volume })) };
  return { symbol: '2330', exchange: 'TWSE', timeframe: '5', sort: 'asc', data: Object.keys(shared.volumes.TW).filter(day => day >= searchParams.get('from')! && day < today)
    .flatMap(rows).map(row => ({ date: new Date(row.at * 1000).toISOString(), volume: row.volume })) };
}
const calendarBody = () => ({ version: 1, generatedAt: '2026-12-24T00:00:00Z', validFrom: shared.calendars.TW.validFrom, validTo: shared.calendars.TW.validTo,
  markets: { TW: { timezone: 'Asia/Taipei', sessions: shared.calendars.TW.sessions }, US: { timezone: 'America/New_York', sessions: shared.calendars.US.sessions } } });

function harness(options: { now?: number; grant?: Grant; grantsEnabled?: boolean; fault?: Fault; key?: boolean; admitted?: boolean; claimDelay?: number; loseFirstClaim?: boolean; calendar?: boolean } = {}) {
  const state = { now: options.now ?? NOW, fault: options.fault };
  const requests: { url: string; key: string | null }[] = [], grantReads: string[] = [];
  const env: Record<string, string> = { SUPABASE_SERVICE_ROLE_KEY: SERVICE_KEY, ...VAPID,
    ...(options.key === false ? {} : { FUGLE_API_KEY: FUGLE_KEY }), ...(options.grantsEnabled === false ? {} : { FUGLE_SELF_ACCOUNT_GRANTS: 'true' }) };
  const stored: { account: string; message: Row }[] = [], line: webPush.PushMessage[] = [];
  const claims = new Map<string, Row>();
  let waited = 0;
  const pushed: string[] = [];
  let lost = options.loseFirstClaim === true;
  const network = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    if (url.hostname === 'fcm.googleapis.com') { pushed.push(url.href); return new Response(null, { status: 201 }); }
    if (url.hostname === 'wudn9922.github.io') return options.calendar === false ? new Response(null, { status: 404 }) : Response.json(calendarBody());
    expect(url.origin).toBe('https://api.fugle.tw');
    requests.push({ url: url.pathname, key: new Headers(init?.headers).get('X-API-KEY') });
    if (state.fault === 'hangs') return new Promise<never>(() => {});
    if (state.fault === 'http' || state.fault === 'no-history' && url.pathname.includes('/historical/')) return new Response(null, { status: 500 });
    return Response.json(fugleBody(url, state.now, state.fault));
  };
  const database = {
    from: (table: string) => {
      expect(table).toBe('atlas_fugle_self_grant');
      const filters: Row = {};
      const query = {
        select: () => query, abortSignal: () => query, maybeSingle: () => query,
        eq: (key: string, value: string) => { filters[key] = value; return query; },
        then: (resolve: (value: unknown) => void, reject: (error: Error) => void) => {
          grantReads.push(String(filters.secondary_key));
          expect(filters.owner_key).toBe(OWNER);
          const grant = options.grant ?? 'granted';
          if (grant === 'hangs') return;
          if (grant === 'throws') return reject(new Error('offline'));
          if (grant === 'error') return resolve({ data: null, error: { code: '57014' } });
          if (grant === 'other-account') return resolve({ data: { secondary_key: OTHER }, error: null });
          resolve({ data: grant === 'granted' && filters.secondary_key === SECONDARY ? { secondary_key: SECONDARY } : null, error: null });
        },
      };
      return query;
    },
    rpc: (name: string, parameters: Row) => {
      const answer = async () => {
        if (name === 'atlas_claim_fugle_request') return { data: options.admitted !== false, error: null };
        if (name === 'atlas_stable_alert_claim') {
          if (options.claimDelay) await new Promise(resolve => setTimeout(resolve, options.claimDelay));
          const key = `${parameters.account}|${parameters.event}`;
          if (parameters.operation === 'release') return { data: claims.get(key)?.attempt === parameters.attempt && claims.delete(key), error: null };
          if (claims.has(key)) return { data: false, error: null };
          claims.set(key, parameters);
          if (lost) { lost = false; return new Promise<never>(() => {}); }
          return { data: true, error: null };
        }
        if (name === 'atlas_notification_inbox') {
          if (parameters.operation === 'offer') stored.push({ account: String(parameters.account), message: (parameters.payload as Row).message as Row });
          return { data: parameters.operation === 'reservePush' ? { handled: [], busy: [] } : true, error: null };
        }
        expect(name).toBe('atlas_web_push');
        return { data: parameters.operation === 'targets' ? [DEVICE] : {}, error: null };
      };
      return Object.assign(answer(), { abortSignal: answer });
    },
  };
  const read = createOwnerVolume({ database: database as never, ownerId: OWNER, env: name => env[name], fetch: network as typeof fetch, now: () => state.now });
  const owner = vi.fn(async (...call: Parameters<typeof read>) => {
    const asked = Date.now();
    try { return await read(...call); } finally { waited = Date.now() - asked; }
  });
  const deps: webPush.PushDeps = { db: database as never, env: name => env[name], fetch: network as typeof fetch, now: () => state.now };
  const encrypt = vi.mocked(pushCrypto.encryptPushPayload).mockClear();
  let events = 0;
  const send = async (account: string, extra: Row = {}) => {
    const result = webPush.handlePushNotify(new Request('https://offline.invalid', { headers: { authorization: `Bearer ${SERVICE_KEY}` } }), {
      action: 'push.notifyStable', stableDelivery: true, line_user_id: account, eventId: `00000000-0000-5000-8000-00000000000${events++}`,
      sessionStartAt: new Date(at(new Date(state.now + 28_800_000).toISOString().slice(0, 10), '00:00')).toISOString(),
      title: '🚨 2330.TW 台積電 向上突破 MA20', body: BASIC, tag: '2330.TW:ma20',
      url: 'https://wudn9922.github.io/my-stock-screener/atlas/?page=chart&tf=1D&symbol=2330.TW',
      volume: { symbol: '2330.TW', text: YAHOO }, ...extra,
    }, deps, async () => {}, async (_account, message) => { line.push(message); return 'accepted'; }, owner);
    let settled = false;
    const done = () => { settled = true; };
    result.then(done, done);
    while (!settled) { // Digests settle outside the fake clock, which only runs while something waits for it.
      for (let turn = 0; turn < 5; turn++) await new Promise<void>(resolve => setImmediate(resolve));
      if (vi.getTimerCount()) await vi.advanceTimersByTimeAsync(50);
    }
    return { ...await result as Row, waited };
  };
  return { state, requests, grantReads, stored, line, claims, pushed, owner, send, env,
    /** What is encrypted for the phone and what the in-app notice reads; the two must agree. */
    shown: () => {
      const pushes = encrypt.mock.calls.map(call => JSON.parse(new TextDecoder().decode(call[0])).body as string);
      expect(stored.map(row => row.message.body)).toEqual(pushes);
      return pushes;
    } };
}

/** The text of the site's own volume chip for the same moment and data. */
async function siteChip(now: number) {
  const feed = createFugleIntraday({ now: () => now, key: () => 'k', claim: async () => true,
    fetcher: async url => Response.json(fugleBody(new URL(String(url)), now)) });
  const raw = await (await feed.volumeProfile(new URLSearchParams({ volumeProfile: 'fugle-5m-v1', symbol: '2330.TW' }), true, {})).json();
  const calendar = new MarketCalendarStore({ url: 'https://fixture.test/', fetcher: async () => Response.json(calendarBody()) });
  await calendar.ensure(now);
  const seconds = now / 1000, packet = fugleVolumeEvidence(raw, '2330.TW', seconds)!;
  const forecast = forecastVolume({ symbol: '2330.TW', day: new Date(now + 28_800_000).toISOString().slice(0, 10), now: seconds, evidence: packet.evidence, calendar });
  const markup = renderToStaticMarkup(createElement(StockVolumeForecastChip, { symbol: '2330.TW', forecast }));
  return /chip-copy">(.*?)<\/span>/.exec(markup)![1].replace(/<\/?small>/g, '');
}

let logs: unknown[][];
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'], now: NOW });
  // Real encryption takes real time, which would run the fake clock into the device deadline on a busy machine.
  vi.spyOn(pushCrypto, 'encryptPushPayload').mockResolvedValue(new Uint8Array(1));
  vi.spyOn(pushCrypto, 'vapidJwt').mockResolvedValue('jwt');
  logs = [];
  for (const method of ['log', 'info', 'warn', 'error'] as const) vi.spyOn(console, method).mockImplementation((...args) => { logs.push(args); });
});
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

describe('Taiwan volume text in the owner\'s own notifications', () => {
  it('gives the owner the site\'s headline in push and inbox, while LINE keeps the monitor\'s text', async () => {
    const h = harness();
    expect(await h.send(OWNER)).toMatchObject({ sent: 1, inboxStored: true, line: 'accepted', deliveryUnknown: false });
    const chip = await siteChip(NOW);
    expect(chip).toBe('估量較昨 +2.4%');
    expect(h.shown()).toEqual([`${PRICE}｜${chip}`]);
    expect(h.stored[0].account).toBe(OWNER);
    expect(h.line.map(message => message.body)).toEqual([BASIC]);
    expect(h.requests.map(request => request.key)).toEqual([FUGLE_KEY, FUGLE_KEY, FUGLE_KEY]);
    expect(h.grantReads).toEqual([]);
    expect(JSON.stringify(logs)).not.toMatch(/估量|offline-fugle-key/);
  });

  it('gives it to the owner\'s granted second account, and one stock\'s alerts share one read', async () => {
    const h = harness();
    await h.send(SECONDARY);
    await h.send(OWNER, { tag: '2330.TW:ma60' });
    await h.send(SECONDARY, { tag: '2330.TW:ma60' });
    expect(new Set(h.shown())).toEqual(new Set([`${PRICE}｜估量較昨 +2.4%`]));
    expect(h.requests).toHaveLength(3);
    expect(h.grantReads).toEqual([SECONDARY, SECONDARY]); // Proved again for every delivery, also with a warm cache.
  });

  it('never asks Fugle for, or shows its data to, any other account, even with a warm cache', async () => {
    const h = harness();
    await h.send(OWNER);
    h.requests.length = 0;
    await h.send(OTHER);
    expect(h.shown()).toEqual([`${PRICE}｜估量較昨 +2.4%`, BASIC]);
    expect(h.requests).toEqual([]);
  });

  it.each<[string, Parameters<typeof harness>[0]]>([
    ['the grant was removed', { grant: 'none' }], ['the grant lookup fails', { grant: 'error' }], ['the lookup throws', { grant: 'throws' }],
    ['the lookup answers for another account', { grant: 'other-account' }], ['the lookup hangs', { grant: 'hangs' }],
    ['grants are switched off', { grantsEnabled: false }],
  ])('keeps the monitor\'s text for the second account when %s', async (_name, options) => {
    const h = harness(options);
    expect(await h.send(SECONDARY)).toMatchObject({ sent: 1, deliveryUnknown: false });
    expect(h.shown()).toEqual([BASIC]);
    expect(h.requests).toEqual([]);
  });

  it.each<[string, Parameters<typeof harness>[0]]>([
    ['Fugle never answers', { fault: 'hangs' }], ['Fugle fails', { fault: 'http' }], ['the data is malformed', { fault: 'malformed' }],
    ['history is missing', { fault: 'no-history' }], ['the key is missing', { key: false }], ['the shared quota is used up', { admitted: false }],
    ['the calendar is unavailable', { calendar: false }],
  ])('still sends the owner the monitor\'s text on time when %s', async (_name, options) => {
    const h = harness(options);
    const result = await h.send(OWNER);
    expect(result).toMatchObject({ sent: 1, inboxStored: true, deliveryUnknown: false });
    expect(h.shown()).toEqual([BASIC]);
    expect(result.waited).toBeLessThanOrEqual(2550);
  });

  it('uses only the first five seconds of a request, which a slow claim could have used anyway', async () => {
    const limitAfter = async (options: Parameters<typeof harness>[0]) => {
      const h = harness(options);
      await h.send(OWNER);
      return { limit: h.owner.mock.calls[0][2], requests: h.requests.length, body: h.shown()[0] };
    };
    const better = `${PRICE}｜估量較昨 +2.4%`;
    const slow = await limitAfter({ claimDelay: 1900 });
    expect(slow).toMatchObject({ requests: 3, body: better });
    expect(slow.limit).toBeLessThanOrEqual(2500);
    vi.mocked(pushCrypto.encryptPushPayload).mockClear();
    // One lost answer and three slow ones: still inside the window, then beyond it.
    const near = await limitAfter({ loseFirstClaim: true, claimDelay: 500 });
    expect(near).toMatchObject({ requests: 3, body: better });
    expect(near.limit).toBeLessThanOrEqual(1500);
    vi.mocked(pushCrypto.encryptPushPayload).mockClear();
    const spent = await limitAfter({ loseFirstClaim: true, claimDelay: 1900 });
    expect(spent).toMatchObject({ requests: 0, body: BASIC });
    expect(spent.limit).toBeLessThanOrEqual(0);
  });

  it('stops waiting for a slow source during a burst of alerts, then tries again', async () => {
    const h = harness({ fault: 'hangs' });
    const waited = [];
    for (const symbol of ['2330.TW', '2454.TW', '2317.TW']) waited.push((await h.send(OWNER, { volume: { symbol, text: YAHOO } })).waited);
    expect(waited[0]).toBeGreaterThanOrEqual(2500);
    expect(waited[2]).toBeLessThan(500);
    expect(h.shown()).toEqual([BASIC, BASIC, BASIC]);
    h.state.fault = undefined;
    h.state.now += 6 * 60_000;
    await h.send(OWNER);
    expect(h.shown().at(-1)).toMatch(/^現價 1,050\.00（距 MA20 \+5\.00%）｜估量較昨 /);
  });

  it.each([
    ['a special day', at('2026-12-18', '11:01'), '特殊日略過估量'],
    ['a reference day before a special day', at('2026-12-01', '11:01'), '估量較 11/27 +34.9%'],
    ['the first minutes', at(DAY, '09:11'), '估量較昨 +20.5%（早盤 15 分波動大）'],
    ['a completed session', at(DAY, '13:35'), '收盤量較昨 +0.9%'],
  ])('uses the site\'s wording on %s', async (_name, now, expected) => {
    const h = harness({ now });
    await h.send(OWNER);
    expect(h.shown()).toEqual([`${PRICE}｜${expected}`]);
    expect(expected.replace(/[（）]/g, ' ').trim()).toBe(await siteChip(now));
  });

  it('keeps the site\'s small print when it cannot compare whole days', () => {
    const forecast = { status: 'insufficient_liquidity', rvol20SameTime: 1.354, validHistoryDays: 12, vsRefChangePct: null, delayMinutes: 7, timeKey: '10:30' };
    expect(volumeAlertText(forecast as VolumeForecast, '2330.TW')).toBe('20日同期 1.35×（有效 12 日，至 10:30 台北）');
  });

  it('preserves the closing-volume percentage at the existing 400-character push/inbox boundary', async () => {
    const h = harness({ now: at(DAY, '13:35') });
    const label = '收盤量較昨 +0.9%';
    const prices = PRICE.padEnd(400 - 1 - label.length, '價');
    await h.send(OWNER, { body: prices, volume: { symbol: '2330.TW', text: '' } });
    expect(h.shown()).toEqual([`${prices}｜${label}`]);
    const [payload] = vi.mocked(pushCrypto.encryptPushPayload).mock.calls[0]!;
    expect(payload.byteLength).toBeLessThanOrEqual(webPush.MAX_PAYLOAD_BYTES);
  });

  it('keeps the monitor\'s text before the first completed five minutes', async () => {
    const h = harness({ now: at(DAY, '09:03') });
    await h.send(OWNER);
    expect(h.shown()).toEqual([BASIC]);
  });

  it('adds the headline when the monitor had no volume text, and ignores a body it does not recognise', async () => {
    const h = harness();
    await h.send(OWNER, { body: PRICE, volume: { symbol: '2330.TW', text: '' } });
    await h.send(OWNER, { body: PRICE });
    await h.send(OWNER, { volume: { symbol: '2330.TW' } });
    expect(h.shown()).toEqual([`${PRICE}｜估量較昨 +2.4%`, PRICE, BASIC]);
  });

  it('leaves US, index, ETF and older monitors\' alerts alone', async () => {
    const h = harness();
    const body = '現價 181.80｜估量較昨 +35.2%';
    for (const volume of [undefined, { symbol: 'NVDA', text: '估量較昨 +35.2%' }, { symbol: '^TWII', text: '估量較昨 +35.2%' }, { symbol: '0050.TW', text: '估量較昨 +35.2%' }])
      await h.send(OWNER, { body, volume });
    expect(h.shown()).toEqual(Array(4).fill(body));
    expect(h.requests).toEqual([]);
  });

  it('claims before reading, and a retry of the same event sends nothing and reads nothing', async () => {
    const h = harness(), eventId = '00000000-0000-5000-8000-0000000000ff';
    await h.send(OWNER, { eventId });
    const [claim] = h.claims.values();
    expect(claim).toMatchObject({ account: OWNER, event: eventId, scope: 'edge', session_start: '2026-12-15T16:00:00.000Z' });
    expect(JSON.stringify(claim)).not.toContain('估量');
    expect(await h.send(OWNER, { eventId })).toMatchObject({ sent: 0, deliveryUnknown: true });
    expect(h.pushed).toHaveLength(1);
    expect(h.owner).toHaveBeenCalledTimes(1);
    expect(h.claims.size).toBe(1);
  });
});
