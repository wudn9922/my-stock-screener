import { z } from 'zod';

const count = z.number().int().nonnegative();
const positive = z.number().int().positive();
export const indicatorLiquiditySchema = z.object({
  rule: z.literal('prior-completed-sessions-v1'),
  market: z.enum(['tw', 'us']),
  asOf: z.string().regex(/^\d{4}-\d{2}-\d{2}$/),
  windowSessions: z.literal(20),
  minObservations: z.literal(16),
  minAverageShares: z.literal(5000),
  listed: positive,
  excludedLow: count,
  unknown: count,
  qualified: count,
  coverageUniverse: count,
  evaluated: count.optional(),
}).refine((m) => m.qualified + m.unknown === m.coverageUniverse &&
  m.excludedLow + m.coverageUniverse === m.listed && (m.evaluated === undefined || m.evaluated <= m.qualified));
export type IndicatorLiquidity = z.infer<typeof indicatorLiquiditySchema>;

export function liquidityMatches(meta: IndicatorLiquidity | undefined, market: 'tw' | 'us',
  asOf: string | null, listed: number, evaluated?: number) {
  return !meta || (meta.market === market && meta.asOf === asOf && meta.listed === listed &&
    (evaluated === undefined || (evaluated <= meta.qualified && (meta.evaluated === undefined || meta.evaluated === evaluated))));
}

export function liquidityDescription(meta: IndicatorLiquidity) {
  const format = (n: number) => n.toLocaleString('zh-TW');
  return `採資料日前 ${meta.windowSessions} 個交易日（至少 ${meta.minObservations} 筆），日均量須達 ${format(meta.minAverageShares)} 股。排除低量 ${format(meta.excludedLow)} 檔；量不足以判定 ${format(meta.unknown)} 檔不計入指標，但仍計為覆蓋缺口。`;
}
