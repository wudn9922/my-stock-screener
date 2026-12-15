import { TickMarkType, type DeepPartial, type ChartOptions, type Time } from 'lightweight-charts';
import type { MarketProfile } from '../market-data/MarketProfile';
import type { Timeframe } from '../market-data/MarketDataProvider';

function asDate(time: Time): Date {
  if (typeof time === 'number') return new Date(time * 1000);
  if (typeof time === 'string') return new Date(`${time}T00:00:00Z`);
  return new Date(Date.UTC(time.year, time.month - 1, time.day));
}

// Market cards store TW/US daily bars on UTC calendar dates. Keep day ticks
// unambiguous when the chart selects one instead of a nearby month boundary.
export function marketIndexTick(time: Time, type: TickMarkType): string | null {
  const date = asDate(time);
  const month = date.getUTCMonth() + 1;
  if (type === TickMarkType.Month) return `${month}月`;
  if (type === TickMarkType.DayOfMonth) return `${month}/${date.getUTCDate()}`;
  return null;
}

// Show intraday instants in the same explicitly labelled time zone as the source
// readout. Higher timeframes must keep their original calendar anchors.
export function chartTimeZone(market: MarketProfile, timeframe: Timeframe) {
  return ['1D', '1W', '1M'].includes(timeframe) && market.market !== 'TW' ? 'UTC' : 'Asia/Taipei';
}

export function marketTimeOptions(market: MarketProfile, timeframe: Timeframe) {
  const timeZone = chartTimeZone(market, timeframe);
  const intraday = !['1D', '1W', '1M'].includes(timeframe);
  const full = new Intl.DateTimeFormat('zh-TW', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
    ...(intraday ? { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' } as const : {}),
  });
  const formats = [
    new Intl.DateTimeFormat('en-US', { timeZone, year: 'numeric' }),
    new Intl.DateTimeFormat('zh-TW', { timeZone, month: 'short' }),
    new Intl.DateTimeFormat('en-US', { timeZone, ...(intraday ? { month: 'numeric' } : {}), day: 'numeric' }),
    new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
    new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }),
  ];
  return {
    localization: { timeFormatter: (time: Time) => full.format(asDate(time)).replace(/\s+/g, ' ') + (intraday ? ' 台北' : '') },
    timeScale: {
      timeVisible: intraday,
      tickMarkMaxCharacterLength: intraday && market.market === 'US' ? 11 : 8,
      tickMarkFormatter: (time: Time, type: TickMarkType, _locale?: string) => {
        const date = asDate(time);
        const label = formats[type].format(date);
        // The chart lays out major ticks on UTC dates. Keep midnight on US
        // intraday charts unambiguous without shifting real trade timestamps.
        if (intraday && market.market === 'US' && type === TickMarkType.Time && /^0[0-5]:/.test(label)) {
          return `${formats[TickMarkType.DayOfMonth].format(date)} ${label}`;
        }
        return label;
      },
    },
  } satisfies DeepPartial<ChartOptions>;
}
