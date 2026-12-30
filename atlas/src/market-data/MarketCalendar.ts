import { MarketCalendarStore as CalendarStore, type MarketCalendarOptions } from '../../../supabase/functions/_shared/marketCalendar';
import { reportUrl } from '../report/loadReport';

export * from '../../../supabase/functions/_shared/marketCalendar';

/** The shared store, reading this site's own published calendar unless told otherwise. */
export class MarketCalendarStore extends CalendarStore {
  constructor(options: Partial<MarketCalendarOptions> = {}) {
    super({ ...options, url: options.url ?? (() => new URL('market-calendar.json', reportUrl()).href) });
  }
}

export const marketCalendar = new MarketCalendarStore();
