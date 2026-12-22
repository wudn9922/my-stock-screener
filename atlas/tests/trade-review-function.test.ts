import { describe, expect, it, vi } from 'vitest';
import { REVIEW_COOLDOWN_MS, handleTradeReview, reviewPayload, reviewPrompt } from '../../supabase/functions/user-settings/tradeReview';
import { REVIEW_LIMITS, validateReviewInput } from '../../supabase/functions/user-settings/tradeReviewContract';
import { AI_REVIEW, reviewInput } from './fixtures/tradeReview';

const OWNER = 'U' + 'a'.repeat(32);
const gemini = (value: unknown, finishReason = 'STOP') => Response.json({ candidates: [{ finishReason,
  content: { parts: [{ text: 'private thought', thought: true }, { text: typeof value === 'string' ? value : JSON.stringify(value) }] } }] });
const groq = (value: unknown) => Response.json({ choices: [{ finish_reason: 'stop', message: { content: JSON.stringify(value) } }] });
let clock = 1e12;
type Call = { url: string; init: RequestInit };
/** Each run starts after the previous cooldown. */
function run(reply: (url: string) => Response | Promise<Response>, { keys = { GEMINI_API_KEY: 'g-key', GROQ_API_KEY: 'q-key' } as Record<string, string>,
  review = reviewInput() as unknown, owner = OWNER, wait = REVIEW_COOLDOWN_MS } = {}) {
  const calls: Call[] = [];
  clock += wait;
  const result = handleTradeReview(owner, OWNER, { action: 'holdings.review', review }, (name) => keys[name],
    async (url, init) => { calls.push({ url: String(url), init: init! }); return reply(String(url)); }, () => clock);
  return { calls, result };
}
const isGemini = (url: string) => url.includes('generativelanguage');

describe('trade review: what may leave for the AI', () => {
  it('sends only the documented numbers and enums', async () => {
    const { calls, result } = run(() => gemini(AI_REVIEW));
    await expect(result).resolves.toEqual({ provider: 'gemini', review: AI_REVIEW });
    expect(calls).toHaveLength(1);
    expect(calls[0]!.url).toBe('https://generativelanguage.googleapis.com/v1beta/models/gemini-4-hydrogen:generateContent');
    expect(calls[0]!.init.headers).toMatchObject({ 'x-goog-api-key': 'g-key' });
    const prompt = JSON.parse(String(calls[0]!.init.body)).contents[0].parts[0].text as string;
    expect(prompt).toBe(reviewPrompt(reviewInput()));
    const payload = JSON.parse(prompt.slice(prompt.lastIndexOf('資料：\n') + 4));
    expect(payload).toEqual({
      period: '近 1 年',
      markets: [{ market: 'TW', name: '台股（TWD）', stats: reviewInput().groups[0]!.stats }],
      tradeColumns: ['id', 'market', 'returnPct', 'days', 'entry', 'after5', 'after10', 'worst', 'giveBack'],
      trades: [['T1', 'TW', 10, 12, 'breakout', 3.2, null, -2, 4], ['T2', 'TW', -5.5, 30, 'unknown', null, null, null, null]],
    });
    expect(prompt).toContain('不可預測價格');
    expect(prompt).toContain('不可編造數字');
    expect(prompt).toContain('少於 20 筆');
  });
  it('rounds to one decimal so a percentage cannot carry a finer value', () => {
    const input = reviewInput();
    input.trades[0]!.returnPct = 10.123456;
    expect(reviewPayload(validateReviewInput(input)).trades[0]![2]).toBe(10.1);
  });
  it.each([
    ['extra root field', (v: Record<string, unknown>) => { v.note = 'x'; }],
    ['symbol on a trade', (v) => { v.trades[0].symbol = '2330.TW'; }],
    ['date on a trade', (v) => { v.trades[0].closed = '2026-12-01'; }],
    ['account on a group', (v) => { v.groups[0].account = 'mine'; }],
    ['extra statistic', (v) => { v.groups[0].stats.profitTwd = 12345; }],
    ['missing statistic', (v) => { delete v.groups[0].stats.winRate; }],
    ['text in a number', (v) => { v.trades[0].returnPct = '10'; }],
    ['free text in an enum', (v) => { v.trades[0].entry = '朋友報牌'; }],
    ['inherited enum name', (v) => { v.trades[0].market = 'constructor'; }],
    ['unknown period', (v) => { v.period = '2026-12'; }],
    ['fractional count', (v) => { v.groups[0].stats.trades = 2.5; }],
    ['out of range', (v) => { v.trades[0].days = 1e9; }],
    ['market without statistics', (v) => { v.trades[0].market = 'US'; }],
    ['duplicate market', (v) => { v.groups.push(v.groups[0]); }],
    ['no trades', (v) => { v.trades = []; }],
    ['too many trades', (v) => { v.trades = Array(REVIEW_LIMITS.trades + 1).fill(v.trades[0]); }],
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
  ] as [string, (value: any) => void][])('refuses %s without calling a provider', async (_name, change) => {
    const review = structuredClone(reviewInput());
    change(review);
    const { calls, result } = run(() => gemini(AI_REVIEW), { review });
    await expect(result).rejects.toMatchObject({ status: 400, message: '交易檢討資料格式不正確。' });
    expect(calls).toHaveLength(0);
  });
});

