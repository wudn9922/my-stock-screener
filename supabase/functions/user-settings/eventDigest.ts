/** Scope an account opt-in to a bounded, three-calendar-day digest of public events. */
import { ACCOUNT_KEY_PATTERN } from '../_shared/accountKeys.ts';
import { ATLAS_ORIGIN, ATLAS_PATH, sendToUser, WebPushError, type PushDeps, type PushMessage } from './webPush.ts';

const FILE = `${ATLAS_ORIGIN}/my-stock-screener/report/upcoming-events.json`;
const MAX_REPORT_BYTES = 2_000_000;
const DAY = 86_400_000;
const SOURCE_WARN_AGE = 36 * 60 * 60_000;
const DELIVERY_LEASE_AGE = 2 * 60_000;
export const DIGEST_BATCH = 40;
const MAX_EVENTS_PER_OWNER = 6000;
const TAIWAN = /^\d{4,6}[A-Z]?\.TW(?:O)?$/;
const US_EQUITY = /^[A-Z][A-Z0-9.-]{0,19}$/;
const NON_EQUITY_PAIR = /-(?:USD|USDT|USDC|EUR|JPY|TWD|BTC|ETH)$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const LABELS = {
  earnings: '財報', 'stock-dividend': '除權', 'cash-dividend': '除息',
  notice: '注意股', 'disposal-start': '處置開始',
} as const;
type Kind = keyof typeof LABELS;
type Market = 'TW' | 'US';
export type Channel = 'web' | 'line';
export type Result = 'accepted' | 'partial' | 'no-target' | 'unknown' | 'failed' | 'retryable' | 'cancelled';
type DeliveryStatus = Result | 'reserved' | 'sending';
type Row = Record<string, unknown>;
export type DigestEvent = { market: Market; symbol: string; kind: Kind; date: string; key: string };
export type Delivery = {
  id: string; channel: Channel; body: string; status: DeliveryStatus; attempts: number;
  started_at?: string | null; retry_at?: string | null;
};
export type DigestDeps = {
  now: () => number;
  due: (day: string) => Promise<string[]>;
  startScan: (owner: string, day: string) => Promise<boolean>;
  expire: () => Promise<void>;
  allowed: (owner: string) => Promise<boolean>;
  owned: (owner: string) => Promise<{ holdings: unknown[]; watchlists: unknown[] }>;
  canSend: (owner: string, channel: Channel) => Promise<boolean>;
  receipts: (owner: string, events: string[]) => Promise<{ channel: Channel; event_key: string }[]>;
  deliveries: (owner: string, day: string) => Promise<Delivery[]>;
  reserve: (owner: string, day: string, channel: Channel, keys: string[], body: string) => Promise<string | null>;
  claim: (owner: string, id: string) => Promise<number | null>;
  finish: (owner: string, id: string, attempt: number, status: Result, at: number, lineUncertain: boolean) => Promise<void>;
  markScanned: (owner: string, day: string) => Promise<void>;
  report: () => Promise<unknown>;
  send: (owner: string, channel: Channel, id: string, message: PushMessage, attempt: number) => Promise<Result | 'ambiguous'>;
};

const taipei = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Taipei',
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const obj = (value: unknown): Row | null => value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Row : null;
const signedDate = (s: unknown): s is string => {
  if (typeof s !== 'string' || !DATE.test(s)) return false;
  const t = Date.parse(s);
  return Number.isFinite(t) && new Date(t).toISOString().slice(0, 10) === s;
};
const marketDatePlus = (iso: string, days: number) => new Date(Date.parse(iso) + days * DAY).toISOString().slice(0, 10);
const marketOf = (s: unknown): Market | null => {
  if (typeof s !== 'string') return null;
  if (TAIWAN.test(s)) return 'TW';
  return US_EQUITY.test(s) && !/\.TW(?:O)?$/.test(s) && !NON_EQUITY_PAIR.test(s) ? 'US' : null;
};
const symbolKey = (s: string, market: Market) => `${market}/${s}`;

