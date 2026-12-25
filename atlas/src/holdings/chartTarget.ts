import { isIndexSymbol } from '../market-data/MarketProfile';
import { WORLD_ASSETS, worldAssetFor } from '../market-data/worldAssets';
import type { Holding, HoldingAccount } from './model';
import type { MexcCatalog } from './mexcCatalog';
import { mexcUnderlying } from './mexcEquities';
import { validMexcPair, type MexcMarket } from './mexcPair';

export type HoldingChartTarget =
  | { kind: 'chart'; symbol: string }
  | { kind: 'world' }
  | { kind: 'mexc'; market: MexcMarket; pair: string };

// Only direct benchmark matches to cash indices already available as Atlas charts.
// IWM tracks Russell 2000; SPY and IVV track S&P 500; DIA tracks DJIA.
// https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf
// https://www.ssga.com/us/en/institutional/etfs/state-street-spdr-dow-jones-industrial-average-etf-trust-dia
const INDEX_BY_BENCHMARK_ETF = new Map([['IWM', '^RUT'], ['SPY', '^GSPC'], ['IVV', '^GSPC'], ['DIA', '^DJI']]);

// MEXC stock-index perpetuals, by exact contract identifier, on the cash index each one tracks.
// https://defillama.com/rwa/perps/contract/mexc:us30_usdt (also nas100, spx500, jp225)
// https://www.mexc.com/learn/article/trade-the-asian-pulse-hk50-hang-seng-index-usdt-futures-live-on-mexc/1
// KOSPI Composite, not KOSPI 200: https://defillama.com/rwa/perps/contract/mexc:kospi_usdt
const INDEX_FUTURES = new Map([
  ['US30_USDT', '^DJI'], ['NAS100_USDT', '^NDX'], ['SPX500_USDT', '^GSPC'], ['JP225_USDT', '^N225'], ['HK50_USDT', '^HSI'],
  ['KOSPI_USDT', '^KS11'],
]);

// Contracts on a commodity or coin that already has an Atlas chart in the same unit, by exact identifier.
const WORLD_FUTURES = new Map([
  // USD per troy ounce. One XAUT is one fine troy ounce of gold.
  // https://www.mexc.com/futures/XAU_USDT and https://www.mexc.com/tokens/XAUT
  // PAXG is also one fine troy ounce: https://www.paxos.com/pax-gold
  ['XAU_USDT', 'CMD-GOLD'], ['XAUT_USDT', 'CMD-GOLD'], ['PAXG_USDT', 'CMD-GOLD'],
  // https://defillama.com/rwa/perps/contract/mexc:silver_usdt
  ['SILVER_USDT', 'CMD-SILVER'],
  // USD per barrel: https://www.mexc.com/futures/USOIL_USDT (WTI) and
  // https://defillama.com/rwa/perps/contract/mexc:ukoil_usdt (Brent)
  ['USOIL_USDT', 'CMD-WTI'], ['UKOIL_USDT', 'CMD-BRENT'],
  // USD per pound: https://www.mexc.com/futures/COPPER_USDT
  ['COPPER_USDT', 'CMD-COPPER'],
  // USD per MMBtu, MEXC's GAS(NG): https://www.mexc.com/futures/NGAS_USDT
  ['NGAS_USDT', 'CMD-GAS'],
  // USD per euro. JPY_USDT is USD per yen, the inverse of Atlas's USD/JPY, so it keeps its own chart.
  ['EUR_USDT', 'FX-EURUSD'],
  ['BTC_USDT', 'CRYPTO-BTCUSDT'],
]);
// https://www.mexc.com/exchange/XAUT_USDT
const WORLD_SPOT = new Map([['BTC/USDT', 'CRYPTO-BTCUSDT'], ['XAUT/USDT', 'CMD-GOLD']]);

// Both Nasdaq ADSs and Brussels ordinary shares use ARGX. Only the published catalogue, which compares
// the contract's price with the US share, may link it.
const AMBIGUOUS_FUTURES = new Set(['ARGXSTOCK_USDT']);

