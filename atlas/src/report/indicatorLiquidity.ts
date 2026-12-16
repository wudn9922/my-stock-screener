import { z } from 'zod';

const count = z.number().int().nonnegative();
const positive = z.number().int().positive();
export const indicatorLiquiditySchema = z.object({
  rule: z.literal('prior-completed-sessions-v1'),
  windowSessions: positive,
  minObservations: positive,
  minAverageShares: positive,
  excludedLow: count,
  unknown: count,
  qualified: count,
  coverageUniverse: count,
}).refine((m) => m.minObservations <= m.windowSessions && m.qualified + m.unknown === m.coverageUniverse);
export type IndicatorLiquidity = z.infer<typeof indicatorLiquiditySchema>;

export function liquidityDescription(meta: IndicatorLiquidity) {
  const format = (n: number) => n.toLocaleString('zh-TW');
  return `採資料日前 ${meta.windowSessions} 個交易日（至少 ${meta.minObservations} 筆），日均量須達 ${format(meta.minAverageShares)} 股。排除低量 ${format(meta.excludedLow)} 檔；量不足以判定 ${format(meta.unknown)} 檔不計入指標，但仍計為覆蓋缺口。`;
}
