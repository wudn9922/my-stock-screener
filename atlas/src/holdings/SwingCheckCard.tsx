import { readDecisionDividends, usesUsDecisionDividends, type DividendReceipt } from '../market-data/usDecisionDividends';
import { useEffect, useMemo, useRef, useState } from 'react';
import { getDailyBarResult, marketProvider } from '../app/dataSources';
import { LIVE_INTERVAL_MS } from '../market-data/LiveQuotes';
import type { BarResult } from '../market-data/MarketDataProvider';
import { marketCalendar } from '../market-data/MarketCalendar';
import { loadSymbolCatalog } from '../market-data/SymbolCatalog';
import { latestCompletedSession } from '../risk/entrySources';
import { priceText } from '../risk/EntryPlanCard';
import { formatAmount, type Holding, type HoldingQuote } from './model';
import { cashTimeline, loadSwingCash, type CashBook } from './swingCashEvidence';
import { Signed } from './Signed';
import { sortSwing, swingCheck, swingLevels, swingStateLabels } from './swingCheck';

export interface SwingRow { holding: Holding; quote?: HoldingQuote; name?: string; /** Empty when only one account is shown. */ account: string }

const MAX_LOADING = 4;
/** Daily bars and the finished session per symbol; nothing is requested until `open`. */
function useSwingBars(symbols: string, open: boolean) {
  const [nowMs, setNowMs] = useState<number | null>(null); // null until the trading calendar has been tried
  const [taiwanStocks, setTaiwanStocks] = useState<ReadonlySet<string>>(new Set());
  // Undefined is the single initial lookup, null is a completed, unavailable source.
  const [cash, setCash] = useState<CashBook | null | undefined>(undefined);
  const hasTw = symbols.split(',').some(s => /^\d{4,6}[A-Z]?\.(?:TW|TWO)$/.test(s));
  const [book, setBook] = useState<Record<string, BarResult | null>>({});
  useEffect(() => {
    if (!open) return;
    let active = true;
    const tick = () => {
      const now = Date.now();
      if (hasTw) void loadSwingCash(now).then(doc => { if (active) setCash(doc); });
      void marketCalendar.ensure(now).then(() => { if (active) setNowMs(now); });
    };
    tick();
    void loadSymbolCatalog().then(catalog => {
      if (active) setTaiwanStocks(new Set(catalog.filter(entry => entry.kind === 'stock').map(entry => entry.symbol)));
    }).catch(() => { /* Without a stock classification the stop is shown unrounded. */ });
    const id = window.setInterval(tick, LIVE_INTERVAL_MS);
    return () => { active = false; window.clearInterval(id); };
  }, [open, hasTw]);
  const list = useMemo(() => symbols ? symbols.split(',') : [], [symbols]);
  const [usReceipts, setUsReceipts] = useState<Record<string, DividendReceipt | null>>({});
  const usSymbols = list.filter(usesUsDecisionDividends).join(',');
  // A daily bar may not change on ex-date until the close. Refresh the provider's
  // own cached corporate-event receipt independently while the card is open.
  const interval = nowMs === null ? null : Math.floor(nowMs / 300_000);
  useEffect(() => {
    if (!open || !usSymbols || interval === null) return;
    const abort = new AbortController(), pending = usSymbols.split(',');
    const read = async () => {
      while (pending.length && !abort.signal.aborted) {
        const symbol = pending.shift()!;
        const receipt = await readDecisionDividends(marketProvider(), symbol, abort.signal);
        if (!abort.signal.aborted) setUsReceipts(previous => ({ ...previous, [symbol]: receipt }));
      }
    };
    void Promise.all(Array.from({ length: Math.min(MAX_LOADING, pending.length) }, read));
    return () => abort.abort();
  }, [open, usSymbols, interval]);
  // Read again once a session finishes.
  const sessions = nowMs === null ? null : list.map(symbol => latestCompletedSession(symbol, nowMs)?.day ?? '').join(',');
  // A new run waits for the few reads the previous one still has in flight, so the limit always holds.
  const previousRun = useRef<Promise<unknown>>(Promise.resolve());
  useEffect(() => {
    if (!open || sessions === null) return;
    let active = true, cursor = 0;
    previousRun.current = previousRun.current.then(() => Promise.all(Array.from({ length: Math.min(MAX_LOADING, list.length) }, async () => {
      while (active && cursor < list.length) {
        const symbol = list[cursor++]!;
        const result = await getDailyBarResult(symbol).catch(() => null);
        if (active) setBook(current => ({ ...current, [symbol]: result ?? current[symbol] ?? null }));
      }
    })));
    return () => { active = false; };
  }, [open, list, sessions]);
  return useMemo(() => new Map(nowMs === null ? [] : list.flatMap(symbol => {
    const result = book[symbol];
    if (cash === undefined && /^\d{4,6}[A-Z]?\.(?:TW|TWO)$/.test(symbol)) return [];
    return result === undefined ? [] : [[symbol, swingLevels(symbol, result, latestCompletedSession(symbol, nowMs), nowMs,
      taiwanStocks.has(symbol) ? 'tw-stock' : 'unverified', cashTimeline(cash ?? null, symbol), usReceipts[symbol])] as const];
  })), [list, book, nowMs, taiwanStocks, cash, usReceipts]);
}

export function SwingCheckCard({ rows }: { rows: readonly SwingRow[] }) {
  const [open, setOpen] = useState(false);
  const levels = useSwingBars([...new Set(rows.map(row => row.holding.symbol))].sort().join(','), open);
  const checked = open ? sortSwing(rows.map(row => {
    const level = levels.get(row.holding.symbol);
    return { ...row, check: level ? swingCheck(row.holding, row.quote, level) : null };
  })) : [];
  return <details className="console-card swing-check" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>波段持股檢查</summary>
    <p className="holdings-muted">依近 20 個交易日收盤算參考停損，只上移不下移；跌破可能早於你買進。不是投資建議，損益未扣費稅。</p>
    <ul aria-label="波段持股檢查結果">{checked.map(({ holding, name, account, check }) => {
      const warn = check?.ok && (check.state === 'broken' || check.state === 'near') ? ' swing-warn' : '';
      return <li key={holding.id}>
        <div className="swing-head">
          <span><b>{holding.symbol}</b> <small>{[name, account].filter(Boolean).join(' · ')}</small></span>
          {check?.ok && <span className={'swing-state' + warn}>{swingStateLabels[check.state]}</span>}
        </div>
        {!check ? <small role="status">讀取日 K 中…</small> : !check.ok ? <small>{check.reason}</small> : <>
          <dl>
            <div><dt>現價</dt><dd>{priceText(check.price)}{check.priceDay && <small>{check.priceDay.slice(5).replace('-', '/')} 收盤</small>}</dd></div>
            <div><dt>停損價</dt><dd>{priceText(check.stop)}<small>{Number(check.distancePct) < 0 ? '已低於 ' : '距離 '}{formatAmount(check.distancePct.replace('-', ''))}%</small></dd></div>
            <div><dt>{check.originalStopForProfit ? '原停損價試算損益' : '停損時損益'}（{holding.costCurrency}）</dt><dd><Signed value={check.profit} /><small><Signed value={check.profitPct} percent /></small></dd></div>
          </dl>
          <small>{check.reason}</small>
          {check.notes.map(note => <small key={note} className={warn.trim() || undefined}>{note}</small>)}
        </>}
      </li>;
    })}</ul>
  </details>;
}
