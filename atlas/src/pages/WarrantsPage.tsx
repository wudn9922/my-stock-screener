import { displayTicker, formatPrice } from '../ui/format';
import { useEffect, useMemo, useState } from 'react';
import { usePageActive } from '../app/pageActivity';
import type { PageProps } from './pageProps';
import { SymbolSearch } from '../ui/SymbolSearch';
import { currentWarrantQuotes, filterWarrants, loadWarrants, sortWarrants, spreadPercent, underlyingPattern, warrantDate, warrantSpreadIsAbnormal, warrantBookSummary, warrantIssuerName, warrantMasterNeedsUpdate, warrantQuoteScope, warrantTradingDays, WARRANT_BATCH, WARRANT_WIDE_SPREAD_PERCENT, type WarrantQuote } from '../report/warrants';
import { useWarrantQuotes } from './useWarrantQuotes';
import { currentWarrantList, nextWarrantListAttempt, type WarrantListResult } from './warrantListState';
import './warrants.css';

const quantity = (value?: number | null) => value == null ? '—' : Math.trunc(value).toLocaleString('zh-TW');
const taiwanIndices = [{ symbol: '^TWII', name: '加權指數' }, { symbol: '^TWOII', name: '櫃買指數' }];

const timeText = (value: number | null | undefined) => value == null ? '—' : new Date(value * 1000).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei', hour12: false });
const statusText: Record<WarrantQuote['status'], string> = {
  available: '有掛單', no_book: '無掛單', no_quote: '無報價', stale: '過期報價', source_unavailable: '來源暫不可用',
};

const failureText: Record<NonNullable<WarrantQuote['reason']>, string> = {
  timeout: '證交所回應逾時',
  queue_timeout: '報價請求排隊逾時',
  http_error: '證交所回傳錯誤',
  parse_error: '無法解析證交所報價',
  network_error: '無法連線至證交所',
};

function ExpiryBound({ label, value, invalid, commit }: {
  label: string; value: string; invalid: boolean; commit: (next: string) => void;
}) {
  // Let the native segmented editor keep its draft while the quote clock ticks.
  // Pickers may commit on input, change, or when focus leaves the field.
  const read = (input: HTMLInputElement) => { if (input.value !== value) commit(input.value); };
  return <label>{label}<input type="date" defaultValue="" aria-invalid={invalid || undefined}
    aria-describedby={invalid ? 'warrant-date-range-error' : undefined}
    onInput={e => read(e.currentTarget)} onChange={e => read(e.currentTarget)} onBlur={e => read(e.currentTarget)} /></label>;
}