export async function requireDigestTrigger(presented: string | null, secret: string | undefined) {
  if (!secret || secret.length < 32 || !presented || presented.length > 512)
    throw new WebPushError(401, 'Unauthorized', 'unauthorized');
  const encoder = new TextEncoder();
  const [a, b] = await Promise.all([presented, secret].map(value => crypto.subtle.digest('SHA-256', encoder.encode(value))));
  const lhs = new Uint8Array(a), rhs = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < lhs.length; i++) diff |= lhs[i] ^ rhs[i];
  if (diff) throw new WebPushError(401, 'Unauthorized', 'unauthorized');
}

export async function fetchDigestReport(fetcher: typeof fetch) {
  let response: Response;
  try {
    response = await fetcher(FILE, { redirect: 'error', cache: 'no-store', signal: AbortSignal.timeout(12000) });
  } catch {
    // Match HTTP failures without exposing raw DNS, timeout or redirect details.
    throw new WebPushError(503, '事件資料暫無法讀取。', 'event_source');
  }
  if (!response.ok || !response.body) throw new WebPushError(503, '事件資料暫無法讀取。', 'event_source');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', { fatal: true });
  let text = '', size = 0;
  try {
    for (;;) {
      const part = await reader.read();
      if (part.done) break;
      size += part.value.length;
      if (size > MAX_REPORT_BYTES) throw new Error('size');
      text += decoder.decode(part.value, { stream: true });
    }
    return JSON.parse(text + decoder.decode());
  } catch {
    await reader.cancel().catch(() => undefined);
    throw new WebPushError(503, '事件資料格式不一致。', 'event_source');
  } finally { reader.releaseLock(); }
}

const reportTimestamp = (raw: unknown) => {
  const stamp = obj(raw)?.generatedAt;
  return typeof stamp === 'string' ? Date.parse(stamp) : NaN;
};

export function digestEvents(raw: unknown, start: string, now: number): DigestEvent[] {
  const doc = obj(raw), rows = doc?.events;
  const generated = reportTimestamp(raw);
  if (doc?.version !== 1 || !Array.isArray(rows) || rows.length > 30_000
      || !Number.isFinite(generated) || now - generated > 4 * DAY || generated - now > 300_000)
    throw new WebPushError(503, '事件資料尚未更新。', 'event_source');
  const end = marketDatePlus(start, 2), found = new Map<string, DigestEvent>();
  for (const value of rows) {
    const row = obj(value);
    if (!row || typeof row.kind !== 'string' || !Object.hasOwn(LABELS, row.kind)) continue;
    const { market, symbol, date } = row;
    if ((market !== 'TW' && market !== 'US') || typeof symbol !== 'string' || marketOf(symbol) !== market
        || !signedDate(date) || date < start || date > end) continue;
    const kind = row.kind as Kind;
    const key = `${symbolKey(symbol, market)}/${kind}/${date}`;
    found.set(key, { market, symbol, kind, date, key });
  }
  return [...found.values()].sort((a, b) => a.date.localeCompare(b.date) || a.key.localeCompare(b.key));
}

