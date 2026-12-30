import { displayTicker, formatPercent, formatPrice } from '../ui/format';
import { useEffect, useMemo, useState } from 'react';
import { usePageActive } from '../app/pageActivity';
import { getStorageContextKey } from '../auth/storage';
import { marketCalendar } from '../market-data/MarketCalendar';
import type { Quote } from '../market-data/MarketDataProvider';
import type { PageProps } from './pageProps';
import { HelpDisclosure } from '../ui/HelpDisclosure';
import { SymbolSearch } from '../ui/SymbolSearch';
import { currentWarrantQuotes, filterWarrants, filterWarrantSpreads, loadWarrants, sortWarrants, spreadAmount, spreadPercent, underlyingPattern, warrantDate, warrantIssuerName, warrantCompletedDay, warrantMasterNeedsUpdate, warrantQuoteScope, warrantCandidates, warrantMoneyness, warrantBookSummary, warrantSpreadIsAbnormal, WARRANT_GROUP_MAX, WARRANT_PAGE_SIZE, WARRANT_WIDE_SPREAD_PERCENT, type WarrantQuote, type WarrantSort } from '../report/warrants';
import { warrantObservedPrice, warrantReportClose, type WarrantPrice } from '../report/warrantUnderlying';
import { useWarrantQuotes } from './useWarrantQuotes';
import { currentWarrantList, nextWarrantListAttempt, type WarrantListResult } from './warrantListState';
import './warrants.css';

const quantity = (value?: number | null) => value == null ? '—' : Math.trunc(value).toLocaleString('zh-TW');
const remainingSessions = [10, 20, 30, 60, 90, 120, 150, 180, 210, 240];
const spreadLimits = [1, 2, 3, 5, 10, WARRANT_WIDE_SPREAD_PERCENT];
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

