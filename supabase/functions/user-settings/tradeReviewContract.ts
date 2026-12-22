/**
 * 交易檢討 — the only shape that may leave for an AI provider, shared by the page and the Edge Function.
 * Numbers and fixed enum values only: no symbols, accounts, dates, share counts, cash amounts or free text.
 */
export const REVIEW_MARKETS = { TW: '台股（TWD）', US: '美股（USD）', PERP: '永續合約（USDT）' } as const;
export const REVIEW_PERIODS = { '3m': '近 3 個月', '1y': '近 1 年', all: '全部' } as const;
export const REVIEW_ENTRIES = { breakout: '突破 20 日高', ma: '均線附近', other: '其他', unknown: '無法推測' } as const;
export type ReviewMarket = keyof typeof REVIEW_MARKETS;
export type ReviewPeriod = keyof typeof REVIEW_PERIODS;
export type ReviewEntry = keyof typeof REVIEW_ENTRIES;

type Unit = '%' | '筆' | '天' | '倍';
interface Field { label: string; unit: Unit; min: number; max: number }
const PERCENT = 100000;
const count = (label: string): Field => ({ label, unit: '筆', min: 0, max: 5000 });
const rate = (label: string): Field => ({ label, unit: '%', min: 0, max: 100 });
const percent = (label: string): Field => ({ label, unit: '%', min: -PERCENT, max: PERCENT });
const days = (label: string): Field => ({ label, unit: '天', min: 0, max: 20000 });
/** Every aggregate statistic. An AI finding must cite one of these keys. */
export const REVIEW_STATS = {
  trades: count('交易筆數'),
  excluded: count('未納入筆數'),
  winRate: rate('勝率'),
  avgWin: percent('平均獲利'),
  avgLoss: percent('平均虧損'),
  payoff: { label: '賺賠比', unit: '倍', min: 0, max: PERCENT },
  expectancy: percent('每筆期望值'),
  winDays: days('獲利單持有天數中位數'),
  lossDays: days('虧損單持有天數中位數'),
  maxLoss: percent('最大單筆虧損'),
  lossRun: count('最長連虧'),
  compared: count('可比對日 K 筆數'),
  after5: percent('出場後 5 日漲跌中位數'),
  after10: percent('出場後 10 日漲跌中位數'),
  loserWorst: percent('虧損單持有中最深跌幅中位數'),
  loserFinal: percent('虧損單最後虧損中位數'),
  // Percentage points of the entry price, so it can exceed 100.
  giveBack: { ...percent('從最高點回吐中位數'), min: 0 },
  breakoutTrades: count('突破 20 日高筆數'),
  breakoutWinRate: rate('突破 20 日高勝率'),
  breakoutExpectancy: percent('突破 20 日高期望值'),
  maTrades: count('均線附近筆數'),
  maWinRate: rate('均線附近勝率'),
  maExpectancy: percent('均線附近期望值'),
  otherTrades: count('其他進場筆數'),
  otherWinRate: rate('其他進場勝率'),
  otherExpectancy: percent('其他進場期望值'),
} as const satisfies Record<string, Field>;
export type ReviewStat = keyof typeof REVIEW_STATS;
export type ReviewStats = Record<ReviewStat, number | null>;
const TRADE_NUMBERS = {
  returnPct: percent('報酬率'), days: days('持有天數'), after5: percent('出場後 5 日'), after10: percent('出場後 10 日'),
  worst: percent('持有中最深跌幅'), giveBack: { ...percent('回吐'), min: 0 },
} as const;
type TradeNumber = keyof typeof TRADE_NUMBERS;
export type ReviewTradeInput = { market: ReviewMarket; entry: ReviewEntry } & Record<TradeNumber, number | null>;
export interface ReviewInput {
  period: ReviewPeriod;
  groups: { market: ReviewMarket; stats: ReviewStats }[];
  /** Newest first. The server numbers them T1..Tn; the client never names them. */
  trades: ReviewTradeInput[];
}
export const REVIEW_LIMITS = { trades: 60, bytes: 24000, findings: 3, rules: 3, limits: 3, text: 160 } as const;