export function ownedKeys(owner: string, holdings: unknown[], watchlists: unknown[], today: string) {
  const keys = new Set<string>();
  const include = (market: unknown, value: unknown) => {
    if ((market === 'TW' || market === 'US') && typeof value === 'string' && marketOf(value) === market)
      keys.add(symbolKey(value, market));
  };
  for (const value of holdings) {
    const row = obj(value);
    if (row?.line_user_id === owner && (typeof row.quantity === 'number' || typeof row.quantity === 'string')
        && Number.isFinite(Number(row.quantity)) && Number(row.quantity) > 0) include(row.market, row.symbol);
  }
  for (const value of watchlists) {
    const row = obj(value), list = obj(row?.definition), cloud = obj(list?.cloud);
    if (row?.line_user_id !== owner || !list || (cloud && cloud.userId !== owner)) continue;
    if (list.kind === 'manual' && Array.isArray(list.symbols) && list.symbols.length <= 500) {
      for (const symbol of list.symbols) include(list.market, symbol);
    } else if (list.kind === 'rules') {
      const history = Array.isArray(list.history) && list.history.length <= 90 ? list.history : [];
      const snapshots = [...history, list.lastViewed].map(obj).filter(snapshot =>
        signedDate(snapshot?.date) && snapshot.date <= today && Array.isArray(snapshot.members) && snapshot.members.length <= 15_000);
      const latest = snapshots.sort((a, b) => String(b!.date).localeCompare(String(a!.date)))[0];
      if (latest) for (const member of latest.members as unknown[]) include(list.market, obj(member)?.symbol);
    }
  }
  return keys;
}

export function digestBody(events: DigestEvent[]) {
  let body = '';
  for (const [i, event] of events.entries()) {
    const item = `${event.date.slice(5)} ${event.symbol} ${LABELS[event.kind]}`;
    const line = body ? body + '\n' + item : item;
    const rest = `\n另有 ${events.length - i} 則，請開啟 Atlas 查看。`;
    if (line.length > 364) return body + rest;
    body = line;
  }
  return body;
}
const channels: Channel[] = ['web', 'line'];
const title = 'Atlas 持股／觀察清單事件';
const url = `${ATLAS_ORIGIN}${ATLAS_PATH}?page=watchlist`;

export async function sendDigestWeb(push: PushDeps, owner: string, message: PushMessage, beforePost?: () => Promise<void>): Promise<Result> {
  // sendToUser performs key setup and RPC lookups before the actual device POST.
  let started = false;
  const transport: PushDeps = { ...push, fetch: async (input, init) => { await beforePost?.(); started = true; return push.fetch(input, init); } };
  try {
    const sent = await sendToUser(transport, owner, message);
    if (!sent.devices && 'inboxStored' in sent && sent.inboxStored) return 'accepted';
    if (sent.sent) return sent.failed ? 'partial' : 'accepted';
    return sent.failed ? (started ? 'unknown' : 'retryable') : 'no-target';
  } catch { return started ? 'unknown' : 'retryable'; }
}

