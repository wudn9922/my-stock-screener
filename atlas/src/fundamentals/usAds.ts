import config from '../../../config/us-ads-ratios.json';
import type { FinancialHistory, FinancialSeries } from './FinancialHistory';

const RATIOS: Readonly<Record<string, { shares: number; perAdsBelow?: number }>> = config.ratios;

/**
 * Some US listings are ADSs of companies that file 10-K/10-Q (BeOne, Zai Lab): the file holds SEC's EPS per ordinary
 * share while the quote is per ADS. Puts EPS and share counts on the quote's basis, as the builder does for 20-F filers.
 */
export function onAdsBasis(history: FinancialHistory): FinancialHistory {
  const entry = history.market === 'US' && Object.hasOwn(RATIOS, history.symbol) ? RATIOS[history.symbol]! : null;
  if (!entry || history.foreignReporter || history.adrRatio) return history;
  const convert = (series: FinancialSeries): FinancialSeries => {
    const { epsDiluted, epsBasic, dilutedShares, netIncome } = series.values;
    const factor = (i: number, field: 'epsDiluted' | 'epsBasic' | 'dilutedShares') => {
      if ((series.fieldSrc?.[i]?.[field] ?? series.src[i]) !== 'sec') return 1; // Yahoo's figures are per ADS already
      const eps = epsDiluted[i] ?? epsBasic[i];
      const count = dilutedShares[i] ?? (eps && netIncome[i] ? netIncome[i]! / eps : null);
      return entry.perAdsBelow && count !== null && count < entry.perAdsBelow ? 1 : entry.shares;
    };
    const eps = (field: 'epsDiluted' | 'epsBasic') =>
      series.values[field].map((value, i) => (value === null ? null : Number((value * factor(i, field)).toFixed(4))));
    return {
      ...series,
      values: {
        ...series.values,
        epsDiluted: eps('epsDiluted'),
        epsBasic: eps('epsBasic'),
        dilutedShares: dilutedShares.map((value, i) => (value === null ? null : value / factor(i, 'dilutedShares'))),
      },
    };
  };
  return {
    ...history,
    adrRatio: { epsFactor: entry.shares, derivedAt: null, pairs: null },
    annual: convert(history.annual),
    quarterly: convert(history.quarterly),
  };
}