describe('trade review: providers', () => {
  it.each([
    ['an HTTP error', () => new Response('secret upstream text', { status: 429 })],
    ['a network failure', () => { throw new Error('offline'); }],
    ['a truncated answer', () => gemini(AI_REVIEW, 'MAX_TOKENS')],
    ['text that is not JSON', () => gemini('抱歉')],
    ['a missing section', () => gemini({ findings: AI_REVIEW.findings, rules: AI_REVIEW.rules })],
    ['an extra field', () => gemini({ ...AI_REVIEW, picks: ['x'] })],
    ['too many findings', () => gemini({ ...AI_REVIEW, findings: Array(4).fill(AI_REVIEW.findings[0]) })],
    ['a statistic without a value', () => gemini({ ...AI_REVIEW, findings: [{ market: 'TW', stat: 'payoff', text: '賺賠比偏低。' }] })],
    ['an unknown statistic', () => gemini({ ...AI_REVIEW, findings: [{ market: 'TW', stat: 'sharpe', text: '偏低。' }] })],
    ['only invented percentages', () => gemini({ ...AI_REVIEW, findings: [{ market: 'TW', stat: 'avgLoss', text: '平均虧損 37%。' }] })],
    ['overlong text', () => gemini({ ...AI_REVIEW, rules: ['長'.repeat(REVIEW_LIMITS.text + 1)] })],
    ['markup', () => gemini({ ...AI_REVIEW, rules: ['<b>停損</b>'] })],
    ['a rule that is not text', () => gemini({ ...AI_REVIEW, rules: [{ text: '停損' }] })],
  ])('falls back to Groq once after %s', async (_name, bad) => {
    const { calls, result } = run((url) => isGemini(url) ? bad() : groq(AI_REVIEW));
    await expect(result).resolves.toEqual({ provider: 'groq', review: AI_REVIEW });
    expect(calls.map((call) => isGemini(call.url))).toEqual([true, false]);
    expect(JSON.parse(String(calls[1]!.init.body))).toMatchObject({ model: 'qwen/qwen3.8-27b', response_format: { type: 'json_object' } });
    expect(calls.every((call) => call.init.signal instanceof AbortSignal)).toBe(true);
  });
  it('drops a finding with an invented percentage and keeps the grounded one', async () => {
    const invented = { market: 'TW', stat: 'winRate', text: '勝率只有 12.3%。' };
    await expect(run(() => gemini({ ...AI_REVIEW, findings: [invented, ...AI_REVIEW.findings] })).result).resolves.toEqual({ provider: 'gemini', review: AI_REVIEW });
  });
  it('returns a fixed message and logs nothing when both fail', async () => {
    const logs = (['log', 'warn', 'error', 'info'] as const).map((name) => vi.spyOn(console, name).mockImplementation(() => {}));
    const { calls, result } = run(() => new Response('q-key leaked', { status: 500 }));
    await expect(result).rejects.toMatchObject({ status: 502, message: 'AI 暫時沒有可用的回覆，請稍後再試。' });
    expect(calls).toHaveLength(2);
    for (const log of logs) { expect(log).not.toHaveBeenCalled(); log.mockRestore(); }
    // A failed try also counts, because it may have used quota.
    await expect(run(() => gemini(AI_REVIEW), { wait: 1000 }).result).rejects.toMatchObject({ status: 429 });
  });
  it('uses the one configured provider, and explains when none is', async () => {
    const only = run(() => groq(AI_REVIEW), { keys: { GEMINI_API_KEY: ' ', GROQ_API_KEY: 'q-key' } });
    await expect(only.result).resolves.toMatchObject({ provider: 'groq' });
    expect(only.calls).toHaveLength(1);
    const none = run(() => gemini(AI_REVIEW), { keys: {} });
    await expect(none.result).rejects.toMatchObject({ status: 503, message: 'AI 尚未設定，統計仍可正常使用。' });
    expect(none.calls).toHaveLength(0);
  });
  it('is owner only', async () => {
    const { calls, result } = run(() => gemini(AI_REVIEW), { owner: 'U' + 'b'.repeat(32) });
    await expect(result).rejects.toMatchObject({ status: 403 });
    expect(calls).toHaveLength(0);
  });
});
