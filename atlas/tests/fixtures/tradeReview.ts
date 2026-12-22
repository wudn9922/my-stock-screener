import { REVIEW_STATS, type ReviewInput, type ReviewStats, type TradeReview } from '../../../supabase/functions/user-settings/tradeReviewContract';

export function reviewInput(): ReviewInput {
  const empty = Object.fromEntries(Object.keys(REVIEW_STATS).map((key) => [key, null])) as ReviewStats;
  return {
    period: '1y',
    groups: [{ market: 'TW', stats: { ...empty, trades: 2, excluded: 1, winRate: 50, avgWin: 10, avgLoss: -5.5, lossRun: 1 } }],
    trades: [
      { market: 'TW', entry: 'breakout', returnPct: 10, days: 12, after5: 3.2, after10: null, worst: -2, giveBack: 4 },
      { market: 'TW', entry: 'unknown', returnPct: -5.5, days: 30, after5: null, after10: null, worst: null, giveBack: null },
    ],
  };
}
export const AI_REVIEW: TradeReview = {
  findings: [{ market: 'TW', stat: 'avgLoss', text: '平均虧損 5.5%，樣本少，只能當線索。' }],
  rules: ['進場前先寫下停損價。'],
  limits: ['看不出當時的進場理由。'],
};
