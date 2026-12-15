import type { BarResult } from '../market-data/MarketDataProvider';
import { calendarDate, getMarketProfile } from '../market-data/MarketProfile';
import type { VolumeFeature, VolumeResearch } from '../report/research';

const price = (x: number | null | undefined): x is number => x != null && Number.isFinite(x) && x > 0;
const priceMatch = (a: number, b: number) => Math.abs(a - b) < .005;

/** A completed archive is authoritative; a current unverified daily candle is not. */
export function isCompleteResearchDay(result: BarResult, symbol: string, day: string, close: number) {
  const profile = getMarketProfile(symbol);
  const last = result.bars.at(-1);
  if (!last || result.dataState === 'simulated' || calendarDate(last.time, profile) !== day || last.noTrade) return false;
  if (result.archive?.lastDate === day && result.archive.status === 'archive') return true;
  const quote = result.quote;
  const at = quote?.asOf;
  if (!quote || quote.symbol !== symbol || !at || at < close || at > close + 900 ||
      !price(quote.price) || !priceMatch(quote.price, last.close) || !result.asOf || result.asOf < at) return false;
  return (quote.dataState === 'live' && at === close) || quote.regularSessionPrint?.asOf === at;
}

/** Use the published causal window; don't rewrite archive observations or label a quote as official turnover. */
export function extendVolumeWithSettledDay(data: VolumeResearch, daily: BarResult, previousTradingDate: string): VolumeResearch {
  if (getMarketProfile(data.symbol).market !== data.market || data.latest.date !== previousTradingDate || !data.latest.valid || !price(data.latest.close)) return data;
  const [prior, last] = daily.bars.slice(-2);
  const profile = getMarketProfile(data.symbol);
  if (!last || !prior || !price(prior.close) || !priceMatch(prior.close, data.latest.close) ||
      !price(data.latest.volume) || Math.abs(prior.volume / data.latest.volume - 1) > 0.01 ||
      calendarDate(prior.time, profile) !== previousTradingDate || last.noTrade || last.volumeUnknown ||
      !price(last.volume) || daily.missingVolumeAt?.includes(last.time) ||
      ![last.open, last.high, last.low, last.close].every(price) || last.low > Math.min(last.open, last.close) ||
      last.high < Math.max(last.open, last.close)) return data;
  const date = calendarDate(last.time, profile);
  const ret = (last.close / prior.close - 1) * 100;
  if (date <= previousTradingDate || Math.abs(ret) > 40) return data;
  const previous = data.features.slice(-20);
  const base = previous.length === 20 && previous.every(row => row.valid && price(row.volume))
    ? previous.reduce((sum, row) => sum + row.volume!, 0) / 20 : null;
  const latest: VolumeFeature = {
    date, close: last.close, volume: last.volume, valid: true, returnPct: ret, priorAvg20: base,
    rvol: base ? last.volume / base : null, amount: last.close * last.volume,
    amountBasis: 'close-times-volume-proxy', rangePct: (last.high - last.low) / prior.close * 100,
    missingReason: null,
  };
  return { ...data, latest, features: [...previous, latest] };
}