export class ReviewInputError extends Error {}
function object(value: unknown, keys: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ReviewInputError();
  const actual = Object.keys(value);
  if (actual.length !== keys.length || !keys.every((key) => Object.hasOwn(value, key))) throw new ReviewInputError();
  return value as Record<string, unknown>;
}
const oneOf = <T extends string>(value: unknown, choices: Record<T, unknown>): T => {
  if (typeof value !== 'string' || !Object.hasOwn(choices, value)) throw new ReviewInputError();
  return value as T;
};
/** One decimal at most, so a number cannot carry anything finer than a rounded percentage. */
export const reviewNumber = (value: number) => Math.round(value * 10) / 10 || 0;
function number(value: unknown, field: Field, nullable = true): number | null {
  if (value === null && nullable) return null;
  if (typeof value !== 'number' || !Number.isFinite(value) || value < field.min || value > field.max) throw new ReviewInputError();
  if (field.unit === '筆' && !Number.isInteger(value)) throw new ReviewInputError();
  return reviewNumber(value);
}
/** Rebuilds the input from known numeric and enum fields. Any missing or extra key is refused. */
export function validateReviewInput(value: unknown): ReviewInput {
  const root = object(value, ['period', 'groups', 'trades']);
  if (JSON.stringify(root).length > REVIEW_LIMITS.bytes) throw new ReviewInputError();
  const { groups, trades } = root;
  if (!Array.isArray(groups) || !groups.length || groups.length > Object.keys(REVIEW_MARKETS).length
    || !Array.isArray(trades) || !trades.length || trades.length > REVIEW_LIMITS.trades) throw new ReviewInputError();
  const statKeys = Object.keys(REVIEW_STATS) as ReviewStat[], numberKeys = Object.keys(TRADE_NUMBERS) as TradeNumber[];
  const parsed = groups.map((raw) => {
    const group = object(raw, ['market', 'stats']), stats = object(group.stats, statKeys);
    return {
      market: oneOf(group.market, REVIEW_MARKETS),
      stats: Object.fromEntries(statKeys.map((key) => [key, number(stats[key], REVIEW_STATS[key], key !== 'trades')])) as ReviewStats,
    };
  });
  const markets = new Set(parsed.map((group) => group.market));
  if (markets.size !== parsed.length) throw new ReviewInputError();
  return {
    period: oneOf(root.period, REVIEW_PERIODS),
    groups: parsed,
    trades: trades.map((raw) => {
      const row = object(raw, ['market', 'entry', ...numberKeys]);
      const market = oneOf(row.market, REVIEW_MARKETS);
      if (!markets.has(market)) throw new ReviewInputError();
      return {
        market, entry: oneOf(row.entry, REVIEW_ENTRIES),
        ...Object.fromEntries(numberKeys.map((key) => [key, number(row[key], TRADE_NUMBERS[key], key !== 'returnPct')])) as Record<TradeNumber, number | null>,
      };
    }),
  };
}

export interface ReviewFinding { market: ReviewMarket; stat: ReviewStat; text: string }
export interface TradeReview { findings: ReviewFinding[]; rules: string[]; limits: string[] }
export interface TradeReviewResult { provider: 'gemini' | 'groq'; review: TradeReview }
const plainText = (value: unknown): string => {
  const text = typeof value === 'string' ? value.trim() : '';
  // eslint-disable-next-line no-control-regex
  if (!text || text.length > REVIEW_LIMITS.text || /[\u0000-\u001f\u007f<>]|https?:/i.test(text)) throw new ReviewInputError();
  return text;
};
const texts = (value: unknown, max: number): string[] => {
  if (!Array.isArray(value) || !value.length || value.length > max) throw new ReviewInputError();
  return value.map(plainText);
};
/** The AI answer (and a cached copy of it) is untrusted: exact keys, bounded plain text, and a statistic that exists. */
export function validateReview(value: unknown, input: Pick<ReviewInput, 'groups'>): TradeReview {
  const root = object(value, ['findings', 'rules', 'limits']);
  if (!Array.isArray(root.findings) || !root.findings.length || root.findings.length > REVIEW_LIMITS.findings) throw new ReviewInputError();
  return {
    findings: root.findings.map((raw) => {
      const row = object(raw, ['market', 'stat', 'text']);
      const market = oneOf(row.market, REVIEW_MARKETS), stat = oneOf(row.stat, REVIEW_STATS);
      if ((input.groups.find((group) => group.market === market)?.stats[stat] ?? null) === null) throw new ReviewInputError();
      return { market, stat, text: plainText(row.text) };
    }),
    rules: texts(root.rules, REVIEW_LIMITS.rules),
    limits: texts(root.limits, REVIEW_LIMITS.limits),
  };
}
