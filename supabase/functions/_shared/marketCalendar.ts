import { sessionDate, type MarketProfile } from './marketProfile.ts';

export interface CalendarSession { open: number; close: number; earlyClose: boolean }
export interface MarketCalendar {
  version: 1; generatedAt: string; validFrom: string; validTo: string;
  markets: Record<'TW' | 'US', CalendarPart> & Partial<Record<OptionalMarket, CalendarPart>>;
}
interface CalendarPart { timezone: string; sessions: Record<string, CalendarSession> }
const optionalMarkets = ['AU', 'JP', 'KR', 'HK'] as const;
type OptionalMarket = (typeof optionalMarkets)[number];
type CalendarMarket = 'TW' | 'US' | OptionalMarket;
const zones = { TW: 'Asia/Taipei', US: 'America/New_York', AU: 'Australia/Sydney',
  JP: 'Asia/Tokyo', KR: 'Asia/Seoul', HK: 'Asia/Hong_Kong' } as const;
function validDate(value: unknown): value is string {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
}

/** Invalid/incomplete calendars fail as a whole; they must not turn weekdays into holidays. */
export function parseMarketCalendar(value: unknown): MarketCalendar | null {
  const doc = value as Partial<MarketCalendar> | null;
  if (!doc || doc.version !== 1 || typeof doc.generatedAt !== 'string' || !Number.isFinite(Date.parse(doc.generatedAt))
    || !validDate(doc.validFrom) || !validDate(doc.validTo) || doc.validFrom > doc.validTo || !doc.markets) return null;
  const validPart = (market: CalendarMarket) => {
    const part = doc.markets?.[market];
    if (!part || part.timezone !== zones[market] || !part.sessions || typeof part.sessions !== 'object' || Array.isArray(part.sessions)) return false;
    const entries = Object.entries(part.sessions);
    if (!entries.length) return false;
    for (const [date, row] of entries) {
      if (!validDate(date) || date < doc.validFrom! || date > doc.validTo! || !row
        || !Number.isSafeInteger(row.open) || !Number.isSafeInteger(row.close) || row.open >= row.close
        || row.close - row.open > 86400 || typeof row.earlyClose !== 'boolean') return false;
      const profile = { timezone: zones[market] } as MarketProfile;
      try { if (sessionDate(row.open, profile) !== date || sessionDate(row.close, profile) !== date) return false; }
      catch { return false; }
    }
    return true;
  };
  if (!validPart('TW') || !validPart('US')) return null;
  // Validate independently: an older calendar may lack an overseas venue. Invalid
  // optional data means "unknown", never "holiday", and cannot disable the other markets.
  const markets = { ...doc.markets };
  for (const market of optionalMarkets) {
    if (markets[market] !== undefined && !validPart(market)) delete markets[market];
  }
  return { ...doc, markets } as MarketCalendar;
}

export interface MarketCalendarOptions { fetcher?: typeof fetch; url: string | (() => string); timeoutMs?: number }
/** Cache a successful read for the UTC day. Failures retry only on demand, after 1–15 minutes. */
export class MarketCalendarStore {
  private document: MarketCalendar | null = null;
  private day = '';
  private retryAfter = 0;
  private retryMinutes = 1;
  private loading: Promise<void> | null = null;
  constructor(private readonly options: MarketCalendarOptions) {}
  ensure(nowMs: number): Promise<void> {
    const day = new Date(nowMs).toISOString().slice(0, 10);
    if (day === this.day) {
      if (this.loading) return this.loading;
      if (this.document || nowMs < this.retryAfter) return Promise.resolve();
    } else {
      this.day = day;
      this.retryMinutes = 1;
    }
    this.loading = (async () => {
      let parsed: MarketCalendar | null = null;
      try {
        const { url } = this.options;
        const response = await (this.options.fetcher ?? fetch)(typeof url === 'string' ? url : url(),
          { cache: 'no-cache', signal: AbortSignal.timeout(this.options.timeoutMs ?? 2500) });
        if (response.ok) parsed = parseMarketCalendar(await response.json());
      } catch { /* Unavailable: keep using the existing weekday/hour fallback. */ }
      if (this.day !== day) return;
      this.document = parsed;
      if (!parsed) {
        this.retryAfter = nowMs + this.retryMinutes * 60_000;
        this.retryMinutes = Math.min(15, 2 * this.retryMinutes);
      }
    })().finally(() => { if (this.day === day) this.loading = null; });
    return this.loading;
  }
  /** Join an existing read without initiating another calendar request. */
  get pendingRead(): Promise<void> | null { return this.loading; }

  /** Last date covered by the validated exchange calendars, not a guessed session. */
  get validThrough(): string | undefined { return this.document?.validTo; }

  /** Calendar-date inclusive; unavailable calendars must not extend an alert's lifetime. */
  recentSessions(market: CalendarMarket, today: string, count: number, closed: ReadonlySet<string>): string[] {
    const doc = this.document;
    if (!doc || today < doc.validFrom || today > doc.validTo) return [];
    const part = doc.markets[market];
    return part ? Object.keys(part.sessions).filter(d => d <= today && !closed.has(d)).sort().slice(-count) : [];
  }
  /** undefined: unavailable/outside coverage (use old rules); null: known closed day. */
  session(profile: MarketProfile, nowMs: number): CalendarSession | null | undefined {
    if (!this.document) return undefined;
    return this.sessionForDate(profile.market, sessionDate(nowMs / 1000, profile));
  }
  /** Use a validated trading-date label, not midnight interpreted in the exchange timezone. */
  sessionForDate(market: CalendarMarket, date: string): CalendarSession | null | undefined {
    const doc = this.document;
    if (!doc || date < doc.validFrom || date > doc.validTo) return undefined;
    const schedule = doc.markets[market];
    return schedule ? schedule.sessions[date] ?? null : undefined;
  }
}

/** Undefined preserves the weekday/hour fallback; early closes have no post-close grace. */
export function calendarSessionOpen(store: MarketCalendarStore, profile: MarketProfile, nowMs: number, graceMinutes = 15): boolean | undefined {
  const session = store.session(profile, nowMs);
  if (session === undefined) return undefined;
  if (session === null) return false;
  return nowMs >= session.open * 1000 && nowMs < session.close * 1000 + (session.earlyClose ? 0 : graceMinutes * 60_000);
}
