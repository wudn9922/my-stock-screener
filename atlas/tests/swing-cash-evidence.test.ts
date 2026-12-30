import { describe, expect, it } from 'vitest';
import { cashAt, cashOrigins, cashTimeline, priceFactor, type CashBook } from '../src/holdings/swingCashEvidence';

const venue = 'TWSE' as const, source = cashOrigins[venue], sym = '2330.TW';
const prev = '2026-12-29', d = '2026-12-30';
const knownAt = d + 'T00:35:00Z', known = Date.parse(knownAt);
const base = { venue, source, cleared: [], announced: [], events: [], session: prev, knownAt: prev + 'T00:35:00Z' };
const row = { ...base, session: d, knownAt, events: [{ symbol: sym, kind:'cash', source, currency: 'TWD', before_session: prev, decisionFactor:'0.95' }] };
const book: CashBook = { version: 1, scope: 'positive-evidence-only', through: d,
  sessions: { [prev]: [{ ...base, announced: [[d, sym]] }], [d]: [row] } };

describe('official cash certificates have a knowledge time, effective day, source and issuer', () => {
  it('matches the server, preserves a positive through a source refusal and never borrows another ticker', () => {
    const timeline = cashTimeline(book, sym);
    expect(cashAt(timeline, prev, known)).toEqual([]);
    expect(cashAt(timeline, d, known - 1).map(x => x.factor)).toEqual([null]);
    expect(priceFactor(cashAt(timeline, d, known), prev)).toBe(0.95);
    expect(priceFactor(cashAt(timeline, d, known), d)).toBe(1);
    expect(cashTimeline(book, '2317.TW')).toEqual([]);
    const partial = { ...book, sessions: { ...book.sessions, [d]: [] } };
    expect(cashAt(cashTimeline(partial, sym), d, known)[0]?.factor).toBeNull();
  });
  it('uses confirmed withdrawal, not missing source; never uses an ambiguous same-time change', () => {
    const cancelled = { ...book, sessions: { ...book.sessions, [d]: [{ ...row, events: [], cleared: [sym] }] } };
    expect(cashAt(cashTimeline(cancelled, sym), d, known)[0]?.factor).toBe(1);
    const clash = { ...book, sessions: { ...book.sessions, [d]: [row, { ...row, events:[{ ...row.events[0]!, decisionFactor:'0.91' }] }] } };
    expect(cashAt(cashTimeline(clash, sym), d, known)[0]?.factor).toBeNull();
  });
});
