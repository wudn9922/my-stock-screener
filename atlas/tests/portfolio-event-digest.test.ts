import { describe, expect, it, vi } from 'vitest';
import {
  digestEvents, fetchDigestReport, ownedKeys, requireDigestTrigger, runEventDigest, type Channel,
  type Delivery, type DigestDeps,
} from '../../supabase/functions/user-settings/eventDigest';
import { sendLinePushResult } from '../../supabase/functions/user-settings/linePush';

const u = 'U' + '1'.repeat(32), v = 'E' + '2'.repeat(32);
const now = Date.parse('2026-12-05T12:05:00Z');
const date = '2026-12-05';
const event = (symbol: string | null, kind: string, day = date, market = 'TW') =>
  ({ symbol, kind, date: day, market, detail: 'public event', source: 'fixture' });
const data = (events: unknown[], stamp = now) => ({ version: 1, generatedAt: new Date(stamp).toISOString(), events });
const portfolio = (owner: string) => ({ holdings: [
  { line_user_id: owner, symbol: '2330.TW', market: 'TW', quantity: '2' },
  { line_user_id: owner, symbol: 'AAPL', market: 'CRYPTO', quantity: 1 },
  { line_user_id: owner, symbol: '2344.TW', market: 'TW', quantity: 0 },
  { line_user_id: owner === u ? v : u, symbol: '9999.TW', market: 'TW', quantity: 1 },
], watchlists: [
  { line_user_id: owner, definition: { kind: 'manual', market: 'TW', symbols: ['2330.TW'] } },
  { line_user_id: owner, definition: { kind: 'rules', market: 'US', history: [
    { date: '2026-12-06', members: [{ symbol: 'META' }] },
    { date: '2026-12-04', members: [{ symbol: 'NVDA' }] },
    { date: '2026-12-02', members: [{ symbol: 'MSFT' }] },
  ] } },
  { line_user_id: owner, definition: { kind: 'manual', market: 'US', symbols: ['AMD'], cloud: { userId: 'foreign' } } },
] });
function harness() {
  let stamp = now;
  let doc: unknown = data([event('2330.TW', 'notice', '2026-12-06'), event('NVDA', 'earnings', '2026-12-07', 'US')]);
  let available = true;
  let id = 0;
  const claims = new Map<string, Delivery & { day: string; owner: string; keys: string[] }>();
  const receipts: { channel: Channel; event_key: string; owner: string }[] = [];
  const deliveries: { owner: string; channel: Channel; id: string; body: string }[] = [];
  const send = vi.fn<DigestDeps['send']>(async (owner, channel, id, message) => {
    deliveries.push({ owner, channel, id, body: message.body });
    return 'accepted';
  });
  const deps: DigestDeps = {
    startScan: vi.fn(async () => true), now: () => stamp, due: vi.fn(async () => [u]), expire: vi.fn(async () => undefined),
    allowed: vi.fn(async () => available), owned: vi.fn(async owner => portfolio(owner)),
    canSend: vi.fn(async () => true), report: vi.fn(async () => doc),
    receipts: vi.fn(async (owner, keys) => receipts.filter(r => r.owner === owner && keys.includes(r.event_key))),
    deliveries: vi.fn(async (owner, day) => [...claims.values()].filter(row => row.day === day && row.owner === owner)),
    reserve: vi.fn<DigestDeps['reserve']>(async (owner, day, channel, keys, body) => {
      if ([...claims.values()].some(r => r.owner === owner && r.day === day && r.channel === channel)
          || receipts.some(r => r.owner === owner && r.channel === channel && keys.includes(r.event_key))) return null;
      const delivery = { id: String(++id), owner, day, channel, body, keys, status: 'reserved', attempts: 0 } as const;
      claims.set(delivery.id, delivery);
      return delivery.id;
    }),
    claim: vi.fn(async (owner, id) => {
      const row = claims.get(id);
      if (!row || row.owner !== owner || row.attempts >= 2 || !['reserved', 'retryable'].includes(row.status)) return null;
      row.status = 'sending';
      return ++row.attempts;
    }),
    finish: vi.fn<DigestDeps['finish']>(async (owner, id, attempt, result) => {
      const row = claims.get(id);
      if (row && row.owner === owner && row.attempts === attempt) {
        row.status = result;
        if (result === 'accepted' || result === 'partial')
          receipts.push(...row.keys.map(event_key => ({ owner, channel: row.channel, event_key })));
      }
    }),
    markScanned: vi.fn(async () => undefined), send,
  };
  return { deps, deliveries, claims, send, set: (value: unknown) => { doc = value; },
    advance: (value: number) => { stamp = value; }, off: () => { available = false; } };
}