export async function runEventDigest(deps: DigestDeps) {
  const now = deps.now();
  const clock = Object.fromEntries(taipei.formatToParts(now).map(p => [p.type, p.value]));
  const day = `${clock.year}-${clock.month}-${clock.day}`;
  // All watchdog fields are aggregate only. No symbols, recipient keys or raw
  // transport payloads leave the scheduler handler.
  const result = { scanned: 0, accepted: 0, partial: 0, unavailable: 0, deferred: 0,
    source: 'not-checked' as 'not-checked' | 'current' | 'aged',
    agedDeliveries: 0, ambiguousDeliveries: 0 };
  if (clock.hour !== '20' || Number(clock.minute) < 5) return result;
  const owners = await deps.due(day);
  if (owners.length > DIGEST_BATCH || owners.some(owner => !ACCOUNT_KEY_PATTERN.test(owner))
      || new Set(owners).size !== owners.length) throw new WebPushError(503, '事件通知服務暫時無法使用。', 'event_state');
  const firstSlot = clock.minute === '05';
  if (firstSlot) await deps.expire();
  if (!owners.length && !firstSlot) return result;
  // Keep stale/invalid source a failed HTTP job, not a green run that silently
  // skipped notification. The Edge caller emits a sanitized source watchdog.
  const report = await deps.report();
  const events = digestEvents(report, day, now);
  result.source = now - reportTimestamp(report) >= SOURCE_WARN_AGE ? 'aged' : 'current';
  const deliver = async (owner: string, delivery: Delivery) => {
    const attempt = await deps.claim(owner, delivery.id);
    if (attempt === null) return;
    let outcome: Result | 'ambiguous';
    try {
      if (!(await deps.allowed(owner))) outcome = 'cancelled';
      else outcome = await deps.send(owner, delivery.channel, delivery.id, { title, body: delivery.body, url, tag: `atlas-events-${day}` }, attempt);
    } catch { outcome = 'retryable'; } // Store classifies ambiguity only at the actual transport boundary.
    const lineUncertain = delivery.channel === 'line' && outcome === 'ambiguous';
    if (outcome === 'ambiguous' || outcome === 'unknown') result.ambiguousDeliveries++;
    let status: Result = outcome === 'ambiguous' ? 'retryable' : outcome;
    const finished = deps.now();
    const nextTick = taipei.format((Math.floor(finished / 60_000) + 1) * 60_000);
    if (status === 'retryable' && (attempt >= 2 || !nextTick.startsWith(day + ' 20:'))) status = lineUncertain ? 'unknown' : 'failed';
    await deps.finish(owner, delivery.id, attempt, status, finished, lineUncertain);
    if (status === 'accepted') result.accepted++;
    else if (status === 'partial') result.partial++;
    else if (status === 'retryable') result.deferred++;
    else if (status !== 'cancelled' && status !== 'no-target') result.unavailable++;
  };
  const runOwner = async (owner: string) => {
    try {
      if (!(await deps.startScan(owner, day))) return;
      if (await deps.allowed(owner)) {
        const existing = await deps.deliveries(owner, day);
        result.agedDeliveries += existing.filter(row => {
          const stamp = row.status === 'sending' ? row.started_at : row.status === 'retryable' ? row.retry_at : null;
          const dueAt = typeof stamp === 'string' ? Date.parse(stamp) : NaN;
          return Number.isFinite(dueAt) && now - dueAt >= DELIVERY_LEASE_AGE;
        }).length;
        let candidates: DigestEvent[] = [];
        if (events.length && channels.some(channel => !existing.some(row => row.channel === channel))) {
          const mine = await deps.owned(owner);
          const keys = ownedKeys(owner, mine.holdings, mine.watchlists, day);
          candidates = events.filter(event => keys.has(symbolKey(event.symbol, event.market)));
        }
        const receipts = candidates.length ? await deps.receipts(owner, candidates.map(event => event.key)) : [];
        const results = await Promise.allSettled(channels.map(async channel => {
          const prior = existing.find(row => row.channel === channel);
          if (prior) {
            if (['reserved', 'retryable', 'sending'].includes(prior.status)) await deliver(owner, prior);
            return;
          }
          const used = new Set(receipts.filter(r => r.channel === channel).map(r => r.event_key));
          const unseen = candidates.filter(event => !used.has(event.key));
          if (!unseen.length || !(await deps.canSend(owner, channel))) return;
          const body = digestBody(unseen);
          // Message points at the entire event card even when the transport truncation budget summarizes the tail.
          if (unseen.length > MAX_EVENTS_PER_OWNER) throw new Error('event limit');
          const keys = unseen.map(event => event.key);
          const id = await deps.reserve(owner, day, channel, keys, body);
          if (id) await deliver(owner, { id, channel, body, attempts: 0, status: 'reserved' });
        }));
        const rejected = results.filter(item => item.status === 'rejected').length;
        if (rejected) { result.unavailable += rejected; return; }
      }
      await deps.markScanned(owner, day);
      result.scanned++;
    } catch { result.unavailable++; }
  };
  // Preserve Supabase's order: unvisited accounts take precedence over retries.
  // Reordering the bounded cohort would undo that priority under a deadline.
  const batch = owners;
  let next = 0;
  // Keep the same peak of eight active accounts; one slow lookup occupies only
  // its own worker and cannot block the other workers from taking the next batch item.
  await Promise.all(Array.from({ length: Math.min(batch.length, 8) }, async () => {
    while (next < batch.length) await runOwner(batch[next++]);
  }));
  return result;
}
