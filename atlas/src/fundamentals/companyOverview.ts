import type { Universe, UniverseMarketKey } from '../report/universe';
import { industryName } from '../pages/industryNames';

/** No fuzzy matches, cross-exchange fallback or category guessed from a company name. */
export function companyIndustry(universe: Universe, symbol: string, market: UniverseMarketKey) {
  const data = universe.markets[market];
  const row = data?.items.find((item) => item.symbol === symbol && item.profile);
  const source = market === 'US' ? 'Nasdaq' : symbol.endsWith('.TWO') ? '櫃買中心' : '證交所';
  if (row?.profile?.industry) return { value: industryName(row.profile.industry, market), source, sectorOnly: false };
  if (row?.profile?.sector) return { value: industryName(row.profile.sector, market), source, sectorOnly: true };
  return null;
}
