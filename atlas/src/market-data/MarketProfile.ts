import { z } from 'zod';
import type { MarketProfile } from '../../../supabase/functions/_shared/marketProfile';

// The market clock is shared with the alert function, which has no zod.
export * from '../../../supabase/functions/_shared/marketProfile';

export const marketProfileSchema = z.object({
  market: z.enum(['US', 'TW']),
  currency: z.enum(['USD', 'TWD']),
  exchange: z.enum(['US', 'TWSE', 'TPEx']),
  timezone: z.enum(['America/New_York', 'Asia/Taipei']),
  sessionOpenMinutes: z.union([z.literal(570), z.literal(540)]),
  sessionCloseMinutes: z.union([z.literal(960), z.literal(810)]),
}).strict();

export function sameMarketProfile(actual: unknown, expected: MarketProfile): boolean {
  const parsed = marketProfileSchema.safeParse(actual);
  return parsed.success && Object.keys(expected).every((key) => parsed.data[key as keyof MarketProfile] === expected[key as keyof MarketProfile]);
}
