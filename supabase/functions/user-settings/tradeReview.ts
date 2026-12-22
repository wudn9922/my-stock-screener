import { HoldingsError } from './holdings.ts';
import { REVIEW_ENTRIES, REVIEW_LIMITS, REVIEW_MARKETS, REVIEW_PERIODS, REVIEW_STATS, validateReview, validateReviewInput,
  type ReviewInput, type ReviewStat, type TradeReview, type TradeReviewResult } from './tradeReviewContract.ts';

/**
 * holdings.review — owner-only AI review of closed swing trades.
 * The outgoing prompt is built here from validated numbers and enums, never from client text.
 * Nothing in this file logs: provider errors, prompts and answers must not reach the function log.
 */
// Same models and request shapes as config/conservative-pe-providers.json. The two timeouts
// together stay under the Edge request limit (150 s) and the page's own 130 s deadline.
const GEMINI = { url: 'https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent', timeout: 70000 };
const GROQ = { url: 'https://api.groq.com/openai/v1/chat/completions', model: 'qwen/qwen3.8-27b', timeout: 45000 };
/** The free quota (about 20 a day) is shared with a scheduled job. */
export const REVIEW_COOLDOWN_MS = 60000;
const MAX_RESPONSE = 200000;

const INSTRUCTIONS = `你是交易紀律檢討助手。使用者是波段交易者，以下是他自己已平倉交易的匿名統計。請用繁體中文（台灣用語）、短句，找出他的操作習慣問題。

規則：
- 只能根據下方資料。不可預測價格或行情，不可推薦或猜測任何股票、幣種或買賣時點。
- 不可編造數字。文字裡提到的統計數字必須與資料完全相同。
- 每一項發現必須指定一個它所根據的統計欄位（market 與 stat），該欄位不可為 null。
- 交易少於 20 筆的市場，或樣本少於 20 筆的分項，必須說明樣本少、只能當線索，不可下定論。
- 不同市場（幣別）不可相加或平均。
- entry 是用日 K 推測的進場類型，不是使用者自己記錄的理由，不可當成事實。
- PERP（永續合約）是未含槓桿、手續費與資金費的價格報酬。
- 百分比欄位的單位是 %；after5／after10 正數代表出場後價格繼續往原方向走。

只輸出 JSON，不要其他文字，格式：
{"findings":[{"market":"TW","stat":"winRate","text":"…"}],"rules":["…"],"limits":["…"]}
- findings：1 到 3 項最重要的發現。
- rules：1 到 3 條下次可以照做、可以檢查的具體規則。
- limits：1 到 3 項這份資料看不出來的事。
- 每段文字最多 ${REVIEW_LIMITS.text} 個字，不可有換行、網址或標記。`;

/** Exactly what leaves for the provider, besides the fixed instructions above. */
export function reviewPayload(input: ReviewInput) {
  return {
    period: REVIEW_PERIODS[input.period],
    markets: input.groups.map((group) => ({ market: group.market, name: REVIEW_MARKETS[group.market], stats: group.stats })),
    // Newest first.
    tradeColumns: ['id', 'market', 'returnPct', 'days', 'entry', 'after5', 'after10', 'worst', 'giveBack'],
    trades: input.trades.map((t, index) => [`T${index + 1}`, t.market, t.returnPct, t.days, t.entry, t.after5, t.after10, t.worst, t.giveBack]),
  };
}
export function reviewPrompt(input: ReviewInput) {
  const stats = (Object.keys(REVIEW_STATS) as ReviewStat[]).map((key) => `${key}=${REVIEW_STATS[key].label}（${REVIEW_STATS[key].unit}）`).join('、');
  const entries = Object.entries(REVIEW_ENTRIES).map(([key, label]) => `${key}=${label}`).join('、');
  return `${INSTRUCTIONS}\n\n統計欄位：${stats}\nentry：${entries}\n\n資料：\n${JSON.stringify(reviewPayload(input))}`;
}