export default function WarrantsPage({ symbol = '2330.TW', navigate, report }: PageProps & { symbol?: string }) {
  const active = usePageActive();
  const [loaded, setLoaded] = useState<WarrantListResult | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [type, setType] = useState<'' | 'call' | 'put'>('');
  const [dateReset, setDateReset] = useState(0);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [inputError, setInputError] = useState('');
  const [minimum, setMinimum] = useState(30);
  const [sort, setSort] = useState<WarrantSort>('spread-percent');
  const [spreadLimit, setSpreadLimit] = useState<number | null>(null);
  const [distance, setDistance] = useState<number | null>(20);
  const [now, setNow] = useState(Date.now);
  const [calendarDay, setCalendarDay] = useState<string>();
  const context = getStorageContextKey();
  const [underlying, setUnderlying] = useState<{ symbol: string; context: string; quote: Quote | null }>();
  const today = warrantDate(now);
  useEffect(() => {
    if (!active) return;
    const interval = setInterval(() => setNow(Date.now()), 1_000);
    return () => clearInterval(interval);
  }, [active]);
  useEffect(() => {
    if (!active) return;
    let ignore = false;
    void marketCalendar.ensure(Date.now()).then(() => { if (!ignore) setCalendarDay(today); });
    return () => { ignore = true; };
  }, [active, today]);
  useEffect(() => {
    if (!active) return;
    const request = new AbortController();
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(8_000)]);
    void import('../app/dataSources').then(({ getUnarchivedQuote }) => getUnarchivedQuote(symbol, signal)).then(quote => {
      if (!request.signal.aborted && getStorageContextKey() === context) setUnderlying({ symbol, context, quote });
    }).catch(() => {
      if (!request.signal.aborted && getStorageContextKey() === context) setUnderlying({ symbol, context, quote: null });
    });
    return () => request.abort();
  }, [active, symbol, context, today]);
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
  const invalidDateRange = !!from && !!to && from > to;
  const calendarPending = calendarDay !== today;
  const todaySession = marketCalendar.sessionForDate('TW', today);
  const calendarKnown = todaySession !== undefined;
  const includeToday = !!todaySession && now < todaySession.close * 1000;
  const priceLoaded = underlying?.symbol === symbol && underlying.context === context;
  const observed = priceLoaded ? underlying.quote : null;
  const completedDay = useMemo(() => warrantCompletedDay(Date.now()), [today, calendarDay, includeToday]);
  const quoted = warrantObservedPrice(symbol, observed, now, completedDay);
  const reportPrice = useMemo(() => report.status === 'ok' ? warrantReportClose(report.report, symbol, completedDay, Date.now()) : null,
    [report, symbol, completedDay]);
  const [archive, setArchive] = useState<{ symbol: string; day: string; price: WarrantPrice | null }>();
  const archiveNeeded = !calendarPending && !!completedDay && !!file?.warrants.length && priceLoaded && !quoted && !reportPrice;
  useEffect(() => {
    if (!active || !archiveNeeded || !completedDay) return;
    const controller = new AbortController();
    void import('../app/dataSources').then(({ getWarrantArchivedClose }) => getWarrantArchivedClose(symbol, completedDay, controller.signal))
      .catch(() => null).then(value => {
        if (!controller.signal.aborted) setArchive({ symbol, day: completedDay,
          price: value === null ? null : { price: value, day: completedDay, basis: 'archive-close' } });
      });
    return () => controller.abort();
  }, [active, archiveNeeded, completedDay, symbol]);
  const archiveLoaded = archive?.symbol === symbol && archive.day === completedDay;
  const basis = quoted ?? reportPrice ?? (archiveLoaded ? archive.price : null);
  const price = basis?.price ?? null;
  const candidateRows = useMemo(() => invalidDateRange ? [] : filterWarrants(file?.warrants ?? [], type, from, to, today),
    [file, type, from, to, today, invalidDateRange]);
  const { included: filtered, targets, days, confirmedMinimum, unknownDays, unknownStrike } = useMemo(() => warrantCandidates(calendarPending ? [] : candidateRows, {
    price, maxDistance: distance, minimum, today, includeToday,
  }), [candidateRows, price, distance, minimum, today, calendarPending, includeToday]);
  // Resolve the underlying before a quote scan. A late report/quote must not trigger two private scans.
  const filtersPending = calendarPending || !priceLoaded || (!basis && report.status === 'loading') || (archiveNeeded && !archiveLoaded);
  const key = useMemo(() => filtersPending ? '' : targets.map(row => row.symbol).join(','), [targets, filtersPending]);
  const scopeId = JSON.stringify([symbol, type, from, to, minimum, distance, today, key]);
  const { access, scan, until, refresh, cancel } = useWarrantQuotes(active && !invalidDateRange, key, scopeId);
  const quotes = useMemo(() => currentWarrantQuotes(calendarPending ? {} : scan?.samples ?? {}, now), [scan, now, calendarPending]);
  const books = Object.values(quotes);
  const snapshotTime = books.find(book => book.snapshot)?.quoteTime;
  const { twoSided, oneSided, comparable, abnormal } = warrantBookSummary(books);
  const guest = access.status === 'signed-out';
  const quoteAccess = access.status === 'ready' || access.status === 'quota';
  const effectiveSort = !quoteAccess && (sort === 'spread-percent' || sort === 'spread-amount') ? 'symbol' : sort;
  const effectiveSpreadLimit = quoteAccess ? spreadLimit : null;
  const ranked = useMemo(() => sortWarrants(filterWarrantSpreads(filtered, quotes, effectiveSpreadLimit), quotes, effectiveSort),
    [filtered, quotes, effectiveSort, effectiveSpreadLimit]);
  const { page: pageOffset, pages } = warrantQuoteScope(ranked, offset);
  const rows = ranked.slice(pageOffset * WARRANT_PAGE_SIZE, (pageOffset + 1) * WARRANT_PAGE_SIZE);
  const rankingStatus = !scan ? null
    : scan.status === 'busy' ? '報價來源忙碌，請稍後重試'
    : scan.status === 'cancelled' ? '已取消查詢，保留本次已取得的報價。'
    : scan.status === 'loading' ? '分批查詢中，排序涵蓋已取得的報價。'
    : !comparable ? '目前沒有可比較的雙邊價差。'
    : null;
  const capped = filtered.length > targets.length;
  const targetSymbols = useMemo(() => new Set(targets.map(row => row.symbol)), [targets]);
  return <div className="page warrants-page">
    <h2>權證清單與報價</h2>
    {!invalidDateRange && !current && <p role="status">載入官方權證清單…</p>}
    <section className="card warrants-controls" aria-label="權證篩選">
      <p>標的：<b>{targetName ? `${targetName} ${displayTicker(symbol)}` : displayTicker(symbol)}</b></p>
      <SymbolSearch mode="dropdown" includeTaiwanFunds inputLabel="權證標的搜尋" inputPlaceholder="輸入台股代號或名稱" showShortcut={false} localSymbols={taiwanIndices} onSelect={result => {
        if (!underlyingPattern.test(result.symbol)) { setInputError('請選擇上市、上櫃或台灣指數標的'); return; }
        setInputError(''); setOffset(0);
        if (result.kind !== 'direct') setKnownTarget({ symbol: result.symbol, name: result.name });
        navigate({ page: 'warrants', symbol: result.symbol });
      }} />
      {inputError && <p role="alert">{inputError}</p>}
      <p className="muted">{filtersPending ? '正在確認標的價格與交易日曆…' : !basis
        ? '暫無可核實的標的最新價，已停用價內外程度篩選。'
        : basis.basis === 'quote' ? `標的價 ${formatPrice(basis.price, 2)} · 盤中報價 · 資料日 ${basis.day}`
        : `標的價 ${formatPrice(basis.price, 2)} · 依 ${basis.day.slice(5).replace('-', '/')} 收盤價（${basis.basis === 'report-close' ? '日報' : basis.basis === 'archive-close' ? '日 K 封存' : '收盤報價'}） · 資料日 ${basis.day}`}</p>
      <div className="warrant-filters">
        <label>認購／認售<select value={type} onChange={event => { setType(event.target.value as typeof type); setOffset(0); }}>
          <option value="">全部</option><option value="call">認購</option><option value="put">認售</option>
        </select></label>
        <label>剩餘可交易天數<select value={minimum} onChange={event => { setMinimum(Number(event.target.value)); setOffset(0); }}>
          <option value={0}>不限制</option>{remainingSessions.map(value => <option key={value} value={value}>至少 {value} 個交易日</option>)}
        </select></label>
        <label>價內外程度<select disabled={price === null || filtersPending} value={distance ?? ''} onChange={event => {
          setDistance(event.target.value === '' ? null : Number(event.target.value)); setOffset(0);
        }}>
          <option value="">不限制</option>{[5, 10, 20, 30, 50].map(value => <option key={value} value={value}>±{value}%</option>)}
        </select></label>
        <label>排序方式<select value={effectiveSort} onChange={event => { setSort(event.target.value as WarrantSort); setOffset(0); }}>
          <option value="spread-percent" disabled={!quoteAccess}>買賣價差率（小到大）</option>
          <option value="spread-amount" disabled={!quoteAccess}>買賣價差（小到大）</option>
          <option value="trading-end-asc">最後交易日（近到遠）</option>
          <option value="trading-end-desc">最後交易日（遠到近）</option>
          <option value="symbol">權證代號</option>
        </select></label>
        <label>買賣價差率上限<select disabled={!quoteAccess} value={effectiveSpreadLimit ?? ''} onChange={event => {
          setSpreadLimit(event.target.value === '' ? null : Number(event.target.value)); setOffset(0);
        }}>
          <option value="">不限制</option>{spreadLimits.map(value => <option key={value} value={value}>最多 {value}%</option>)}
        </select></label>
        <ExpiryBound key={`from-${dateReset}`} label="到期日自" value={from} invalid={invalidDateRange} commit={next => { setFrom(next); setOffset(0); }} />
        <ExpiryBound key={`to-${dateReset}`} label="到期日至" value={to} invalid={invalidDateRange} commit={next => { setTo(next); setOffset(0); }} />
      </div>
      {invalidDateRange && <>
        <p id="warrant-date-range-error" role="alert">開始日期不可晚於結束日期。</p>
        <button type="button" className="ghost-button" onClick={() => { setFrom(''); setTo(''); setDateReset(n => n + 1); setOffset(0); }}>清除到期日</button>
      </>}
    </section>
    {invalidDateRange || !current ? null : current.error ? <p role="alert">{current.error} <button type="button" onClick={() => setAttempt(value => nextWarrantListAttempt(value, attempt))}>重試</button></p> : !file ? <p>此標的沒有官方權證清單。</p> : <>
      <div className="warrant-summary">
        <div className="muted warrant-source">
          <p>交易所主檔出表日 上市 {file.asOf.TWSE} · 上櫃 {file.asOf.TPEx}。{file.asOf.TWSE < file.asOf.TPEx && '上市主檔尚未更新，仍以上方上市出表日為準。'}{warrantMasterNeedsUpdate(file.asOf, now) && '主檔日期早於最近一次排程通常可取得的版本，最新掛牌可能尚未納入。'}</p>
          <HelpDisclosure label="查詢與報價說明">
            <p>主檔：週一至週五 20:24（台北時間）排程核對；交易所尚未出新檔或來源暫時無法取得時，保留上次公布版本。</p>
            <p>一次最多查 {WARRANT_GROUP_MAX} 檔，優先查最接近價平、再按剩餘交易日較多的權證；依價差排序時只比較已查到雙邊掛價的權證，並跨頁排序。未查不代表沒有掛牌或掛價。</p>
            {scan && <p>本次查詢：{scan.received.toLocaleString()} 檔有來源結果 · 雙邊掛價 {twoSided.toLocaleString()} · 單邊 {oneSided.toLocaleString()}{scan.lastAsOf && <> · 更新時間（台北）{timeText(scan.firstAsOf)}{scan.firstAsOf !== scan.lastAsOf ? ` 至 ${timeText(scan.lastAsOf)}` : ''}</>}</p>}
            <p>價差率 =（最佳賣價 − 最佳買價）÷ 買賣中間價 × 100%。單邊、過期、交叉掛價或價差高於 {WARRANT_WIDE_SPREAD_PERCENT}% 的掛價不計入正常比較。</p>
          </HelpDisclosure>
        </div>
        <div className="warrant-result">
          {filtersPending ? <p role="status">確認篩選條件後再查詢報價…</p> : <>
            <p>符合 {filtered.length.toLocaleString()} 檔{capped ? (scan?.attempted === targets.length
              ? `，已查前 ${targets.length} 檔` : `，最多查前 ${targets.length} 檔`) : ''}。</p>
            {effectiveSpreadLimit !== null && <p className="muted">已確認雙邊掛價且價差率 ≤ {effectiveSpreadLimit}%：{quantity(ranked.length)} 檔（還沒查到報價的不列入）。</p>}
            {!calendarKnown && minimum > 0 && <p className="muted">暫無可核實的台灣交易日曆，已排除無法確認剩餘交易日的權證；可選「不限制」查看清單。</p>}
            {calendarKnown && unknownDays > 0 && <p className="muted">{unknownDays.toLocaleString()} 檔無法確認符合剩餘交易日門檻，已排除。</p>}
            {unknownStrike > 0 && <p className="muted">{unknownStrike.toLocaleString()} 檔缺履約價，未套入價內外篩選。</p>}
          </>}
          {key && <div className="warrant-coverage">
            <div role="status">
              {guest ? '登入後可查看買賣價與價差率。' : access.status === 'pending' ? '正在確認行情登入狀態…' : scan ? <>
                <p>已查 {scan.attempted.toLocaleString()}／{targets.length.toLocaleString()} · {comparable.toLocaleString()} 檔可比較{scan.received < scan.attempted && ` · ${(scan.attempted - scan.received).toLocaleString()} 檔沒有回應`}{abnormal > 0 && ` · 價差異常 ${abnormal.toLocaleString()}`}</p>
                {rankingStatus && <p>{rankingStatus}</p>}
                {scan.status === 'complete' && until !== undefined && now > until && <p>查詢已超過 60 秒，按「重新整理報價」更新。</p>}
              </> : access.status === 'ready' ? '載入最佳買賣價…' : null}
              {access.status === 'quota' && <p>{access.message ?? '目前無法查詢報價，請稍後重試。'}</p>}
            </div>
            {scan?.lastAsOf && <p className="muted">證交所 MIS · {snapshotTime != null ? `收盤快照 · 報價時間（台北）${timeText(snapshotTime)}` : scan.session === 'regular' ? '交易時段即時掛價' : '非交易時段／收盤快照未取得'}{snapshotTime == null && ` · 更新時間（台北）${timeText(scan.lastAsOf)}`}</p>}
            {scan?.status === 'loading' && <button type="button" className="ghost-button" onClick={cancel}>取消查詢</button>}
            {scan && scan.status !== 'loading' && <button type="button" className="ghost-button" disabled={access.status !== 'ready'} onClick={() => { setOffset(0); refresh(); }}>重新整理報價</button>}
          </div>}
        </div>
      </div>
      <div className="warrant-paging">
        <button className="ghost-button" disabled={pageOffset === 0} onClick={() => setOffset(pageOffset - 1)}>上一頁</button>
        <span>{ranked.length ? pageOffset + 1 : 0} / {pages}</span>
        <button className="ghost-button" disabled={(pageOffset + 1) * WARRANT_PAGE_SIZE >= ranked.length} onClick={() => setOffset(pageOffset + 1)}>下一頁</button>
      </div>
      {!filtersPending && !rows.length && <p>{filtered.length > 0 && effectiveSpreadLimit !== null
        ? '目前沒有已取得的雙邊掛價符合價差率上限。' : '沒有符合條件的權證。'}</p>}
      <div className="warrant-list" aria-label="權證清單" data-quotes={guest ? undefined : ''}>
        {/* Column names of the wide-screen table; each row keeps its own labels for smaller screens and screen readers. */}
        {rows.length > 0 && <div className="warrant-columns" aria-hidden="true">
          {['權證', ...(guest ? [] : ['最佳買價', '最佳賣價', '價差率']), '履約價', '行使比例', '到期日', '最後交易日', '價內外程度', '發行商',
            ...(guest ? [] : ['買量／賣量', '買賣價差（元）'])].map(name => <span key={name}>{name}</span>)}
        </div>}
        {rows.map(row => {
          const q = quotes[row.symbol];
          const book = q?.status === 'available' ? q : undefined;
          const spread = spreadPercent(q);
          const difference = spreadAmount(q);
          const sessions = days.get(row.lastTradingDate);
          const dayCount = sessions ?? confirmedMinimum.get(row.lastTradingDate);
          const moneyness = warrantMoneyness(price, row.strikePrice, row.type);
          return <article className="card warrant-row" key={row.symbol} aria-label={row.symbol}>
            <header><b>{row.code} {row.name}</b><span>{row.type === 'call' ? '認購' : '認售'} · {row.market === 'TWSE' ? '上市' : '上櫃'}</span></header>
            {!guest && <dl className="warrant-book">
              <div><dt>最佳買價</dt><dd>{formatPrice(book?.bid, 2)}</dd></div><div><dt>最佳賣價</dt><dd>{formatPrice(book?.ask, 2)}</dd></div>
              <div><dt>價差率</dt><dd>{spread === null ? '—' : spread.toFixed(2) + '%'}{warrantSpreadIsAbnormal(q) && <small className="warrant-spread-warning">價差異常</small>}</dd></div>
            </dl>}
            <dl className="warrant-details">
              <div><dt>履約價</dt><dd>{formatPrice(row.strikePrice, 2)}</dd></div><div><dt>行使比例</dt><dd>{row.exerciseRatio === null ? '—' : formatPrice(row.exerciseRatio, 3)}</dd></div>
              <div><dt>到期日</dt><dd>{row.expiryDate}</dd></div><div><dt>最後交易日</dt><dd>{row.lastTradingDate}{dayCount != null && <small className="warrant-session-count">可交易 {dayCount.toLocaleString('zh-TW')}{sessions == null ? '+' : ''} 天{includeToday && '（含今日交易日）'}</small>}</dd></div>
              <div><dt>價內外程度</dt><dd>{formatPercent(moneyness, 1)}</dd></div><div><dt>發行商</dt><dd>{warrantIssuerName(row.issuer)}</dd></div>{!guest && <div><dt>買量／賣量</dt><dd>{quantity(book?.bidSize)}／{quantity(book?.askSize)}</dd></div>}
              {quoteAccess && <div><dt>買賣價差（元）</dt><dd>{formatPrice(difference, 2)}</dd></div>}
            </dl>
            {!q?.snapshot && <p className={guest ? 'muted warrant-guest-note' : 'muted'}>{guest ? '買賣報價需登入' : access.status === 'pending' ? '正在確認行情登入狀態' : q ? <>{q.status === 'source_unavailable' && q.reason ? failureText[q.reason] : statusText[q.status]}{q.quoteTime != null && <> · {timeText(q.quoteTime)}</>}</> : capped && !targetSymbols.has(row.symbol) ? '超出本輪查詢上限，未查報價' : '尚未取得報價'}</p>}
          </article>;
        })}
      </div>
    </>}
  </div>;
}
