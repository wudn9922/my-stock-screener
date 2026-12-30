import { TickMarkType, type DeepPartial, type ChartOptions, type Time, type TimeFormatterFn } from 'lightweight-charts';
import type { MarketProfile } from '../market-data/MarketProfile';
import type { Timeframe } from '../market-data/MarketDataProvider';

function asDate(time: Time): Date {
  if (typeof time === 'number') return new Date(time * 1000);
  if (typeof time === 'string') return new Date(`${time}T00:00:00Z`);
  return new Date(Date.UTC(time.year, time.month - 1, time.day));
}

const taipeiDate = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit',
});
const taipeiClock = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Taipei', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

/** Explicit formatting instead of allowing browser locale to choose the order. */
export function taipeiChartLabel(time: Time, timeframe: Timeframe): string {
  const date = asDate(time);
  const parts = taipeiDate.formatToParts(date);
  const get = (type: Intl.DateTimeFormatPartTypes) => parts.find(part => part.type === type)?.value ?? '';
  const day = get('year') + '/' + get('month') + '/' + get('day');
  return ['1D', '1W', '1M'].includes(timeframe) ? day : day + ' ' + taipeiClock.format(date);
}

type IndexMonthStart = 'month' | 'year';
const utcDay = (date: Date) => Math.floor(date.getTime() / 86_400_000);

/** Upstream bars are chronological daily UTC buckets. Use an observed change
 * of month, not the day of the month or a weekday assumption: weekends and
 * exchange holidays can move the first real candle past the first calendar day.
 * A truncated first month does not, by itself, prove a boundary. */
export function indexMonthStarts(bars: readonly { time: number; noTrade?: boolean }[]): ReadonlyMap<number, IndexMonthStart> {
  const starts = new Map<number, IndexMonthStart>();
  let previous: Date | undefined;
  for (const bar of bars) {
    if (bar.noTrade) continue;
    const date = new Date(bar.time * 1000);
    if (previous && date.getUTCFullYear() !== previous.getUTCFullYear()) starts.set(utcDay(date), 'year');
    else if (previous && date.getUTCMonth() !== previous.getUTCMonth()) starts.set(utcDay(date), 'month');
    previous = date;
  }
  return starts;
}

// A native day tick can land on the first trading session of a new month.
// Keep ordinary intra-month ticks unambiguous, and give the year priority.
export function marketIndexTick(time: Time, type: TickMarkType, starts?: ReadonlyMap<number, IndexMonthStart>): string | null {
  const date = asDate(time);
  const month = date.getUTCMonth() + 1;
  const boundary = starts?.get(utcDay(date));
  if (type === TickMarkType.Year || boundary === 'year') return String(date.getUTCFullYear());
  if (type === TickMarkType.Month || boundary === 'month') return `${month}月`;
  if (type === TickMarkType.DayOfMonth) return `${month}/${date.getUTCDate()}`;
  return null;
}

// Show intraday instants in the same explicitly labelled time zone as the source
// readout. Higher timeframes must keep their original calendar anchors.
export function chartTimeZone(market: MarketProfile, timeframe: Timeframe) {
  return ['1D', '1W', '1M'].includes(timeframe) && market.market !== 'TW' ? 'UTC' : 'Asia/Taipei';
}

export function marketTimeFormatter(market: MarketProfile, timeframe: Timeframe): TimeFormatterFn<Time> {
  if (market.market === 'TW') return time => taipeiChartLabel(time, timeframe);
  // Higher-period candles outside Taiwan already carry canonical UTC day buckets;
  // translate the display order, not the day of the actual candle.
  if (chartTimeZone(market, timeframe) === 'UTC') {
    return time => asDate(time).toISOString().slice(0, 10).replaceAll('-', '/');
  }
  const full = new Intl.DateTimeFormat('zh-TW', {
    timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  return time => full.format(asDate(time)) + ' 台北';
}

export function marketTimeOptions(market: MarketProfile, timeframe: Timeframe,
  fit: (time: Time, label: string) => string = (_time, label) => label): DeepPartial<ChartOptions> {
  const timeZone = chartTimeZone(market, timeframe);
  const intraday = !['1D', '1W', '1M'].includes(timeframe);
  const formats = [
    new Intl.DateTimeFormat('en-US', { timeZone, year: 'numeric' }),
    new Intl.DateTimeFormat('zh-TW', { timeZone, month: 'short' }),
    new Intl.DateTimeFormat('en-US', { timeZone, ...(intraday || timeframe === '1D' ? { month: 'numeric' } : {}), day: 'numeric' }),
    new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }),
    new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }),
  ];
  return {
    localization: {
      locale: market.market === 'TW' ? 'zh-TW' : 'en-US',
      timeFormatter: marketTimeFormatter(market, timeframe),
    },
    timeScale: {
      timeVisible: intraday,
      tickMarkFormatter: (time: Time, type: TickMarkType) => fit(time, formats[type].format(asDate(time))),
    },
  };
}
