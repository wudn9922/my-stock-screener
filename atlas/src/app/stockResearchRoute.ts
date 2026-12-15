import { getMarketProfile } from '../market-data/MarketProfile';

const twse = ['^TWII', '加權指數'] as const;
const tpex = ['^TWOII', '櫃買指數'] as const;
export function researchBenchmarks(symbol?: string) {
  const { exchange } = getMarketProfile(symbol);
  if (exchange === 'TPEx') return [tpex, twse] as const;
  if (exchange === 'TWSE') return [twse, tpex] as const;
  return [['SPY', '標普 500（SPY）'], ['^IXIC', 'NASDAQ'], ['^GSPC', '標普 500 指數']] as const;
}
export const researchPeriods = [[21, '1 個月'], [63, '3 個月'], [126, '6 個月'], [252, '1 年']] as const;
export interface ResearchComparison { benchmark?: string; sessions?: number }

/** Only non-default, valid choices belong in the URL. Never fetch a query-string ticker as a benchmark. */
export function researchComparison(symbol?: string, benchmark?: string | null, sessions?: number): ResearchComparison {
  const choices = researchBenchmarks(symbol);
  return {
    ...(benchmark && benchmark !== choices[0][0] && choices.some(([value]) => value === benchmark) ? { benchmark } : {}),
    ...(sessions !== 63 && researchPeriods.some(([value]) => value === sessions) ? { sessions } : {}),
  };
}