describe('private portfolio events digest', () => {
  it('only matches known securities and alert types within three Taipei calendar days', () => {
    expect(digestEvents(data([
      event('2330.TW', 'notice'), { ...event('2330.TW', 'notice'), detail: 'amended text' },
      event('2330.TW', 'cash-dividend', '2026-12-07'), event('2330.TW', 'disposal-start', '2026-12-06'),
      event('2330.TW', 'stock-dividend', '2026-12-04'), event('2330.TW', 'notice', '2026-12-08'),
      event(null, 'holiday'), event('2330.TW', 'disposal-end'), event('2330.TW', 'earnings', date, 'US'),
      event('^GSPC', 'notice', date, 'US'), event('BTC-USD', 'earnings', date, 'US'), event('AAPL', 'earnings', '2026-02-31', 'US'),
    ]), date, now).map(row => row.key)).toEqual([
      'TW/2330.TW/notice/2026-12-05', 'TW/2330.TW/disposal-start/2026-12-06', 'TW/2330.TW/cash-dividend/2026-12-07',
    ]);
    const mine = portfolio(u);
    expect([...ownedKeys(u, mine.holdings, mine.watchlists, date)]).toEqual(['TW/2330.TW', 'US/NVDA']);
  });

  it('deduplicates across channels independently, concurrent deliveries and overlapping dates', async () => {
    const h = harness();
    h.deps.due = async () => [u, v];
    await Promise.all([runEventDigest(h.deps), runEventDigest(h.deps)]);
    expect(h.deliveries).toHaveLength(4);
    expect(h.deliveries.map(x => [x.owner, x.channel]).sort()).toEqual([[v, 'line'], [v, 'web'], [u, 'line'], [u, 'web']]);
    expect(h.deliveries[0].body.match(/2330\.TW/g)).toHaveLength(1);
    expect(h.deliveries[0].body).toContain('NVDA');
    h.advance(now + 86_400_000);
    await runEventDigest(h.deps);
    expect(h.deliveries).toHaveLength(4);
  });

  it('sends nothing for remote-disabled, quiet, unavailable, or off-schedule runs', async () => {
    const h = harness();
    h.off();
    await runEventDigest(h.deps);
    expect(h.deps.owned).not.toHaveBeenCalled();
    expect(h.send).not.toHaveBeenCalled();
    const quiet = harness();
    quiet.set(data([]));
    await runEventDigest(quiet.deps);
    expect(quiet.send).not.toHaveBeenCalled();
    quiet.set(data([], now - 5 * 86_400_000));
    await expect(runEventDigest(quiet.deps)).rejects.toThrow('事件資料尚未更新');
    expect(quiet.deps.owned).not.toHaveBeenCalled();
    quiet.advance(now - 60_001);
    await runEventDigest(quiet.deps);
    expect(quiet.send).not.toHaveBeenCalled();
  });

  it('checks source age on the first tick even without subscribers; does not start another job or send', async () => {
    const h = harness();
    h.deps.due = async () => [];
    h.set(data([], now - 37 * 60 * 60_000));
    expect(await runEventDigest(h.deps)).toMatchObject({ source: 'aged', accepted: 0, scanned: 0 });
    expect(h.send).not.toHaveBeenCalled();
    h.advance(now + 10 * 60_000);
    expect(await runEventDigest(h.deps)).toMatchObject({ source: 'not-checked' });
    expect(h.deps.report).toHaveBeenCalledOnce();
  });

  it('classifies a source fetch timeout as a sanitized source outage before any account or send work', async () => {
    const h = harness();
    const privateDiagnostic = 'inert-private-transport-marker';
    const fetcher = vi.fn<typeof fetch>().mockRejectedValueOnce(new DOMException(privateDiagnostic, 'TimeoutError'));
    h.deps.report = () => fetchDigestReport(fetcher);
    await expect(runEventDigest(h.deps)).rejects.toMatchObject({
      status: 503, code: 'event_source', message: '事件資料暫無法讀取。',
    });
    expect(h.deps.startScan).not.toHaveBeenCalled();
    expect(h.send).not.toHaveBeenCalled();
    expect(fetcher).toHaveBeenCalledOnce();
  });

  it('reports older pending deliveries and newly ambiguous outcomes as private-safe aggregate counts', async () => {
    const h = harness();
    h.advance(now + 10 * 60_000);
    await h.deps.reserve(u, date, 'line', ['test-state-only'], 'test body');
    const line = [...h.claims.values()][0];
    line.status = 'retryable';
    line.retry_at = new Date(now).toISOString();
    h.send.mockImplementation(async (_owner, channel) => channel === 'line' ? 'ambiguous' : 'accepted');
    const result = await runEventDigest(h.deps);
    expect(result).toMatchObject({ source: 'current', agedDeliveries: 1, ambiguousDeliveries: 1, deferred: 1 });
    expect(JSON.stringify(result)).not.toContain(u);
    expect(JSON.stringify(result)).not.toContain('test-state-only');
  });

  it('processes later accounts next tick and does not skip a peer when one provider fails', async () => {
    const h = harness();
    const owners = Array.from({ length: 42 }, (_, i) => `E${i.toString(16).padStart(32, '0')}`);
    const attempted = new Set<string>();
    const done = new Set<string>();
    const failing = owners[0];
    h.deps.due = vi.fn(async () => [
      ...owners.filter(owner => !attempted.has(owner)),
      ...owners.filter(owner => attempted.has(owner) && !done.has(owner)),
    ].slice(0, 40));
    h.deps.startScan = vi.fn(async owner => { attempted.add(owner); return true; });
    h.deps.markScanned = vi.fn(async owner => { done.add(owner); });
    h.deps.owned = vi.fn(async owner => {
      if (owner === failing) throw new Error('mock account read unavailable');
      return portfolio(owner);
    });
    const first = await runEventDigest(h.deps);
    expect(first).toMatchObject({ scanned: 39, accepted: 78, unavailable: 1 });
    h.advance(now + 10 * 60_000);
    const second = await runEventDigest(h.deps);
    expect(second).toMatchObject({ scanned: 2, accepted: 4, unavailable: 1 });
    expect(done.has(owners[41])).toBe(true);
    expect(h.deliveries.filter(record => record.owner === owners[4])).toHaveLength(2);
  });

  it('admits the database priority cohort in order while keeping the eight-worker limit', async () => {
    const h = harness();
    const owners = Array.from({ length: 16 }, (_, i) => `E${i.toString(16).padStart(32, '0')}`).reverse();
    const started: string[] = [];
    let release!: () => void;
    let firstWave!: () => void;
    const occupied = new Promise<void>(resolve => { release = resolve; });
    const admitted = new Promise<void>(resolve => { firstWave = resolve; });
    h.deps.due = async () => owners;
    h.deps.startScan = vi.fn(async owner => {
      started.push(owner);
      if (started.length === 8) firstWave();
      await occupied;
      return true;
    });
    const run = runEventDigest(h.deps);
    try {
      await admitted;
      expect(started).toEqual(owners.slice(0, 8));
    } finally { release(); await run; }
    expect(started).toEqual(owners);
    await expect(run).resolves.toMatchObject({ scanned: 16, accepted: 32 });
  });

  it('keeps admitting later accounts while one account lookup is still pending', async () => {
    const h = harness();
    const owners = Array.from({ length: 16 }, (_, i) => `E${i.toString(16).padStart(32, '0')}`);
    h.deps.due = async () => owners;
    const deferred = () => {
      let resolve!: () => void;
      const promise = new Promise<void>(done => { resolve = done; });
      return { promise, resolve };
    };
    const slow = deferred(), tail = deferred();
    h.deps.owned = vi.fn(async owner => {
      if (owner === owners[0]) await slow.promise;
      if (owner === owners[15]) tail.resolve();
      return portfolio(owner);
    });
    const run = runEventDigest(h.deps);
    try {
      await tail.promise;
      expect(h.deliveries.filter(record => record.owner === owners[0])).toHaveLength(0);
    } finally { slow.resolve(); }
    await expect(run).resolves.toMatchObject({ scanned: 16, accepted: 32 });
  });

  it('leaves Web Push partial deliveries alone and retries LINE with the same ID and body', async () => {
    const h = harness();
    const attempts: { channel: Channel; id: string; body: string }[] = [];
    h.send.mockImplementation(async (_owner, channel, id, message) => {
      attempts.push({ channel, id, body: message.body });
      return channel === 'web' ? 'partial' : attempts.filter(a => a.channel === 'line').length === 1 ? 'ambiguous' : 'accepted';
    });
    expect(await runEventDigest(h.deps)).toMatchObject({ partial: 1, deferred: 1 });
    expect(await runEventDigest(h.deps)).toMatchObject({ accepted: 1 });
    await runEventDigest(h.deps);
    expect(attempts.filter(x => x.channel === 'web')).toHaveLength(1);
    const [first, retry] = attempts.filter(x => x.channel === 'line');
    expect(first).toEqual(retry);
  });

  it('leaves a rejected channel unscanned; next tick retries just that channel', async () => {
    const h = harness();
    h.deps.canSend = vi.fn().mockRejectedValueOnce(new Error('lookup')).mockResolvedValue(true);
    expect(await runEventDigest(h.deps)).toMatchObject({ scanned: 0, unavailable: 1, accepted: 1 });
    expect(h.deps.markScanned).not.toHaveBeenCalled();
    h.advance(now + 60_000);
    expect(await runEventDigest(h.deps)).toMatchObject({ scanned: 1, accepted: 1 });
    expect(h.deliveries.map(d => d.channel).sort()).toEqual(['line','web']);
  });

  it.each(['cancelled','no-target','failed','unknown'] as const)('a %s delivery does not suppress tomorrow’s reminder', async status => {
    const h = harness();
    h.send.mockResolvedValueOnce(status).mockResolvedValueOnce('partial');
    await runEventDigest(h.deps);
    h.advance(now + 86_400_000);
    expect(await runEventDigest(h.deps)).toMatchObject({ accepted: 1 });
    expect(h.send).toHaveBeenCalledTimes(3);
  });

  it('treats an authorization read error before sending as retryable even for web', async () => {
    const h = harness();
    h.deps.allowed = vi.fn().mockResolvedValueOnce(true).mockRejectedValueOnce(new Error('database')).mockResolvedValue(true);
    expect(await runEventDigest(h.deps)).toMatchObject({ deferred: 1, accepted: 1 });
    expect(h.send).toHaveBeenCalledTimes(1);
    h.advance(now + 60_000);
    expect(await runEventDigest(h.deps)).toMatchObject({ accepted: 1 });
  });

  it('never leaves a retryable row beyond the final Taipei 20:59 tick', async () => {
    const h = harness();
    h.advance(now + 54 * 60_000);
    h.send.mockResolvedValue('retryable');
    expect(await runEventDigest(h.deps)).toMatchObject({ deferred: 0, unavailable: 2 });
    expect([...h.claims.values()].map(d => d.status)).toEqual(['failed','failed']);
  });

  it('requires the dedicated scheduler secret, with no default or alternate credential', async () => {
    const secret = 'test scoped token only ' + 'x'.repeat(32);
    await expect(requireDigestTrigger(secret, secret)).resolves.toBeUndefined();
    await expect(requireDigestTrigger(secret, undefined)).rejects.toThrow('Unauthorized');
    await expect(requireDigestTrigger('different credential', secret)).rejects.toThrow('Unauthorized');
  });

  it('distinguishes preflight failure from a LINE transport with a possibly accepted POST', async () => {
    const db = { from: () => { throw new Error('recipient lookup failed'); } };
    const f = vi.fn<typeof fetch>().mockRejectedValueOnce(new Error('timeout'))
      .mockResolvedValueOnce(new Response(null, { status: 503 }));
    const msg = { title: 'test', body: 'test', url: 'https://example.test' };
    const id = '00000000-0000-4000-8000-000000000001';
    expect(await sendLinePushResult(db,v,msg,'fake',f,id)).toBe('retryable');
    expect(f).not.toHaveBeenCalled();
    expect(await sendLinePushResult(db,u,msg,'fake',f,id)).toBe('ambiguous');
    expect(await sendLinePushResult(db,u,msg,'fake',f,id)).toBe('ambiguous');
    expect(f.mock.calls.map(([,init]) => (init?.headers as Record<string,string>)['X-Line-Retry-Key'])).toEqual([id,id]);
  });

  it('treats LINE 409 as accepted only with the retry-key receipt', async () => {
    const token = 'synthetic fixture token';
    const message = { title: 'fixture', body: 'fixture', url: 'https://example.test' };
    const retryKey = '00000000-0000-4000-8000-000000000001';
    const request = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(null, { status: 409, headers: { 'x-line-accepted-request-id': 'accepted' } }))
      .mockResolvedValueOnce(new Response(null, { status: 409 }))
      .mockResolvedValueOnce(new Response(null, { status: 429 }));
    const db = { from: () => { throw new Error('already a LINE account'); } };
    await expect(sendLinePushResult(db, u, message, token, request, retryKey)).resolves.toBe('accepted');
    await expect(sendLinePushResult(db, u, message, token, request, retryKey)).resolves.toBe('failed');
    await expect(sendLinePushResult(db, u, message, token, request, retryKey)).resolves.toBe('failed');
    expect(request.mock.calls[0]?.[1]?.headers).toMatchObject({ 'X-Line-Retry-Key': retryKey });
  });
});
