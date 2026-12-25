import type { CalendarSession, MarketCalendarStore } from './marketCalendar.ts';
import { getMarketProfile, marketDateTime, type MarketProfile } from './marketProfile.ts';

export type EstimatorMarket = MarketProfile['market'];
export type VolumeTradingCalendar = Pick<MarketCalendarStore, 'sessionForDate' | 'recentSessions'>;
type ByMarket<T> = Readonly<Partial<Record<EstimatorMarket, Readonly<Record<string, T>>>>>;

/** This evidence is market-wide, never the number of bars returned for a particular stock.
 * The caller certifies that a short session ENDED (not an incomplete intraday download).
 * knownAt, in Unix seconds, prevents an end-of-day diagnosis leaking into earlier predictions. */
export type MarketWideInterruption =
  | { kind: 'short_session'; observedSlots: number; knownAt: number }
  | { kind: 'suspension'; knownAt: number };
export interface SpecialDayOptions {
  /** Explicit null disables a recurring/one-off index rule. Cannot reopen an exchange or lengthen its session. */
  customSpecialDays?: ByMarket<string | null>;
  marketWideInterruptions?: ByMarket<MarketWideInterruption>;
  skipTwFuturesSettlement?: boolean;
  /** Informational only: not a special-day rule and never part of refDate/profile exclusion. */
  fomcDecisionDates?: ReadonlySet<string>;
}

export const STANDARD_SLOTS: Readonly<Record<EstimatorMarket, number>> = { TW: 54, US: 78 };
const LABELS: Readonly<Record<string, string>> = {
  US_HALF_DAY: '美股提早收盤（半日市）',
  US_QUADRUPLE_WITCHING: '美股四巫日',
  US_RUSSELL_RECONSTITUTION: 'Russell 指數重組',
  US_ABNORMAL_SHORT_SESSION: '美股全市場異常短盤',
  US_MARKET_SUSPENSION: '美股全市場暫停交易',
  TW_MSCI_REBALANCE: '台股 MSCI 指數調整日',
  TW_FTSE_REBALANCE: '台股富時指數調整日',
  TW_ABNORMAL_SHORT_SESSION: '台股全市場異常短盤',
  TW_MARKET_SUSPENSION: '台股全市場暫停交易',
  TW_FUTURES_SETTLEMENT: '台指期月結算',
};
export function specialDayLabel(reason: string): string { return Object.hasOwn(LABELS, reason) ? LABELS[reason] : reason; }

// Published 2026-09-01 for Friday's close; not a generic “last Friday of December” rule.
// https://www.lseg.com/en/media-centre/press-releases/ftse-russell/2026/ftse-russell-announces-december-2026-russell-us-indexes-reconstitution-schedule
const ANNOUNCED_DATES: ByMarket<string> = { US: { '2026-12-11': 'US_RUSSELL_RECONSTITUTION' } };
export type DayClassification =
  | { kind: 'closed' | 'unknown' | 'normal'; session: CalendarSession | null }
  | { kind: 'special'; reason: string; session: CalendarSession | null };

export class MarketSpecialDayCalendar {
  constructor(readonly schedule: VolumeTradingCalendar, readonly options: SpecialDayOptions = {}) {}

  infoBadge(market: EstimatorMarket, date: string): string | null {
    return market === 'US' && this.options.fomcDecisionDates?.has(date) ? 'FOMC 利率決議日' : null;
  }

  classify(market: EstimatorMarket, date: string, now: number, hasObservedSession = false): DayClassification {
    const session = this.schedule.sessionForDate(market, date);
    if (session === null) return { kind: 'closed', session: null };
    const utc = new Date(date + 'T12:00:00Z');
    if (Number.isNaN(utc.valueOf()) || utc.toISOString().slice(0, 10) !== date)
      return { kind: 'unknown', session: null };
    const special = (reason: string): DayClassification => ({ kind: 'special', reason, session: session ?? null });
    const standardSlots = STANDARD_SLOTS[market];
    const knownInterruption = this.options.marketWideInterruptions?.[market]?.[date];
    if (knownInterruption && Number.isSafeInteger(knownInterruption.knownAt) && knownInterruption.knownAt > 0
      && knownInterruption.knownAt <= now) {
      if (knownInterruption.kind === 'suspension') return special(market + '_MARKET_SUSPENSION');
      if (Number.isInteger(knownInterruption.observedSlots) && knownInterruption.observedSlots >= 0
        && knownInterruption.observedSlots < standardSlots * 0.8) return special(market + '_ABNORMAL_SHORT_SESSION');
    }
    if (!session && !hasObservedSession) return { kind: 'unknown', session: null };
    const seconds = session ? session.close - session.open : null;
    if (market === 'US' && session && seconds === 42 * 300 &&
      session.close === marketDateTime(date, 13 * 60, getMarketProfile())) return special('US_HALF_DAY');
    if (session?.earlyClose || (seconds !== null && seconds < standardSlots * 300 * 0.8))
      return special(market + '_ABNORMAL_SHORT_SESSION');

    const day = utc.getUTCDate(), month = utc.getUTCMonth() + 1, weekday = utc.getUTCDay();
    const thirdFriday = weekday === 5 && day >= 15 && day <= 21;
    const lastOfMonth = new Date(Date.UTC(utc.getUTCFullYear(), month, 0)).getUTCDate();
    if (market === 'US' && !session &&
      ((month === 7 && day === 3) || (month === 11 && weekday === 5 && day >= 23 && day <= 29) || (month === 12 && day === 24)))
      return special('US_HALF_DAY'); // Only for an observed trading day with no definitive exchange schedule.

    const overrides = this.options.customSpecialDays?.[market];
    if (overrides && Object.hasOwn(overrides, date)) {
      const override = overrides[date];
      if (override) return special(override);
      return session ? { kind: 'normal', session } : { kind: 'unknown', session: null };
    }
    const announced = ANNOUNCED_DATES[market]?.[date];
    if (announced) return special(announced);
    if (market === 'US') {
      if (thirdFriday && month % 3 === 0) return special('US_QUADRUPLE_WITCHING');
      if (month === 6 && weekday === 5 && day + 7 > lastOfMonth) return special('US_RUSSELL_RECONSTITUTION');
    } else {
      if (thirdFriday && month % 3 === 0) return special('TW_FTSE_REBALANCE');
      if (this.options.skipTwFuturesSettlement && weekday === 3 && day >= 15 && day <= 21)
        return special('TW_FUTURES_SETTLEMENT');
      if (month % 3 === 2) {
        // Last *exchange* session, not last weekday. Missing schedule after this day is not a holiday.
        let unknown = false, laterOpen = false;
        for (let next = day + 1; next <= lastOfMonth; next++) {
          const future = date.slice(0, 8) + String(next).padStart(2, '0');
          const s = this.schedule.sessionForDate(market, future);
          if (s) { laterOpen = true; break; }
          if (s === undefined) unknown = true;
        }
        if (!laterOpen && !unknown) return special('TW_MSCI_REBALANCE');
        if (!laterOpen) return { kind: 'unknown', session: session ?? null };
      }
    }
    // Without official coverage a previous date cannot be proved to be the previous trading day.
    return session ? { kind: 'normal', session } : { kind: 'unknown', session: null };
  }
}