/** A finding that quotes a percentage absent from the data is dropped, never shown; no finding left is a failed answer. */
function groundedReview(review: TradeReview, input: ReviewInput): TradeReview {
  const known = new Set<number>();
  for (const value of [...input.groups.flatMap((group) => Object.values(group.stats)), ...input.trades.flatMap((trade) => Object.values(trade))])
    if (typeof value === 'number') { known.add(Math.abs(value)); known.add(Math.round(Math.abs(value))); }
  const findings = review.findings.filter((finding) =>
    [...finding.text.matchAll(/(\d+(?:\.\d+)?)\s*[%％]/g)].every((match) => known.has(Number(match[1]))));
  if (!findings.length) throw new Error('provider');
  return { ...review, findings };
}

async function post(fetcher: typeof fetch, url: string, headers: Record<string, string>, body: unknown, timeout: number) {
  const response = await fetcher(url, {
    method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    redirect: 'error', signal: AbortSignal.timeout(timeout),
  });
  const text = await response.text();
  if (!response.ok || text.length > MAX_RESPONSE) throw new Error('provider');
  return JSON.parse(text);
}
async function askGemini(fetcher: typeof fetch, key: string, prompt: string): Promise<unknown> {
  const data = await post(fetcher, GEMINI.url, { 'x-goog-api-key': key }, {
    contents: [{ parts: [{ text: prompt }] }],
    generationConfig: { responseMimeType: 'application/json', maxOutputTokens: 8192,
      thinkingConfig: { thinkingLevel: 'LOW', includeThoughts: false } },
  }, GEMINI.timeout);
  const candidate = data.candidates[0];
  if (candidate.finishReason !== 'STOP') throw new Error('provider');
  return JSON.parse(candidate.content.parts.filter((part: { thought?: boolean; text?: unknown }) => !part.thought && typeof part.text === 'string')
    .map((part: { text: string }) => part.text).join(''));
}
async function askGroq(fetcher: typeof fetch, key: string, prompt: string): Promise<unknown> {
  const data = await post(fetcher, GROQ.url, { Authorization: `Bearer ${key}` }, {
    model: GROQ.model, messages: [{ role: 'user', content: prompt }], response_format: { type: 'json_object' },
    max_completion_tokens: 3000, reasoning_effort: 'low', reasoning_format: 'hidden',
  }, GROQ.timeout);
  const choice = data.choices[0];
  if (choice.finish_reason !== 'stop') throw new Error('provider');
  return JSON.parse(choice.message.content);
}

/** Best effort: it lives in this isolate only, because the feature adds no database storage. */
const lastRun = new Map<string, number>();

export async function handleTradeReview(owner: string, adminId: string | null, body: Record<string, unknown>,
  env: (name: string) => string | undefined, fetcher: typeof fetch = fetch, now: () => number = Date.now): Promise<TradeReviewResult> {
  if (!adminId || owner !== adminId) throw new HoldingsError(403, 'AI 檢討僅限管理員使用。');
  let input: ReviewInput;
  try { input = validateReviewInput(body.review); }
  catch { throw new HoldingsError(400, '交易檢討資料格式不正確。'); }
  const providers = ([
    ['gemini', env('GEMINI_API_KEY')?.trim(), askGemini],
    ['groq', env('GROQ_API_KEY')?.trim(), askGroq],
  ] as const).filter((entry) => entry[1]);
  if (!providers.length) throw new HoldingsError(503, 'AI 尚未設定，統計仍可正常使用。');
  const previous = lastRun.get(owner);
  if (previous !== undefined && now() - previous < REVIEW_COOLDOWN_MS) throw new HoldingsError(429, '剛送出過 AI 檢討，請一分鐘後再試。');
  lastRun.set(owner, now());
  const prompt = reviewPrompt(input);
  for (const [provider, key, ask] of providers) {
    try {
      // One attempt each: a retry would spend the shared daily quota.
      const review = groundedReview(validateReview(await ask(fetcher, key!, prompt), input), input);
      return { provider, review };
    } catch { /* Try the other provider once. The reason may contain private or provider text, so it is dropped. */ }
  }
  throw new HoldingsError(502, 'AI 暫時沒有可用的回覆，請稍後再試。');
}
