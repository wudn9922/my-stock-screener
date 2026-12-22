import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { accessState } from '../auth/access';
import { userStorage } from '../auth/storage';
import { holdingsContextApi } from './contextApi';
import type { HoldingAccount } from './model';
import { Signed } from './Signed';
import { BAR_TRADES, EXCLUSIONS, REVIEW_ENTRIES, REVIEW_LIMITS, REVIEW_MARKETS, REVIEW_PERIODS, REVIEW_STATS, SMALL_SAMPLE, buildReviewInput,
  newestFirst, periodStart, reviewHash, reviewMarket, reviewNumber, validateReview, type Exclusion, type MarketReview, type PriceFacts,
  type ReviewInput, type ReviewMarket, type ReviewPeriod, type ReviewRow, type ReviewStat, type TradeReviewResult } from './tradeReviewStats';
import { loadPriceFacts, loadReviewRows } from './tradeReviewData';
import './tradeReview.css';

const CACHE_KEY = 'trade-review:last';
const PROVIDERS = { gemini: 'Google Gemini', groq: 'Groq' } as const;
type Saved = TradeReviewResult & { hash: string; at: string };

function checkedResult(value: unknown, input: ReviewInput): TradeReviewResult {
  const { provider, review } = (value ?? {}) as Partial<TradeReviewResult>;
  if (provider !== 'gemini' && provider !== 'groq') throw new Error('AI 回覆格式不正確，請稍後再試。');
  return { provider, review: validateReview(review, input) };
}
/** Only the last review is kept, and only shown while the numbers behind it are unchanged. */
function savedReview(hash: string, input: ReviewInput): Saved | null {
  try {
    const saved = JSON.parse(userStorage.getItem(CACHE_KEY) ?? 'null') as Partial<Saved> | null;
    if (saved?.hash !== hash || typeof saved.at !== 'string' || !Number.isFinite(Date.parse(saved.at))) return null;
    return { ...checkedResult(saved, input), hash, at: saved.at };
  } catch { return null; }
}

