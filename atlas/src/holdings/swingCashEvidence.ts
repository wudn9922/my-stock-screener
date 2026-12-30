import { z } from 'zod';
import { reportUrl } from '../report/loadReport';

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const schema = z.object({
  version: z.literal(1), scope: z.literal('positive-evidence-only'), through: day,
  sessions: z.record(day, z.array(z.object({
    venue: z.enum(['TWSE', 'TPEX']), session: day, source: z.string(),
    knownAt: z.string().regex(/(?:Z|[+-]\d{2}:\d{2})$/).refine(v => Number.isFinite(Date.parse(v))),
    announced: z.array(z.tuple([day, z.string()])).default([]), cleared: z.array(z.string()).default([]),
    events: z.array(z.object({
      symbol: z.string(), source: z.string(), currency: z.string(), kind: z.string(),
      decisionFactor: z.string().nullable().optional(), before_session: day.optional(),
    })),
  }))),
});
export type CashBook = z.infer<typeof schema>;
export type CashObservation = { day: string; at: number; factor: number | null };
export type CashTimeline = readonly CashObservation[];
export const cashOrigins = { TWSE: 'data.gov.tw:89748+11873', TPEX: 'data.gov.tw:11634+11633' };
const issuers = new WeakMap<CashBook, Map<string, CashTimeline>>();

/** One market-wide read: no ticker, holdings, cost, account, cookies or referrer is sent. */
let value: CashBook | null = null, until = 0, pending: Promise<CashBook | null> | null = null;
export function loadSwingCash(now: number): Promise<CashBook | null> {
  if (pending) return pending;
  if (now < until) return Promise.resolve(value);
  until = now + 300_000;
  pending = (async () => {
    const url = new URL('cash-decision/tw-recent.json', reportUrl());
    const res = await fetch(url, { credentials: 'omit', referrerPolicy: 'no-referrer', cache: 'no-cache', signal: AbortSignal.timeout(2500) });
    if (res.ok) {
      const text = await res.text();
      if (text.length <= 8 * 1024 * 1024) {
        const doc = schema.safeParse(JSON.parse(text));
        if (doc.success && (!value || doc.data.through >= value.through)) value = doc.data;
      }
    }
    return value;
  })().catch(() => value).finally(() => { pending = null; });
  return pending;
}

export function cashTimeline(book: CashBook | null, symbol: string): CashTimeline {
  if (!book || !/^[0-9]{4,6}[A-Z]?\.(?:TW|TWO)$/.test(symbol)) return [];
  let map = issuers.get(book);
  if (!map) { map = new Map(); issuers.set(book, map); }
  const cached = map.get(symbol);
  if (cached) return cached;
  const venue = symbol.endsWith('.TWO') ? 'TPEX' : 'TWSE', src = cashOrigins[venue];
  const out: CashObservation[] = [];
  for (const [key, rows] of Object.entries(book.sessions)) for (const r of rows) {
    if (key !== r.session || r.venue !== venue || r.source !== src) continue;
    const at = Date.parse(r.knownAt);
    for (const [ex, sym] of r.announced) if (ex > key && sym === symbol) out.push({ day: ex, at, factor: null });
    const entries = r.events.filter(e => e.symbol === symbol);
    if (entries.length) {
      const e = entries[0]!, f = Number(e.decisionFactor);
      const good = entries.length === 1 && e.source === src && e.currency === 'TWD' && Number.isFinite(f)
        && (e.kind === 'rights_only' ? f === 1
          : (e.kind === 'cash' || e.kind === 'mixed') && !!e.before_session && e.before_session < key && f > 0 && f < 1);
      out.push({ day: key, at, factor: good ? f : null });
    } else if (r.cleared.includes(symbol)) out.push({ day: key, at, factor: 1 });
  }
  out.sort((a, b) => a.day.localeCompare(b.day) || a.at - b.at);
  map.set(symbol, out);
  return out;
}

/** Later confirmations may change later decisions, never earlier decisions. */
export function cashAt(rows: CashTimeline, asOf: string, at: number) {
  const seen = new Map<string, CashObservation>();
  for (const r of rows) if (r.day <= asOf && r.at <= at) {
    const prior = seen.get(r.day);
    if (!prior || r.at > prior.at) seen.set(r.day, r);
    else if (r.at === prior.at && r.factor !== prior.factor) seen.set(r.day, { ...r, factor: null });
  }
  return [...seen.values()];
}
export function priceFactor(view: CashTimeline, priceDay: string) {
  return view.reduce((f, r) => r.day > priceDay && r.factor !== null ? f * r.factor : f, 1);
}