export default function WarrantsPage({ symbol = '2330.TW', navigate }: PageProps & { symbol?: string }) {
  const active = usePageActive();
  const [loaded, setLoaded] = useState<WarrantListResult | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [type, setType] = useState<'' | 'call' | 'put'>('');
  const [dateReset, setDateReset] = useState(0);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [inputError, setInputError] = useState('');
  const [knownTarget, setKnownTarget] = useState<{ symbol: string; name: string }>();
  const targetName = taiwanIndices.find(index => index.symbol === symbol)?.name
    ?? (knownTarget?.symbol === symbol ? knownTarget.name : null);
  useEffect(() => {
    if (!active || targetName) return;
    let ignore = false;
    void import('../app/dataSources').then(({ searchStocks }) => searchStocks(displayTicker(symbol), 10, { includeTaiwanFunds: true }))
      .then(rows => {
        const match = rows.find(item => item.symbol === symbol);
        if (!ignore && match) setKnownTarget({ symbol, name: match.name });
      }).catch(() => undefined);
    return () => { ignore = true; };
  }, [symbol, active, targetName]);
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void loadWarrants(symbol, controller.signal).then(file => {
      if (!controller.signal.aborted) setLoaded({ symbol, attempt, file });
    }).catch(error => {
      if (!controller.signal.aborted) setLoaded({ symbol, attempt, file: null, error: error instanceof Error ? error.message : '權證清單載入失敗' });
    });
    return () => controller.abort();
  }, [symbol, active, attempt]);
  // The new attempt is loading immediately, before its effect starts. Old errors
  // (and old symbols) cannot supply the list or start a quote scan.
  const current = currentWarrantList(loaded, symbol, attempt);
  const file = current?.file ?? null;
  const today = warrantDate(Date.now());
  const invalidDateRange = !!from && !!to && from > to;
  // An inverted range is invalid input, not a verified empty set. Disable the
  // quote scan even if the master file arrives or a previous scan is running.
  const filtered = useMemo(() => invalidDateRange ? [] : filterWarrants(file?.warrants ?? [], type, from, to, today),
    [file, type, from, to, today, invalidDateRange]);
  const { page: pageOffset, pages, pageOnly, targets } = useMemo(() => warrantQuoteScope(filtered, offset), [filtered, offset]);
  const key = useMemo(() => targets.map(row => row.symbol).join(','), [targets]);
  const scopeId = JSON.stringify([symbol, type, from, to, pageOnly ? pageOffset : null, key]);
  const { access, now, scan, refresh, continueScan } = useWarrantQuotes(active && !invalidDateRange, key, scopeId);
  const quotes = useMemo(() => currentWarrantQuotes(scan?.samples ?? {}, now), [scan, now]);
  const books = Object.values(quotes);
  const snapshotTime = books.find(book => book.snapshot)?.quoteTime;
  const { twoSided, oneSided, comparable, abnormal } = warrantBookSummary(books);
  const guest = access.status === 'signed-out';
  const ranked = useMemo(() => sortWarrants(targets, quotes), [targets, quotes]);
  const rows = pageOnly ? ranked : ranked.slice(pageOffset * WARRANT_BATCH, (pageOffset + 1) * WARRANT_BATCH);
  const rankingStatus = !scan ? null
    : scan.paused ? '連續兩批都未取得來源結果，已暫停報價查詢；這不代表權證沒有掛單。'
    : scan.loading ? '分批載入中，排序尚未完成'
    : scan.received < targets.length ? '部分報價暫不可用，排序涵蓋已取得的結果'
    : !comparable ? (pageOnly ? '本頁目前沒有可比較的雙邊價差。' : '目前沒有可比較的雙邊價差。')
    : pageOnly ? '本頁正常價差由小至大排序，價差異常置後。' : '全部結果已查詢，依目前可比較價差率排序';
  return <div className="page warrants-page">
    <h2>權證清單與報價</h2>
    <section className="card warrants-controls" aria-label="權證篩選">
      <p>標的：<b>{targetName ? `${targetName} ${displayTicker(symbol)}` : displayTicker(symbol)}</b></p>
      <SymbolSearch mode="dropdown" includeTaiwanFunds inputLabel="權證標的搜尋" inputPlaceholder="輸入台股代號或名稱" showShortcut={false} localSymbols={taiwanIndices} onSelect={result => {
        if (!underlyingPattern.test(result.symbol)) { setInputError('請選擇上市、上櫃或台灣指數標的'); return; }
        setInputError(''); setOffset(0);
        if (result.kind !== 'direct') setKnownTarget({ symbol: result.symbol, name: result.name });
        navigate({ page: 'warrants', symbol: result.symbol });
      }} />
      {inputError && <p role="alert">{inputError}</p>}
      <div className="warrant-filters">
        <label>認購／認售<select value={type} onChange={event => { setType(event.target.value as typeof type); setOffset(0); }}>
          <option value="">全部</option><option value="call">認購</option><option value="put">認售</option>
        </select></label>
        <ExpiryBound key={`from-${dateReset}`} label="到期日自" value={from} invalid={invalidDateRange} commit={next => { setFrom(next); setOffset(0); }} />
        <ExpiryBound key={`to-${dateReset}`} label="到期日至" value={to} invalid={invalidDateRange} commit={next => { setTo(next); setOffset(0); }} />
      </div>
      {invalidDateRange && <>
        <p id="warrant-date-range-error" role="alert">開始日期不可晚於結束日期。</p>
        <button type="button" className="ghost-button" onClick={() => { setFrom(''); setTo(''); setDateReset(n => n + 1); setOffset(0); }}>清除到期日</button>
      </>}
    </section>
    {invalidDateRange ? null : !current ? <p role="status">載入官方權證清單…</p> : current.error ? <p role="alert">{current.error} <button type="button" onClick={() => setAttempt(value => nextWarrantListAttempt(value, attempt))}>重試</button></p> : !file ? <p>此標的沒有官方權證清單。</p> : <>
      <p className="muted">交易所主檔出表日 上市 {file.asOf.TWSE} · 上櫃 {file.asOf.TPEx}。{warrantMasterNeedsUpdate(file.asOf, now) && '主檔日期早於最近已收盤交易日，最新掛牌可能尚未納入。'}</p>
      <p>符合 {filtered.length.toLocaleString()} 檔。{pageOnly && !guest ? '清單依代號分頁，只比較本頁價差，不是全部權證排名。' : comparable ? '正常雙邊價差率由小至大排序，價差異常置後。' : '目前依權證代號排序。'}</p>
      {key && <div className="warrant-coverage">
        <div role="status">
          {guest ? '登入後可查看買賣價與價差率。' : <>
            {scan ? <>
              <p>{pageOnly ? '本頁' : ''}已查詢 {scan.attempted.toLocaleString()}／{targets.length.toLocaleString()} 檔 · {scan.received.toLocaleString()} 檔有來源結果 · {comparable.toLocaleString()} 檔可比較 · 雙邊掛價 {twoSided.toLocaleString()} · 單邊 {oneSided.toLocaleString()}{abnormal > 0 && ` · 價差異常 ${abnormal.toLocaleString()}`}</p>
              <p>{rankingStatus}</p>
            </> : access.status !== 'quota' && '載入最佳買賣價…'}
          </>}
        </div>
        {scan?.lastAsOf && <p className="muted">證交所 MIS · {snapshotTime != null ? `收盤快照 · 報價時間（台北）${timeText(snapshotTime)}` : scan.session === 'regular' ? '交易時段即時掛價' : '非交易時段／收盤快照未取得'} · 更新時間（台北）{timeText(scan.firstAsOf)}{scan.firstAsOf !== scan.lastAsOf ? ` 至 ${timeText(scan.lastAsOf)}` : ''}</p>}
        {access.status === 'ready' && scan?.paused && <button type="button" className="ghost-button" onClick={continueScan}>從下一批繼續查詢</button>}
        {access.status === 'ready' && scan && (!scan.loading || scan.paused) && <button className="ghost-button" onClick={refresh}>重新整理報價</button>}
      </div>}
      <div className="warrant-paging">
        <button className="ghost-button" disabled={pageOffset === 0} onClick={() => setOffset(pageOffset - 1)}>上一頁</button>
        <span>{filtered.length ? pageOffset + 1 : 0} / {pages}</span>
        <button className="ghost-button" disabled={(pageOffset + 1) * WARRANT_BATCH >= filtered.length} onClick={() => setOffset(pageOffset + 1)}>下一頁</button>
      </div>
      {!rows.length && <p>沒有符合條件的權證。</p>}
      <div className="warrant-list" aria-label="權證清單">
        {rows.map(row => {
          const q = quotes[row.symbol];
          const book = q?.status === 'available' ? q : undefined;
          const spread = spreadPercent(q);
          const wideSpread = warrantSpreadIsAbnormal(q);
          const sessions = warrantTradingDays(row.lastTradingDate, today);
          return <article className="card warrant-row" key={row.symbol} aria-label={row.symbol}>
            <header><b>{row.code} {row.name}</b><span>{row.type === 'call' ? '認購' : '認售'} · {row.market === 'TWSE' ? '上市' : '上櫃'}</span></header>
            {!guest && <dl className="warrant-book">
              <div><dt>最佳買價</dt><dd>{formatPrice(book?.bid, 2)}</dd></div><div><dt>最佳賣價</dt><dd>{formatPrice(book?.ask, 2)}</dd></div>
              <div><dt>價差率</dt><dd>{spread === null ? '—' : spread.toFixed(2) + '%'}{wideSpread && <small className="warrant-spread-warning">價差異常</small>}</dd></div>
            </dl>}
            <dl className="warrant-details">
              <div><dt>履約價</dt><dd>{formatPrice(row.strikePrice, 2)}</dd></div><div><dt>行使比例</dt><dd>{row.exerciseRatio === null ? '—' : formatPrice(row.exerciseRatio, 3)}</dd></div>
              <div><dt>到期日</dt><dd>{row.expiryDate}</dd></div><div><dt>最後交易日</dt><dd>{row.lastTradingDate}{sessions !== null && <small className="warrant-session-count">可交易 {sessions} 天（含今日交易日）</small>}</dd></div>
              <div><dt>發行商</dt><dd>{warrantIssuerName(row.issuer)}</dd></div>{!guest && <div><dt>買量／賣量</dt><dd>{quantity(book?.bidSize)}／{quantity(book?.askSize)}</dd></div>}
            </dl>
            {!q?.snapshot && <p className="muted">{guest ? '買賣報價需登入' : q ? <>{q.status === 'source_unavailable' && q.reason ? failureText[q.reason] : statusText[q.status]}{q.quoteTime != null && <> · {timeText(q.quoteTime)}</>}</> : '尚未取得報價'}</p>}
          </article>;
        })}
      </div>
      <p className="muted">價差率 =（最佳賣價 − 最佳買價）÷ 買賣中間價 × 100%。單邊、過期、交叉掛價或價差高於 {WARRANT_WIDE_SPREAD_PERCENT}% 不計入正常比較。</p>
    </>}
  </div>;
}
