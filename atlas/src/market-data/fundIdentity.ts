import config from '../../../config/kline-archive-instruments.json';
import type { SymbolCatalogEntry } from './SymbolCatalog';

const majorUsFunds = new Set(config.majorUsEtfs);

/** Only a verified fund identity may suppress company-only reads. Do not use
 * ticker prefixes: ETF-like and newly listed codes can share the same shape. */
export function isKnownFund(symbol: string | undefined, taiwanDirectory: readonly SymbolCatalogEntry[]) {
  return !!symbol && (majorUsFunds.has(symbol) || taiwanDirectory.some(entry => entry.symbol === symbol && entry.kind === 'etf'));
}