/**
 * STOCK is MEXC's own designator for a stock perpetual, so its ticker in Atlas's US stock directory is enough
 * for a contract listed after the last published catalogue. A bare coin name never is (BB_USDT is BounceBit).
 */
function directoryStock(pair: string, stocks: ReadonlySet<string>) {
  const ticker = /^([A-Z]{1,8})STOCK_USDT$/.exec(pair)?.[1];
  if (!ticker || AMBIGUOUS_FUTURES.has(pair)) return null;
  // MEXC writes a share class without its separator: BRKBSTOCK is BRK-B.
  return [ticker, `${ticker.slice(0, -1)}-${ticker.slice(-1)}`].find(symbol => stocks.has(symbol)) ?? null;
}

/** Compare complete exchange identifiers, never infer an equity from a coin's name. */
export function mexcChartTarget(
  market: MexcMarket, pair: string, catalog?: MexcCatalog | null, stocks?: ReadonlySet<string> | null,
): HoldingChartTarget | null {
  if (!validMexcPair(market, pair)) return null;
  const index = market === 'futures' ? INDEX_FUTURES.get(pair) : undefined;
  if (index) return { kind: 'chart', symbol: index };
  const world = (market === 'futures' ? WORLD_FUTURES : WORLD_SPOT).get(pair);
  if (world) return { kind: 'chart', symbol: WORLD_ASSETS.find(asset => asset.sourceSymbol === world)!.symbol };
  const published = catalog?.byPair[market].get(pair);
  if (published === null) return catalog?.exchangeOnly?.[market].has(pair)
    ? { kind: 'mexc', market, pair } : null; // Never route a recycled or unverified instrument to either chart.
  const seed = mexcUnderlying(market, pair);
  // A live automated discovery must not silently overwrite a reviewed benchmark/venue.
  const underlying = (published && (!seed || published === seed) ? published : seed)
    // The daily job read this contract and could not call it a US stock: its fields outrank the name.
    ?? (market === 'futures' && stocks && !catalog?.unlinked?.has(pair) ? directoryStock(pair, stocks) : null);
  return underlying
    ? { kind: 'chart', symbol: INDEX_BY_BENCHMARK_ETF.get(underlying) ?? underlying }
    : { kind: 'mexc', market, pair };
}

export function holdingChartTarget(
  holding: Pick<Holding, 'market' | 'symbol'>, broker?: HoldingAccount['broker'], catalog?: MexcCatalog | null,
  stocks?: ReadonlySet<string> | null,
): HoldingChartTarget | null {
  if (holding.market === 'CRYPTO') {
    if (broker === 'mexc') return mexcChartTarget('spot', holding.symbol, catalog, stocks);
    return holding.symbol === 'BTC/USDT' ? { kind: 'world' } : null;
  }
  return holding.symbol.includes('/') ? null : { kind: 'chart', symbol: holding.symbol };
}

export function targetLabel(target: HoldingChartTarget | null) {
  if (!target) return '暫無對應交易對圖表';
  const asset = target.kind === 'chart' && worldAssetFor(target.symbol);
  if (asset) return `開啟 ${asset.name} 圖表`;
  if (target.kind === 'chart') return `開啟 ${target.symbol} ${isIndexSymbol(target.symbol) ? '指數' : '個股'}圖表`;
  if (target.kind === 'mexc' && target.market === 'futures') {
    // These exact crypto products have no listed stock. An unverified stock,
    // currency collision or ambiguous share class is *not* proof of no listing.
    return ['ETH_USDT', 'BB_USDT'].includes(target.pair)
      ? '開啟 MEXC 圖表（此合約沒有上市股票）' : '開啟 MEXC 圖表（尚無可確認的上市股票對照）';
  }
  if (target.kind === 'mexc') return `開啟 MEXC ${target.pair} ${target.market === 'spot' ? '現貨' : '永續合約'}圖表`;
  return '開啟圖表';
}