const percent = (value: number | null) => value === null ? '—' : <Signed value={String(value)} percent />;
const plain = (value: number | null, unit: string) => value === null ? '—' : `${reviewNumber(value)}${unit}`;
const statText = (stat: ReviewStat, value: number | null) => plain(value, REVIEW_STATS[stat].unit === '%' ? '%' : ` ${REVIEW_STATS[stat].unit}`);
function Metric({ label, children }: { label: string; children: React.ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

function MarketStats({ review, ready }: { review: MarketReview; ready: boolean }) {
  const { stats: s, exclusions, market } = review;
  const reasons = (Object.keys(exclusions) as Exclusion[]).map((key) => `${EXCLUSIONS[key]} ${exclusions[key]} 筆`).join('、');
  const entries = (['breakout', 'ma', 'other'] as const).filter((type) => s[`${type}Trades`]);
  return <section className="trade-review-market" aria-label={`${REVIEW_MARKETS[market]}交易統計`}>
    <h4>{REVIEW_MARKETS[market]} · {s.trades} 筆</h4>
    {!!s.trades && s.trades < SMALL_SAMPLE && <p className="holdings-muted">少於 {SMALL_SAMPLE} 筆，樣本偏少，只能當參考。</p>}
    {reasons && <p className="holdings-muted">未納入：{reasons}。</p>}
    {market === 'PERP' && !!s.trades && <p className="holdings-muted">報酬以價格漲跌計，未含槓桿、手續費與資金費。</p>}
    {!!s.trades && <>
      <dl>
        <Metric label="勝率">{plain(s.winRate, '%')}</Metric>
        <Metric label="賺賠比">{plain(s.payoff, '')}</Metric>
        <Metric label="每筆期望值">{percent(s.expectancy)}</Metric>
        <Metric label="平均獲利">{percent(s.avgWin)}</Metric>
        <Metric label="平均虧損">{percent(s.avgLoss)}</Metric>
        <Metric label="最大單筆虧損">{percent(s.maxLoss)}</Metric>
        <Metric label="獲利單持有">{plain(s.winDays, ' 天')}</Metric>
        <Metric label="虧損單持有">{plain(s.lossDays, ' 天')}</Metric>
        <Metric label="最長連虧">{plain(s.lossRun, ' 筆')}</Metric>
      </dl>
      <h5>日 K 推估（中位數）</h5>
      {!ready ? <p role="status">比對日 K 中…</p> : <>
        {s.compared! < s.trades && <p className="holdings-muted">可比對 {s.compared}／{s.trades} 筆；其餘超過最近 {BAR_TRADES} 筆、缺日 K 或價格基準不同，未納入。</p>}
        {!!s.compared && <>
          <dl>
            <Metric label="出場後 5 日">{percent(s.after5)}</Metric>
            <Metric label="出場後 10 日">{percent(s.after10)}</Metric>
            <Metric label="從最高點回吐">{plain(s.giveBack, ' 個百分點')}</Metric>
            <Metric label="虧損單持有中最深">{percent(s.loserWorst)}</Metric>
            <Metric label="同批最後虧損">{percent(s.loserFinal)}</Metric>
          </dl>
          {entries.length > 0 && <><table><thead><tr><th scope="col">推測進場</th><th scope="col">筆數</th><th scope="col">勝率</th><th scope="col">期望值</th></tr></thead>
            <tbody>{entries.map((type) => <tr key={type}><th scope="row">{REVIEW_ENTRIES[type]}</th><td>{s[`${type}Trades`]}</td>
              <td>{plain(s[`${type}WinRate`], '%')}</td><td>{percent(s[`${type}Expectancy`])}</td></tr>)}</tbody></table>
            <p className="holdings-muted">進場類型依進場日收盤推測：超過前 20 日高為突破，離 20 日均線 3% 內為均線附近；空單的突破指跌破 20 日低。</p></>}
        </>}
      </>}
    </>}
  </section>;
}

function AiReview({ context, input, labels }: { context: string; input: ReviewInput; labels: string[] }) {
  const hash = useMemo(() => reviewHash(input), [input]);
  const [saved, setSaved] = useState<Saved | null>(() => savedReview(hash, input));
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function run() {
    setBusy(true); setError('');
    try {
      const next = { ...checkedResult(await holdingsContextApi(context, 'holdings.review', { review: input }), input), hash, at: new Date().toISOString() };
      setSaved(next);
      try { userStorage.setItem(CACHE_KEY, JSON.stringify(next)); } catch { /* The review stays on screen without the cache. */ }
    } catch (reason) {
      setError(reason instanceof Error && reason.message ? reason.message : 'AI 回覆格式不正確，請稍後再試。');
    } finally { setBusy(false); }
  }
  return <section className="trade-review-ai" aria-label="AI 檢討">
    <p className="holdings-muted">按下後只送出期間、報酬率、持有天數、市場、推測進場類型與日 K 推估，以及上方統計，給 Google Gemini（失敗時改送 Groq）；不含代號、帳戶、日期、股數與金額。</p>
    <button type="button" className="primary-button" disabled={busy} onClick={() => void run()}>{busy ? 'AI 檢討中，最多約 2 分鐘…' : saved ? '重新 AI 檢討' : 'AI 檢討'}</button>
    {error && <p role="alert">{error}</p>}
    {saved && <div>
      <h5>主要發現</h5>
      <ol>{saved.review.findings.map((finding, index) => <li key={index}>{finding.text}
        <small>依據：{REVIEW_MARKETS[finding.market]} {REVIEW_STATS[finding.stat].label} {statText(finding.stat,
          input.groups.find((group) => group.market === finding.market)!.stats[finding.stat])}</small></li>)}</ol>
      <h5>下次照做</h5>
      <ol>{saved.review.rules.map((rule, index) => <li key={index}>{rule}</li>)}</ol>
      <h5>資料看不出來的事</h5>
      <ul>{saved.review.limits.map((limit, index) => <li key={index}>{limit}</li>)}</ul>
      <p className="holdings-muted">{PROVIDERS[saved.provider]} 於 {new Date(saved.at).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei', hour12: false })} 產生，可能有誤；不是買賣建議。</p>
    </div>}
    <details><summary>交易編號對照（只在本機顯示，不會送出）</summary>
      <ul>{labels.map((label, index) => <li key={index}>T{index + 1} · {label}</li>)}</ul></details>
  </section>;
}

function ReviewBody({ context, accounts }: { context: string; accounts: HoldingAccount[] }) {
  const { isAdmin } = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot, accessState.getSnapshot);
  const [period, setPeriod] = useState<ReviewPeriod>('1y'), [attempt, setAttempt] = useState(0);
  const [data, setData] = useState<{ rows: ReviewRow[]; capped: boolean } | null>(null), [failed, setFailed] = useState(false);
  const [facts, setFacts] = useState<Map<string, PriceFacts | null> | null>(null);
  const roster = JSON.stringify(accounts.map(({ id, kind }) => ({ id, kind })));
  useEffect(() => {
    const abort = new AbortController(), active = () => !abort.signal.aborted;
    setData(null); setFacts(null); setFailed(false);
    const start = periodStart(period, new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Taipei' }));
    void loadReviewRows(context, JSON.parse(roster) as HoldingAccount[], start, active).then(async (result) => {
      if (!active()) return;
      setData(result);
      const trades = result.rows.flatMap((row) => 'trade' in row ? [row.trade] : []).sort(newestFirst);
      const found = await loadPriceFacts(trades.slice(0, BAR_TRADES), abort.signal);
      if (active()) setFacts(found);
    }).catch(() => { if (active()) setFailed(true); });
    return () => abort.abort();
  }, [context, roster, period, attempt]);
  const view = useMemo(() => {
    if (!data) return null;
    const known = facts ?? new Map<string, PriceFacts | null>();
    const markets = (Object.keys(REVIEW_MARKETS) as ReviewMarket[]).filter((market) => data.rows.some((row) => row.market === market))
      .map((market) => reviewMarket(market, data.rows, known));
    const trades = data.rows.flatMap((row) => 'trade' in row ? [row.trade] : []).sort(newestFirst);
    return { markets, input: facts && trades.length ? buildReviewInput(period, markets, trades, known) : null,
      labels: trades.slice(0, REVIEW_LIMITS.trades).map((trade) => `${trade.symbol} · ${trade.closed} · ${reviewNumber(trade.returnPct)}%`) };
  }, [data, facts, period]);
  return <>
    <div className="trade-review-periods" role="group" aria-label="檢討期間">{(Object.keys(REVIEW_PERIODS) as ReviewPeriod[]).map((key) =>
      <button key={key} type="button" className="ghost-button" aria-pressed={period === key} onClick={() => setPeriod(key)}>{REVIEW_PERIODS[key]}</button>)}</div>
    {failed ? <p role="alert">無法取得平倉紀錄。<button type="button" className="ghost-button" onClick={() => setAttempt((n) => n + 1)}>重試交易檢討</button></p>
      : !view ? <p role="status">統計交易中…</p> : <>
        {data!.capped && <p className="holdings-muted">紀錄較多，每個帳戶只統計最近 500 筆。</p>}
        {!view.markets.length && <p>這段期間沒有平倉紀錄。</p>}
        {view.markets.map((review) => <MarketStats key={review.market} review={review} ready={facts !== null} />)}
        {view.input && (isAdmin ? <AiReview key={reviewHash(view.input)} context={context} input={view.input} labels={view.labels} />
          : <p className="holdings-muted">AI 檢討僅限管理員使用。</p>)}
      </>}
  </>;
}

/** Nothing is fetched until the owner opens the section; the AI runs only from its own button. */
export function TradeReview({ context, accounts }: { context: string; accounts: HoldingAccount[] }) {
  const [open, setOpen] = useState(false);
  if (!accounts.length) return null;
  return <details className="trade-review" role="group" aria-label="交易檢討" onToggle={(event) => {
    if (event.target === event.currentTarget) setOpen(event.currentTarget.open);
  }}><summary>交易檢討</summary>{open && <ReviewBody context={context} accounts={accounts} />}</details>;
}
