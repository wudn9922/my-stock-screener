import {
  sessionDate,
  getMarketProfile,
  type Bar,
  type BarResult,
} from "../market-data/MarketDataProvider";
import archiveInstruments from '../../../config/kline-archive-instruments.json';
import { TAIWAN_SYMBOL_REGEX } from '../market-data/MarketProfile';
import type { Universe } from '../report/universe';

// A plain US ticker or a Yahoo class-share ticker (e.g. BRK-B), not foreign exchange suffixes,
// FX/crypto pairs, or arbitrary caret indices which the generic chart profile would classify as US.
const US_COMPARISON_TICKER = /^[A-Z][A-Z0-9]{0,11}(?:-[A-Z])?$/;
const US_ARCHIVED_ETFS = new Set(archiveInstruments.majorUsEtfs);

function stockMarket(symbol: string) {
  if (TAIWAN_SYMBOL_REGEX.test(symbol)) return 'TW';
  if (US_COMPARISON_TICKER.test(symbol)) return 'US';
  return null;
}

export function supportsCustomComparison(symbol: string) {
  return stockMarket(symbol.trim().toUpperCase()) !== null;
}

/** Resolve only explicit equity symbols, without any directory or quote searches while typing. */
export function customComparisonSymbol(input: string, current: string): { symbol: string; error?: never } | { symbol: null; error: string } {
  const symbol = input.trim().toUpperCase();
  const own = current.trim().toUpperCase();
  if (!symbol) return { symbol: null, error: '請輸入要比較的股票代號。' };
  if (symbol === own) return { symbol: null, error: '請輸入另一檔股票，不可和目前股票相同。' };
  const market = stockMarket(symbol);
  if (market === null)
    return { symbol: null, error: '請輸入有效的台股或美股代號，例如 2317.TW、6488.TWO、NVDA。' };
  if (market !== stockMarket(own)) return { symbol: null, error: '只能比較同市場、同幣別的股票。' };
  return { symbol };
}

/** Explicit TW suffixes are verified by the provider; US needs a known listing to rule out guessed profiles. */
export function hasPublishedComparisonListing(current: string, benchmark: string, universe?: Universe) {
  const market = stockMarket(current);
  if (!market || market !== stockMarket(benchmark)) return false;
  if (market === 'TW') return true;
  const items = universe?.markets.US?.items;
  const listed = (symbol: string) => US_ARCHIVED_ETFS.has(symbol) || !!items?.some(row => row.symbol === symbol);
  return listed(current) && listed(benchmark);
}

/** Refuse missing or conflicting provider metadata; chart's default US profile is not proof. */
export function hasComparableMarkets(current: string, stock: BarResult, benchmark: BarResult) {
  const expected = getMarketProfile(current);
  const matches = (actual: NonNullable<BarResult['market']>) =>
    actual.market === expected.market && actual.currency === expected.currency && actual.timezone === expected.timezone;
  return [stock, benchmark].every(result =>
    result.market && matches(result.market) && (!result.quote?.market || matches(result.quote.market)));
}

/** The published whole-market 3-month rank, never a rank inferred from two price series. */
export function stockRs(universe: Universe, symbol: string) {
  const overlay = universe.nightlyRs;
  const tw = getMarketProfile(symbol).market === 'TW';
  const market = universe?.markets[tw ? 'TW' : 'US'];
  const currentRank = overlay?.rs.ranks[symbol.toUpperCase()];
  if (tw && overlay && currentRank != null && (market?.asOf ?? '') < overlay.asOf)
    return { rank: currentRank, date: overlay.asOf, benchmark: overlay.rs.benchmark, stale: false };
  if (!market || market.scope !== 'full') return null;
  const item = market.items.find(row => row.symbol === symbol.toUpperCase());
  const rank = item?.metrics?.rsRank;
  if (!item || rank == null || !Number.isFinite(rank) || rank < 1 || rank > 99 || !item.asOf) return null;
  return { rank, date: item.asOf, benchmark: market.benchmark, stale: item.asOf !== market.asOf };
}

/** Align actual session dates; never forward-fill a suspended stock or pair by array position. */
export function relativeStrength(
  stock: readonly Bar[],
  benchmark: readonly Bar[],
  symbol: string,
  benchmarkSymbol: string,
  sessions: number,
) {
  const byDay = (bars: readonly Bar[], ticker: string) => {
    const profile = getMarketProfile(ticker);
    return new Map(
      bars
        .filter(
          (bar) =>
            Number.isFinite(bar.time) &&
            Number.isFinite(bar.close) &&
            bar.close > 0,
        )
        .map((bar) => [sessionDate(bar.time, profile), bar.close]),
    );
  };
  const own = byDay(stock, symbol),
    bench = byDay(benchmark, benchmarkSymbol);
  const dates = [...own.keys()]
    .filter((day) => bench.has(day))
    .sort()
    .slice(-(Math.max(1, sessions) + 1));
  if (dates.length < 2) return null;
  const start = dates[0];
  const points = dates.map((time) => ({
    time,
    stock: (own.get(time)! / own.get(start)! - 1) * 100,
    benchmark: (bench.get(time)! / bench.get(start)! - 1) * 100,
  }));
  const last = points.at(-1)!;
  return {
    start,
    end: last.time,
    sessions: dates.length - 1,
    points,
    stockReturn: last.stock,
    benchmarkReturn: last.benchmark,
    excess: last.stock - last.benchmark,
  };
}
