import { getStorageContextKey } from '../auth/storage';
import { SinopacPanel } from './SinopacPanel';
import { STATEMENT_BROKERS, StatementPanel, applyText, marketLabel, type StatementStatus } from './StatementPanel';
import { holdingsContextApi } from './contextApi';
import { lazy, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { listedUsSymbols } from '../app/dataSources';
import { chartList } from '../app/listContext';
import { worldAssetFor } from '../market-data/worldAssets';
import type { PageProps } from '../pages/pageProps';
import { accessState } from '../auth/access';
import { ImportHoldings } from './ImportHoldings';
import { holdingsStore } from './store';
import { loadHoldingQuotes, loadHoldingsDirectory } from './quotes';
import { useHoldingLiveQuotes } from './useHoldingLiveQuotes';
import {
  Money,
  decimalText,
  formatAmount,
  summarizeHoldings,
  valueHolding,
  type FxRate,
  type Holding,
  type HoldingAccount,
  type HoldingQuote,
} from './model';
import type { ImportSymbol } from './import';
import { Signed } from './Signed';
import './holdings.css';
import { MexcPanel } from './MexcPanel';
import { MexcFuturesPanel } from './MexcFuturesPanel';
import { HoldingPosition } from './HoldingPosition';
import { EntryWindow } from '../risk/EntryWindow';
import { validMexcPair } from './mexcPair';
import { holdingChartTarget, mexcChartTarget, targetLabel, type HoldingChartTarget } from './chartTarget';
import { ALL_ACCOUNTS, holdingsViewPreference, resolveView } from './viewPreference';
import { DividendCashflowCard } from './DividendCashflowCard';
import { SwingCheckCard } from './SwingCheckCard';
import { PositionHistory } from './PositionHistory';
import { MexcPrincipal } from './MexcPrincipal';
import { exchangeMetrics } from './mexcMetrics';
import { HoldingsTotals } from './HoldingsTotals';
import { accountPrincipal, adjustedPrincipal, principalByCurrency, sharedCapital, sharesCapital } from './principal';
import { useOwnedCashLedgers } from './useOwnedCashLedgers';
import { PrincipalSummary, PrincipalGroupSummary, PrincipalSettings } from './PrincipalSummary';
import { retainQuotes, retainRates } from './quoteRetention';
import { useFuturesRefresh } from './useFuturesRefresh';
import { mexcStore } from './mexc';
import { refreshMexcCatalog, useMexcCatalog } from './mexcCatalog';
import { completePositions, contractSize, type MexcPosition } from './mexcPositions';
import { HiddenHoldings, VisibilitySettings } from './HoldingsVisibility';
import {
  forgetAccount,
  hiddenReason,
  hide,
  holdingKey,
  holdingsVisibility,
  unhide,
  type HiddenReason,
} from './visibility';

const HoldingEntry = lazy(() => import('../risk/EntrySimulator').then(m => ({ default: m.HoldingEntry })));
const MexcEntry = lazy(() => import('../risk/EntrySimulator').then(m => ({ default: m.MexcEntry })));

const CSV_MARKETS: {
  key: string;
  label: string;
  kind: HoldingAccount['kind'];
  currency: HoldingAccount['currency'];
}[] = [
  { key: 'tw', label: '台股', kind: 'tw-broker', currency: 'TWD' },
  { key: 'us', label: '美股', kind: 'us-broker', currency: 'USD' },
  {
    key: 'crypto',
    label: '加密貨幣',
    kind: 'crypto-exchange',
    currency: 'USDT',
  },
];
const amount = formatAmount;
// The link is scoped to the storage identity, account and broker (new links create a new account id).
const statementResultKey = (context: string, accountId: string, broker: string) => JSON.stringify([context, accountId, broker]);

/** A click never waits longer than this for a public file. */
const soon = <T,>(file: Promise<T>) =>
  Promise.race([file.catch(() => null), new Promise<null>(done => { setTimeout(() => done(null), 3000); })]);

export function HoldingsPanel({ openChart, navigate }: Pick<PageProps, 'openChart' | 'navigate'>) {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot);
  const store = holdingsStore();
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const mexc = mexcStore();
  const mexcSnapshot = useSyncExternalStore(mexc.subscribe, mexc.getSnapshot);
  const visibility = holdingsVisibility();
  const visibilityPreferences = useSyncExternalStore(visibility.subscribe, visibility.getSnapshot);
  const [directory, setDirectory] = useState<ImportSymbol[] | null>(null),
    [directoryError, setDirectoryError] = useState(false),
    [directoryAttempt, setDirectoryAttempt] = useState(0);
  const openRequest = useRef(0);
  useEffect(() => () => { openRequest.current++; }, []);
  const viewStore = holdingsViewPreference();
  const viewPreference = useSyncExternalStore(viewStore.subscribe, viewStore.getSnapshot);
  const [sessionView, setSessionView] = useState<string | undefined>(),
    [draft, setDraft] = useState<HoldingAccount | null>(null),
    [creating, setCreating] = useState(false);
  const [method, setMethod] = useState('csv');
  const [statementBroker, setStatementBroker] = useState('cathay');
  const [statementStatus, setStatementStatus] = useState<StatementStatus | null>(null),
    [statementRefresh, setStatementRefresh] = useState(0);
  // Keep the latest explicit apply/skip result for each link, even across account view changes.
  const [statementResults, setStatementResults] = useState<Record<string, string>>({});
  const rememberStatementResult = (key: string, status: string | null) => {
    setStatementResults((current) => {
      if (status !== null) return { ...current, [key]: status };
      const next = { ...current };
      delete next[key];
      return next;
    });
  };
  const [brokerKey, setBrokerKey] = useState('mexc');
  const [marketKey, setMarketKey] = useState('tw'),
    [name, setName] = useState(''),
    [editing, setEditing] = useState(false),
    [initial, setInitial] = useState<Holding[] | undefined>(),
    [connecting, setConnecting] = useState(false);
  const [message, setMessage] = useState<string | { context: string; accountId: string; text: string }>(''),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  const [{ quotes, retained: retainedQuotes }, setQuoteBook] = useState<{
      quotes: Record<string, HoldingQuote>;
      retained: string[];
    }>({ quotes: {}, retained: [] }),
    [rates, setRates] = useState<FxRate[]>([]),
    [quotesBusy, setQuotesBusy] = useState(false);
  const [net, setNet] = useState(false),
    [discount, setDiscount] = useState('1'),
    [sort, setSort] = useState<'value' | 'profit' | 'percent'>('value');
  useEffect(() => {
    void store.reload();
  }, [store]);
  useEffect(() => {
    void mexc.load();
  }, [mexc]);
  useEffect(() => {
    let active = true;
    void loadHoldingsDirectory()
      .then((rows) => {
        if (active) {
          setDirectory(rows);
          setDirectoryError(!rows.length);
        }
      })
      .catch(() => {
        if (active) setDirectoryError(true);
      });
    return () => {
      active = false;
    };
  }, [directoryAttempt]);
  const { document } = snapshot;
  // A connected exchange can have an empty local holdings array before its snapshot imports.
  // Reload still checks its account revision while the user is editing a linked cost.
  const canReloadPositions = !!snapshot.error || document.accounts.some(entry =>
    entry.holdings.length > 0 || mexcSnapshot.state.connections.some(connection => connection.accountId === entry.account.id),
  );
  const view = resolveView(
    document.accounts.map((entry) => entry.account.id),
    viewPreference.view,
    sessionView,
  );
  // `selected` is the single account being viewed; undefined in 全部帳號, where account-level tools are hidden.
  const selected = document.accounts.find((entry) => entry.account.id === view);
  useFuturesRefresh(
    mexc,
    mexcSnapshot.state.connections
      .map((c) => c.accountId)
      .sort()
      .join(','),
    snapshot.loading || mexcSnapshot.loading || !!snapshot.error,
    Object.values(mexcSnapshot.futuresUpdatedAt).join(','),
    selected?.account.id,
  );
  const symbols = [...new Set(document.accounts.flatMap((entry) => entry.holdings.map((h) => h.symbol)))]
    .sort()
    .join(',');
  // Contract equity is converted with the same rates, even when nothing is held in spot.
  const needsRates = mexcSnapshot.state.connections.length > 0;
  useEffect(() => {
    const controller = new AbortController();
    if (!symbols && !needsRates) {
      setQuoteBook({ quotes: {}, retained: [] });
      setRates([]);
      setQuotesBusy(false);
      return;
    }
    setQuotesBusy(true);
    void loadHoldingQuotes(symbols ? symbols.split(',') : [], controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) {
          setQuoteBook((previous) => retainQuotes(previous.quotes, result.quotes));
          setRates((previous) => retainRates(previous, result.rates));
        }
      })
      .catch(() => {
        /* Missing quotes remain visibly unavailable. */
      })
      .finally(() => {
        if (!controller.signal.aborted) setQuotesBusy(false);
      });
    return () => controller.abort();
  }, [symbols, needsRates]);
  const validDiscount = /^(?:0(?:\.\d{1,4})?|1(?:\.0{1,4})?)$/.test(discount);
  const costs = {
    enabled: net && validDiscount,
    discount: validDiscount ? discount : '1',
    etfs: new Set(directory?.filter((entry) => entry.etf).map((entry) => entry.symbol)),
  };
  const pendingAccounts = new Set(
    mexcSnapshot.state.connections
      .filter((connection) => {
        const current = document.accounts.find((entry) => entry.account.id === connection.accountId);
        return current && (connection.needsReview || connection.holdingRevision !== current.revision);
      })
      .map((connection) => connection.accountId),
  );
  const context = getStorageContextKey();
  const [closingBook, setClosingBook] = useState<{ context: string; quotes: Record<string, HoldingQuote> }>({ context, quotes: {} });
  const updateClose = useCallback((symbol: string, close: HoldingQuote) => {
    setClosingBook(current => {
      const quotes = current.context === context ? current.quotes : {};
      const previous = quotes[symbol];
      if (previous && (previous.asOf > close.asOf || previous.asOf === close.asOf && previous.price === close.price
        && previous.previous === close.previous && previous.source === close.source)) return current;
      return { context, quotes: { ...quotes, [symbol]: close } };
    });
  }, [context]);
  const confirmedCloses = closingBook.context === context ? closingBook.quotes : {};
  const closeQuote = (holding: Holding): HoldingQuote | undefined => {
    const connection = mexcSnapshot.state.connections.find((entry) => entry.accountId === holding.accountId);
    const fallback = connection ? connection.quotes[holding.symbol] : quotes[holding.symbol];
    const close = confirmedCloses[holding.symbol];
    return holding.market !== 'CRYPTO' && close && (!fallback || close.asOf > fallback.asOf) ? close : fallback;
  };
  const mexcCatalog = useMexcCatalog(document.accounts.some(({ account }) => account.broker === 'mexc'));
  const usStocks = useMemo(() => directory && new Set(directory.flatMap(row => row.market === 'US' ? [row.symbol] : [])), [directory]);
  const contractTarget = (pair: string) => mexcChartTarget('futures', pair, mexcCatalog, usStocks);
  const accountFutures = Object.fromEntries(Object.entries(mexcSnapshot.accountFutures)
    .map(([id, futures]) => [id, completePositions(futures, mexcCatalog?.contractSizes)]));
  const closingRows = document.accounts.flatMap(entry => entry.holdings.map(holding => {
    const quote = closeQuote(holding);
    const result = valueHolding(holding, quote, costs);
    return { holding, quote, result, target: holdingChartTarget(holding, entry.account.broker, mexcCatalog, usStocks), hidden: hiddenReason(holding, entry.account, result.value, visibilityPreferences) };
  }));
  // Determine subscriptions from the existing close-based visibility rules. Keeping this membership
  // stable during a live tick prevents a dust holding from oscillating between subscribe/unsubscribe.
  const liveSymbols = [...new Set(closingRows.filter(({ holding, hidden }) => !hidden && holding.market !== 'CRYPTO'
    && (!selected || holding.accountId === selected.account.id)).map(row => row.holding.symbol))].sort().join(',');
  const live = useHoldingLiveQuotes(liveSymbols, `${context}|${view}`, updateClose);
  const evaluated = closingRows.map(row => {
    const quote = !row.hidden && live[row.holding.symbol];
    return quote ? { ...row, quote, result: valueHolding(row.holding, quote, costs) } : row;
  });
  // Hidden holdings are a view preference: every total, subtotal and note below uses `all` (visible only).
  const all = evaluated.filter((row) => row.hidden === null);
  const cashLedgers = useOwnedCashLedgers(document, statementStatus === null || statementStatus.links.length > 0, statementRefresh);
  const exchangeAccounts = new Map(
    mexcSnapshot.state.connections.flatMap((c) => {
      const account = document.accounts.find((e) => e.account.id === c.accountId)?.account;
      if (!account || account.broker !== 'mexc') return [];
      return [
        [
          c.accountId,
          exchangeMetrics(adjustedPrincipal(account), c, accountFutures[c.accountId], {
            failed: mexcSnapshot.futuresErrors[c.accountId],
            spotFailed: !!mexcSnapshot.accountErrors[c.accountId],
            skippedAssets: mexcSnapshot.accountSkippedAssets[c.accountId] ?? null,
            skippedValue: mexcSnapshot.accountSkippedValues[c.accountId],
            retained: mexcSnapshot.accountRetainedQuotes[c.accountId],
            futuresAt: mexcSnapshot.futuresUpdatedAt[c.accountId],
            history: mexcSnapshot.accountHistory[c.accountId],
          }),
        ] as const,
      ];
    }),
  );
  const shared = sharedCapital(document.accounts);
  const principalGroups = principalByCurrency(
    document.accounts.map((entry) => entry.account).filter((a) => !exchangeAccounts.has(a.id)),
    all,
    pendingAccounts,
    cashLedgers,
    evaluated,
  );
  const hiddenRows = evaluated.filter(
    (row): row is (typeof evaluated)[number] & { hidden: HiddenReason } => row.hidden !== null,
  );
  const byValue = (a: (typeof all)[number], b: (typeof all)[number]) => {
    const av = a.result[sort],
      bv = b.result[sort];
    return av === null
      ? bv === null
        ? a.holding.symbol.localeCompare(b.holding.symbol)
        : 1
      : bv === null
        ? -1
        : new Money(bv).cmp(av);
  };
  const shownAccounts = selected ? [selected] : document.accounts;
  const rowsOf = (accountKey: string) => all.filter((row) => row.holding.accountId === accountKey).sort(byValue);
  const swingRows = shownAccounts.filter(({ account }) => account.kind !== 'crypto-exchange').flatMap(({ account }) =>
    rowsOf(account.id).filter(({ holding }) => holding.market !== 'CRYPTO').map(({ holding, quote }) => ({
      holding, quote, name: directory?.find(item => item.symbol === holding.symbol)?.name, account: selected ? '' : account.name,
    })));
  const selectedHidden = hiddenRows
    .filter((row) => row.holding.accountId === selected?.account.id)
    .sort((a, b) => a.holding.symbol.localeCompare(b.holding.symbol));
  // Chart prev/next follows what is on screen: the viewed account, or every account in 全部帳號.
  const chartListName = selected ? `${selected.account.name} 持股` : '全部帳號持股';
  const openTarget = (target: HoldingChartTarget | null, fromTotal = false) => {
    const request = ++openRequest.current;
    if (target?.kind !== 'mexc' || mexcCatalog && usStocks) return showTarget(target, fromTotal);
    // Positions appear before the public maps on a slow phone; wait for them rather than land on the exchange chart.
    void Promise.all([soon(refreshMexcCatalog()), soon(listedUsSymbols())]).then(([catalog, stocks]) => {
      if (request === openRequest.current)
        showTarget(mexcChartTarget(target.market, target.pair, catalog ?? mexcCatalog, stocks ?? usStocks), fromTotal);
    });
  };
  const showTarget = (target: HoldingChartTarget | null, fromTotal: boolean) => {
    if (!target) return;
    const asset = target.kind === 'chart' && worldAssetFor(target.symbol);
    if (asset) openChart({ symbol: asset.symbol, name: asset.name, tf: '1D' });
    else if (target.kind === 'world') navigate({ page: 'world', view: 'commodities' });
    else if (target.kind === 'mexc') navigate({ page: 'mexc', market: target.market, pair: target.pair });
    else {
      // Use the resolved stock tickers, not token/contract IDs; never include a coin or commodity in the stock navigator.
      const stocks = (fromTotal ? document.accounts : shownAccounts).flatMap(({ account }) => {
        const futures = account.broker === 'mexc' &&
          mexcSnapshot.state.connections.some(c => c.accountId === account.id) && accountFutures[account.id];
        const targets = [
          ...(futures && futures.status === 'ok' ? futures.positions.map(p => contractTarget(p.symbol)) : []),
          ...rowsOf(account.id).map(row => row.target),
        ];
        return targets.flatMap(item => item?.kind === 'chart' && !worldAssetFor(item.symbol) ? [{ symbol: item.symbol }] : []);
      });
      openChart({ symbol: target.symbol, list: chartList(fromTotal ? '全部帳號持股' : chartListName, stocks) });
    }
  };
  /** The entry calculator, started from this position. MEXC sizes and prices come only from MEXC. */
  const holdingCalculator = ({ holding, quote }: (typeof all)[number], broker: HoldingAccount['broker'], pending: boolean) => {
    const held = pending ? undefined : { side: 'long' as const, quantity: holding.quantity, averagePrice: holding.averageCost };
    if (holding.market === 'CRYPTO') return broker === 'mexc' && validMexcPair('spot', holding.symbol) && (
      <EntryWindow subject={holding.symbol}>
        <MexcEntry venue="spot" pair={holding.symbol} held={held} price={quote ? { value: quote.price, label: 'MEXC 報價', at: quote.asOf } : null} />
      </EntryWindow>);
    const entry = holding.symbol.includes('/') ? undefined : directory?.find(item => item.symbol === holding.symbol);
    return !holding.symbol.includes('/') && (
      <EntryWindow subject={holding.symbol + (entry ? ' ' + entry.name : '')}>
        <HoldingEntry symbol={holding.symbol} held={held} tickRule={holding.market === 'TW' && entry && !entry.etf ? 'tw-stock' : 'unverified'} />
      </EntryWindow>);
  };
  const contractCalculator = (at?: string) => (p: MexcPosition) => validMexcPair('futures', p.symbol) && (
    <EntryWindow subject={`${p.symbol} ${p.side === 'long' ? '多單' : '空單'}`}>
      <MexcEntry venue="futures" pair={p.symbol} price={p.markPrice === null ? null : { value: p.markPrice, label: '標記價', at }}
        held={p.size === null ? undefined : { side: p.side, quantity: p.size, averagePrice: p.entryPrice }} side={p.side}
        contract={{ contractSize: contractSize(p, mexcCatalog?.contractSizes), leverage: p.leverage, isolated: p.marginMode === 'isolated' }} />
    </EntryWindow>);
  const blocked = snapshot.loading || !!snapshot.error || busy || mexcSnapshot.busy;
  const importAccount = draft ?? selected?.account;
  const [importRevision, setImportRevision] = useState<number | null>(null);
  const [sinopacManaged, setSinopacManaged] = useState<{
    key: string;
    id: string | null;
  }>();
  const sinopacKey = getStorageContextKey() + ':' + selected?.account.id;
  const statementOwner = access.isAdmin && access.storageMode === 'cloud';
  useEffect(() => {
    if (!statementOwner) return setStatementStatus(null);
    let active = true;
    const context = getStorageContextKey();
    void holdingsContextApi<StatementStatus>(context, 'holdings.statement.status')
      .then((value) => active && setStatementStatus(Array.isArray(value?.links) && Array.isArray(value.messages) ? value : null))
      .catch(() => active && setStatementStatus(null));
    return () => {
      active = false;
    };
  }, [statementOwner, statementRefresh, access.userId]);
  // SinoPac sync is the owner's own service: only the server-verified administrator sees its panel
  // (the server refuses everyone else anyway). Others keep editing a legacy CSV SinoPac account.
  const sinopacAdmin = access.isAdmin;
  // An account fed by e-mail statements is edited like any other (corrections, costs).
  const statementLink = statementStatus?.links.find((l) => l.accountId === selected?.account.id);
  const statementLinked = !!statementLink;
  const selectedStatementKey = statementLink && statementResultKey(context, statementLink.accountId, statementLink.broker);
  const visibleMessage = typeof message === 'string' ? message
    : message.context === context && message.accountId === selected?.account.id ? message.text : '';
  // One account per broker: a broker already linked to an existing account cannot be linked again.
  const linkedAccountOf = (broker: string) => {
    const link = statementStatus?.links.find((l) => l.broker === broker);
    return link && document.accounts.find((entry) => entry.account.id === link.accountId)?.account;
  };
  const statementTaken = linkedAccountOf(statementBroker);
  const sinopacReadOnly =
    !statementLinked &&
    selected?.account.broker === 'sinopac' &&
    (selected.holdings.some((h) => h.source === 'api') ||
      (sinopacAdmin && (sinopacManaged?.key !== sinopacKey || sinopacManaged.id === selected.account.id)));
  const subtotal = (items: typeof all) => (
    <>
      {[...summarizeHoldings(items, rates).currencies].map(([currency, value]) => (
        <div key={currency} className="holdings-subtotal">
          <span title={decimalText(value.value)}>
            {currency} 市值 {amount(decimalText(value.value))}
          </span>
          <span>
            未實現損益 <Signed value={decimalText(value.profit)} />
          </span>
          <span>
            今日損益 <Signed value={value.missingToday ? null : decimalText(value.today)} />
          </span>
          {value.missing > 0 && (
            <span>
              {items.some((item) => pendingAccounts.has(item.holding.accountId))
                ? '等候確認 MEXC 餘額與成本，暫不估值'
                : '部分持股無報價，損益僅含有報價項目'}
            </span>
          )}
        </div>
      ))}
    </>
  );
  return (
    <section className="holdings-panel" aria-label="持股">
      {document.accounts.length > 0 && (
        <>
          <div className="holdings-fields holdings-selectors">
            <label>
              持股帳戶
              <select
                aria-label="持股帳戶"
                value={view}
                disabled={editing || creating || connecting || mexcSnapshot.busy}
                onChange={(event) => {
                  setSessionView(event.target.value);
                  setDraft(null);
                }}
              >
                <option value={ALL_ACCOUNTS}>全部帳號</option>
                {document.accounts.map((entry) => (
                  <option key={entry.account.id} value={entry.account.id}>
                    {entry.account.name} · {entry.account.currency}
                  </option>
                ))}
              </select>
            </label>
            <label>
              排序
              <select
                aria-label="持股排序"
                value={sort}
                onChange={(event) => setSort(event.target.value as typeof sort)}
              >
                <option value="value">市值</option>
                <option value="profit">損益金額</option>
                <option value="percent">損益 %</option>
              </select>
            </label>
            {selected && <div className="holdings-selector-shortcut">
              <a className="holdings-account-shortcut" href="#holdings-account-actions" onClick={event => {
                event.preventDefault(); globalThis.document.getElementById('holdings-account-actions')?.focus();
              }}>匯入與設定</a>
            </div>}
          </div>
        </>
      )}
      {quotesBusy && shownAccounts.length > 0 && (
        <p role="status" className="holdings-muted">
          讀取報價中，保留上次數值…
        </p>
      )}
      {shownAccounts.map((entry) => {
        const accountRows = rowsOf(entry.account.id);
        const accountHidden = hiddenRows.filter((row) => row.holding.accountId === entry.account.id);
        // Shared Taiwan capital covers every Taiwan position, so it is only correct against all of them.
        const principal = entry === shared?.owner ? principalGroups.get(entry.account.currency)
          : accountPrincipal(entry.account, accountRows, pendingAccounts, cashLedgers.get(entry.account.id), evaluated);
        const exchange = exchangeAccounts.get(entry.account.id);
        return (
          <section
            className="holdings-account"
            key={entry.account.id}
            aria-label={selected ? '帳戶損益' : `${entry.account.name} 帳戶損益`}
          >
            <h3 className={selected ? 'holdings-sr-only' : 'holdings-account-title'}>
              {entry.account.name} · {entry.account.currency}
            </h3>
            {!exchange && principal && <PrincipalSummary account={entry.account} metrics={principal} disabled={blocked}
              confirmBoundary={(ref,since,included)=>store.confirmCashBoundary(entry.account.id,ref,since,included)}
              initialize={(cash,id)=>store.initializeCash(entry.account.id,cash,id)}
              setTotal={async (total) => {
                setBusy(true);
                try { await store.setPrincipal(entry.account.id, total); setMessage('已改用台股總資金計算。'); }
                finally { setBusy(false); }
              }} />}
            {/* The return comes first in every account; the explanations stay folded so positions follow closely. */}
            {exchange && <MexcPrincipal metrics={exchange} spotError={mexcSnapshot.accountErrors[entry.account.id]} />}
            {entry.account.broker === 'mexc' &&
              mexcSnapshot.state.connections.some((c) => c.accountId === entry.account.id) && (
                <MexcFuturesPanel
                  chartTarget={contractTarget}
                  onOpen={openTarget}
                  calculator={contractCalculator(mexcSnapshot.futuresUpdatedAt[entry.account.id])}
                  futures={accountFutures[entry.account.id]}
                  loading={mexcSnapshot.futuresLoading[entry.account.id]}
                  failed={mexcSnapshot.futuresErrors[entry.account.id]}
                  updatedAt={mexcSnapshot.futuresUpdatedAt[entry.account.id]}
                />
              )}
            <div className="holdings-cards">
              {accountRows.map(row => { const { holding, result, quote, target } = row; return (
                <HoldingPosition
                  key={holding.id}
                  calculator={holdingCalculator(row, entry.account.broker, pendingAccounts.has(holding.accountId))}
                  holding={holding}
                  result={result}
                  quote={quote}
                  name={directory?.find((item) => item.symbol === holding.symbol)?.name}
                  pending={pendingAccounts.has(holding.accountId)}
                  net={net && validDiscount}
                  retained={!quote?.liveState && quote !== confirmedCloses[holding.symbol] && (mexcSnapshot.accountRetainedQuotes[holding.accountId] ?? retainedQuotes).includes(
                    holding.symbol,
                  )}
                  target={target}
                  onOpen={() => openTarget(target)}
                  onHide={() =>
                    visibility.update((current) => hide(current, holdingKey(holding.accountId, holding.symbol)))
                  }
                />
              ); })}
            </div>
            {!accountRows.length && (
              <p>
                {pendingAccounts.has(entry.account.id)
                  ? '請先確認 MEXC 餘額與平均成本，再計算持股損益。'
                  : accountHidden.length
                    ? '此帳戶的持股都已隱藏，可切換到該帳戶，在下方「已隱藏」取消隱藏。'
                    : '此帳戶目前沒有持股，可匯入庫存表格。'}
              </p>
            )}
          </section>
        );
      })}
      {document.accounts.length > 0 && (
        <HoldingsTotals
          rows={all.filter((row) => !pendingAccounts.has(row.holding.accountId))}
          rates={rates}
          futures={mexcSnapshot.state.connections.map((c) => ({
            id: c.accountId,
            data: accountFutures[c.accountId],
            failed: mexcSnapshot.futuresErrors[c.accountId],
            at: mexcSnapshot.futuresUpdatedAt[c.accountId],
          }))}
          renderContractSymbol={(pair) => {
            const target = contractTarget(pair);
            return target ? <button type="button" className="text-button holdings-symbol"
              title={targetLabel(target)} aria-label={`持股總計：${pair}，${targetLabel(target)}`}
              onClick={() => openTarget(target, true)}>{pair}</button> : pair;
          }}
          pending={pendingAccounts.size > 0}
          hidden={hiddenRows.length}
          principalGroups={principalGroups}
          exchangeAccounts={[...exchangeAccounts.values()]}
        >
          <details data-testid="holdings-spot-subtotals">
            <summary>市場小計</summary>
            {(['TW', 'US', 'CRYPTO'] as const)
              .map((market) => ({ market, currency: ({ TW: 'TWD', US: 'USD', CRYPTO: 'USDT' } as const)[market] }))
              .filter(({ market, currency }) => all.some((row) => row.holding.market === market) || principalGroups.has(currency))
              .map(({ market, currency }) => (
                <div key={market}>
                  <h4>{{ TW: '台股', US: '美股', CRYPTO: '加密貨幣' }[market]}</h4>
                  {subtotal(all.filter((row) => row.holding.market === market))}
                  {principalGroups.has(currency) && <PrincipalGroupSummary currency={currency} metrics={principalGroups.get(currency)!} />}
                </div>
              ))}
          </details>
          <details>
            <summary>台股賣出成本試算</summary>
            <label className="holdings-check">
              <input type="checkbox" checked={net} onChange={(event) => setNet(event.target.checked)} />
              扣除預估賣出成本
            </label>
            <label>
              手續費折扣（1＝原價，0.28＝二八折）
              <input
                aria-label="手續費折扣"
                inputMode="decimal"
                value={discount}
                onChange={(event) => setDiscount(event.target.value)}
              />
            </label>
            {!validDiscount && <p role="alert">折扣請填 0～1，修正前暫停淨額試算。</p>}
            <p className="holdings-muted">
              手續費 0.1425% × 折扣，證交稅股票 0.3%、ETF 0.1%；未計最低手續費，以券商為準。
            </p>
          </details>
        </HoldingsTotals>
      )}
      {swingRows.length > 0 && !snapshot.loading && !snapshot.error && <SwingCheckCard key={'swing:' + context} rows={swingRows} />}
      {!snapshot.loading && !snapshot.error && document.accounts.some(entry => entry.holdings.some(h => h.market === 'TW')) && (
        <DividendCashflowCard holdings={document.accounts.flatMap(entry => entry.holdings)} />
      )}
      {!snapshot.loading && !snapshot.error && document.accounts.length > 0 &&
        <PositionHistory key={getStorageContextKey()} context={getStorageContextKey()} scope={selected?.account.id ?? null}
          accounts={document.accounts.map(entry => entry.account)} cloud={access.storageMode === 'cloud'} />}
      {snapshot.error && <p role="alert">{snapshot.error}</p>}
      {error && <p role="alert">{error}</p>}
      <div className="holdings-toolbar">
        <button
          className="primary-button"
          type="button"
          disabled={blocked || editing || creating || connecting}
          onClick={() => {
            setCreating(true);
            setEditing(false);
            setDraft(null);
            setName('');
          }}
        >
          新增帳戶
        </button>
        {access.storageMode === 'cloud' && (
          <button
            type="button"
            className="ghost-button"
            disabled={snapshot.loading || busy || editing || creating || connecting || mexcSnapshot.busy || !canReloadPositions}
            onClick={() => void store.reload()}
          >
            重新載入持股
          </button>
        )}
      </div>
      {snapshot.loading && <p role="status">載入持股中…</p>}
      {creating && (
        <form
          className="console-card"
          aria-label="新增持股帳戶"
          onSubmit={(event) => {
            event.preventDefault();
            if (method !== 'csv' || !name.trim()) return;
            const chosen = CSV_MARKETS.find((entry) => entry.key === marketKey)!;
            setDraft({
              id: crypto.randomUUID(),
              name: name.trim(),
              broker: 'other',
              kind: chosen.kind,
              currency: chosen.currency,
            });
            setCreating(false);
            setEditing(true);
            setInitial(undefined);
          }}
        >
          <h3>新增帳戶</h3>
          <label>
            新增方式
            <select aria-label="新增方式" value={method} onChange={(event) => setMethod(event.target.value)}>
              <option value="api">API 自動同步</option>
              <option value="csv">匯入 CSV</option>
              {statementOwner && <option value="email">Email 對帳單</option>}
            </select>
          </label>
          <p className="holdings-muted">永豐美股請用匯入 CSV</p>
          <div className="holdings-fields">
            {method === 'email' ? (
              <label>
                券商
                <select aria-label="對帳單券商" value={statementBroker} onChange={(event) => setStatementBroker(event.target.value)}>
                  {STATEMENT_BROKERS.map((broker) => (
                    <option key={broker.key} value={broker.key} disabled={!broker.market || !!linkedAccountOf(broker.key)}>
                      {broker.label}
                      {broker.market ? `（${marketLabel(broker.market)}）` : ''}
                      {linkedAccountOf(broker.key) ? ' · 已連結' : ''}
                    </option>
                  ))}
                </select>
              </label>
            ) : method === 'api' ? (
              <label>
                API 服務
                <select
                  aria-label="API 服務"
                  value={brokerKey}
                  onChange={(event) => setBrokerKey(event.target.value)}
                >
                  <option value="mexc">MEXC（加密貨幣）</option>
                  {sinopacAdmin && <option value="sinopac">永豐證券（台股）</option>}
                </select>
              </label>
            ) : (
              <label>
                市場
                <select
                  aria-label="帳戶市場"
                  value={marketKey}
                  onChange={(event) => setMarketKey(event.target.value)}
                >
                  {CSV_MARKETS.map((entry) => (
                    <option key={entry.key} value={entry.key}>
                      {entry.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              帳戶名稱
              <input
                aria-label="帳戶名稱"
                maxLength={40}
                autoComplete="off"
                value={name}
                onChange={(event) => setName(event.target.value)}
                required={method === 'csv' || method === 'email'}
                placeholder={
                  method === 'email' ? (statementBroker === 'sinopac' ? '例如：永豐台股' : '例如：國泰美股') : method === 'csv' ? '例如：永豐美股帳戶' : brokerKey === 'sinopac' ? '永豐證券' : 'MEXC'
                }
              />
            </label>
          </div>
          <div className="holdings-toolbar">
            {method === 'csv' && (
              <button
                type="submit"
                className="primary-button"
                disabled={!name.trim() || !directory?.length || blocked}
              >
                繼續匯入
              </button>
            )}
            {sinopacAdmin && method === 'api' && brokerKey === 'sinopac' && (
              <p>由維護者設定永豐服務後，使用下方同步按鈕建立擁有者帳戶。</p>
            )}
            {method === 'email' && (
              <button
                type="button"
                className="primary-button"
                disabled={!name.trim() || blocked || !statementStatus || !!statementTaken}
                onClick={() => {
                  const entry = STATEMENT_BROKERS.find((b) => b.key === statementBroker);
                  const market = entry?.market;
                  if (!entry || !market || busy || linkedAccountOf(entry.key)) return;
                  const account: HoldingAccount = {
                    id: crypto.randomUUID(),
                    name: name.trim(),
                    broker: entry.key,
                    kind: market === 'US' ? 'us-broker' : 'tw-broker',
                    currency: market === 'US' ? 'USD' : 'TWD',
                  };
                  setBusy(true);
                  setError('');
                  void store
                    .replace(account, [])
                    .then(() =>
                      holdingsContextApi<Parameters<typeof applyText>[0]>(context, 'holdings.statement.link', {
                        accountId: account.id,
                        broker: entry.key,
                        market,
                      }).catch(async (reason: unknown) => {
                        // Linking failed: remove the empty account again so a retry never leaves duplicates.
                        await store.removeAccount(account.id).catch(() => undefined);
                        throw reason;
                      }),
                    )
                    .then(async (result) => {
                      await store.reload();
                      if (context !== getStorageContextKey()) return;
                      rememberStatementResult(statementResultKey(context, account.id, entry.key), result.status);
                      setSessionView(account.id);
                      setCreating(false);
                      setMessage({ context, accountId: account.id, text: '已建立並連結 Email 對帳單。' + applyText(result) });
                    })
                    .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : '建立未完成，請重新載入持股後重試。'))
                    .finally(() => {
                      setBusy(false);
                      setStatementRefresh((n) => n + 1);
                    });
                }}
              >
                建立並連結
              </button>
            )}
            {method === 'api' && brokerKey === 'mexc' && (
              <button
                type="button"
                className="primary-button"
                disabled={
                  access.storageMode !== 'cloud' ||
                  blocked ||
                  mexcSnapshot.loading ||
                  !mexcSnapshot.state.configured
                }
                onClick={() => {
                  setDraft({
                    id: crypto.randomUUID(),
                    name: name.trim() || 'MEXC',
                    broker: 'mexc',
                    kind: 'crypto-exchange',
                    currency: 'USDT',
                  });
                  setCreating(false);
                  setConnecting(true);
                  setEditing(false);
                }}
              >
                使用 MEXC API 連線
              </button>
            )}
            <button type="button" className="ghost-button" onClick={() => setCreating(false)}>
              取消
            </button>
          </div>
          {method === 'email' && statementTaken && (
            <p role="note">這家券商已連結「{statementTaken.name}」，一家券商只能連結一個帳戶；要換帳戶請先刪除原帳戶。</p>
          )}
          {method === 'email' && (
            <p className="holdings-muted">
              帳戶從空持股開始，之後每天讀 Gmail 裡的 PDF 對帳單加減買賣。已有持股請在建立後用「修正持股」補上期初持股。
              {statementStatus === null && ' 對帳單同步服務尚未就緒，請由維護者完成設定。'}
            </p>
          )}
          {method === 'api' && brokerKey === 'mexc' && access.storageMode !== 'cloud' && (
            <p className="holdings-muted">自動讀取 MEXC 需要雲端儲存授權；目前仍可上傳或貼上持股。</p>
          )}
          {method === 'api' &&
            brokerKey === 'mexc' &&
            access.storageMode === 'cloud' &&
            !mexcSnapshot.state.configured && (
              <p role="note">MEXC API 服務尚未啟用，維護者完成設定後即可連線；目前可先匯入持股。</p>
            )}
        </form>
      )}
      {sinopacAdmin && creating && method === 'api' && brokerKey === 'sinopac' && (
        <SinopacPanel onCreated={() => setCreating(false)} />
      )}
      {statementOwner && statementStatus && statementLink && selectedStatementKey && (
        <StatementPanel
          key={selectedStatementKey}
          accountId={statementLink.accountId}
          status={statementStatus}
          result={statementResults[selectedStatementKey] ?? null}
          onChanged={(text, result) => {
            rememberStatementResult(selectedStatementKey, result);
            setMessage({ context, accountId: statementLink.accountId, text });
            setStatementRefresh((n) => n + 1);
          }}
        />
      )}
      {sinopacAdmin && selected?.account.broker === 'sinopac' && !statementLinked && (
        <SinopacPanel
          key={selected.account.id}
          accountId={selected.account.id}
          onManaged={(id) => setSinopacManaged({ key: sinopacKey, id })}
        />
      )}
      {directoryError && (
        <p role="alert">
          股票目錄無法完整讀取，請重試；找不到的代號不會自動匯入。
          <button
            type="button"
            className="ghost-button"
            onClick={() => {
              setDirectoryError(false);
              setDirectoryAttempt((attempt) => attempt + 1);
            }}
          >
            重試目錄
          </button>
        </p>
      )}
      {!directory && !directoryError && <p role="status">載入股票目錄中…</p>}
      {visibleMessage && <p role="status">{visibleMessage}</p>}
      {selected && (
        <>
          <div id="holdings-account-actions" tabIndex={-1} className="holdings-toolbar">
            <button
              type="button"
              className="primary-button"
              disabled={sinopacReadOnly || blocked || !directory?.length || editing || creating || connecting}
              onClick={() => {
                setDraft(null);
                setEditing(true);
                setImportRevision(selected.revision);
                setInitial(undefined);
              }}
            >
              匯入持股
            </button>
            <button
              type="button"
              className="ghost-button"
              disabled={sinopacReadOnly || blocked || !directory?.length || editing || creating || connecting}
              onClick={() => {
                setDraft(null);
                setEditing(true);
                setImportRevision(selected.revision);
                setInitial(selected?.holdings);
              }}
            >
              修正持股
            </button>
            <button
              type="button"
              className="text-button"
              disabled={blocked || editing || connecting}
              onClick={() => {
                if (!selected || !confirm('刪除此帳戶、全部持股及該帳戶的庫存變更歷史？此操作無法復原。')) return;
                setBusy(true);
                const removed = selected.account.id;
                const unlink = statementLinked
                  ? holdingsContextApi(getStorageContextKey(), 'holdings.statement.unlink', { accountId: removed })
                  : Promise.resolve();
                void unlink
                  .then(() => {
                    if (selectedStatementKey) rememberStatementResult(selectedStatementKey, null);
                    return store.removeAccount(removed);
                  })
                  .then(() => {
                    visibility.update((current) => forgetAccount(current, removed));
                    setEditing(false);
                    setDraft(null);
                  })
                  .catch(() => setError('刪除未完成，請重新載入持股後重試。'))
                  .finally(() => {
                    setBusy(false);
                    if (statementLinked) setStatementRefresh((n) => n + 1);
                  });
              }}
            >
              刪除帳戶
            </button>
            <a href="#holdings-account-settings" onClick={event => {
              event.preventDefault(); globalThis.document.getElementById('holdings-account-settings')?.focus();
            }}>本金與帳戶設定</a>
          </div>
        </>
      )}
      {connecting && draft && (
        <MexcPanel
          key={draft.id}
          account={draft}
          disabled={snapshot.loading || !!snapshot.error || busy}
          onCancel={() => {
            setConnecting(false);
            setDraft(null);
          }}
          onConnected={() => {
            setSessionView(draft.id);
            setConnecting(false);
            setDraft(null);
          }}
        />
      )}
      {!connecting && selected?.account.broker === 'mexc' && access.storageMode === 'cloud' && (
        <MexcPanel
          key={selected.account.id}
          account={selected.account}
          confirmed={selected}
          disabled={snapshot.loading || !!snapshot.error || busy || editing || creating}
        />
      )}
      {editing && importAccount && directory && (draft || !sinopacReadOnly) && (
        <ImportHoldings
          key={importAccount.id}
          account={importAccount}
          directory={directory}
          initial={initial}
          previous={draft ? [] : selected?.holdings}
          closes={Object.fromEntries(closingRows.filter(row => row.holding.accountId === importAccount.id
            && row.quote && !row.quote.liveState).map(row => [row.holding.symbol, row.quote!.price]))}
          availableCash={draft || !selected ? undefined : (shared && sharesCapital(selected.account.currency)
            ? principalGroups.get('TWD')?.cash
            : accountPrincipal(selected.account, rowsOf(selected.account.id), pendingAccounts,cashLedgers.get(selected.account.id),evaluated)?.cash)}
          manualCash={!draft && !initial && selected?.account.kind !== 'crypto-exchange'
            && !!(selected?.account.principal || selected && shared?.sharing.includes(selected))
            && !statementLinked && !!selected}
          saleDisabledReason={statementLinked || selected && cashLedgers.has(selected.account.id)
            ? '此帳戶按券商成交記錄計算；匯入僅修正庫存，不重複計入賣款。'
            : '未設定獨立本金或屬於加密資產帳戶；這次只更新庫存，不記入手動賣款。'}
          canRecordSales={!!selected?.account.principal && importRevision === selected.revision
            && !selected.holdings.some(h => h.source==='api') && !statementLinked && !cashLedgers.has(selected.account.id)}
          onCancel={() => {
            setEditing(false);
            setDraft(null);
          }}
          onSave={async (account, holdings, sales) => {
            if (!draft && selected?.revision !== importRevision) throw new Error('持股已變更，請重新預覽。');
            if (sales.length && importRevision !== null) await store.replaceSales(account, holdings, sales, importRevision);
            else await store.replace(account, holdings);
            setSessionView(account.id);
            setDraft(null);
            setEditing(false);
            setError('');
            setMessage({ context, accountId:account.id, text: sales.length ? '已取代此帳戶持股。賣款與持股已同時儲存。' : '已取代此帳戶持股。' });
          }}
        />
      )}
      {document.accounts.length > 0 && !selected && (
        <p className="holdings-muted">目前顯示全部帳號。要匯入、修正、刪除或調整隱藏規則，請先在「持股帳戶」選擇單一帳戶。</p>
      )}
      {selected && (
        <section id="holdings-account-settings" tabIndex={-1} className="console-card" aria-label="帳戶設定">
          <PrincipalSettings key={selected.account.id + ':' + (selected.account.principal ?? '')} account={selected.account}
            sharedFrom={shared?.sharing.includes(selected) ? shared.owner.account.name : undefined}
            alsoSet={sharesCapital(selected.account.currency) && selected.account.principal !== undefined
              && document.accounts.some(({ account }) => account.id !== selected.account.id && sharesCapital(account.currency) && account.principal !== undefined)}
            linked={cashLedgers.has(selected.account.id)}
            exchange={exchangeAccounts.has(selected.account.id)}
            disabled={blocked || editing || creating || connecting || mexcSnapshot.loading}
            onAdjust={async (adjustment) => {
              setBusy(true);
              try {
                await store.adjustCash(selected.account.id, adjustment);
                if (selected.account.broker === 'mexc' && access.storageMode === 'cloud') await mexc.load();
                setMessage('已調整現金。');
              } finally { setBusy(false); }
            }}
            onSave={async (principal) => {
              setBusy(true);
              try {
                await store.setPrincipal(selected.account.id, principal);
                if (selected.account.broker === 'mexc' && access.storageMode === 'cloud') await mexc.load();
                setMessage(principal === null ? '已清除帳戶本金。' : '已更新帳戶本金。');
              } finally { setBusy(false); }
            }} />
          <details>
            <summary>帳戶小計</summary>
            {subtotal(all.filter((row) => row.holding.accountId === selected.account.id))}
          </details>
          <VisibilitySettings
            key={selected.account.id}
            account={selected.account}
            rules={visibilityPreferences.accounts[selected.account.id]}
            storageMode={access.storageMode}
            onChange={(rules) =>
              visibility.update((current) => ({
                ...current,
                accounts: { ...current.accounts, [selected.account.id]: rules },
              }))
            }
          />
          <HiddenHoldings
            key={selected.account.id}
            account={selected.account}
            rows={selectedHidden}
            rules={visibilityPreferences.accounts[selected.account.id]}
            onUnhide={(holding, ruleStillHides) =>
              visibility.update((current) =>
                unhide(current, holdingKey(holding.accountId, holding.symbol), ruleStillHides),
              )
            }
          />
        </section>
      )}
      {!document.accounts.length && !editing && !creating && !connecting && !snapshot.loading && (
        <p>尚未匯入持股。先新增帳戶，再上傳檔案或貼上庫存表格。</p>
      )}
      {document.accounts.length > 0 && (
        <div className="holdings-fields holdings-default-view">
            <label>
          預設開啟
          <select
            aria-label="預設開啟帳戶"
            value={resolveView(
              document.accounts.map((entry) => entry.account.id),
              viewPreference.view,
            )}
            onChange={(event) => viewStore.set(event.target.value)}
          >
            <option value={ALL_ACCOUNTS}>全部帳號</option>
            {document.accounts.map((entry) => (
              <option key={entry.account.id} value={entry.account.id}>
                {entry.account.name} · {entry.account.currency}
              </option>
            ))}
          </select>
        </label>
        </div>
      )}
      <p role="note" className="holdings-storage">
        {access.storageMode === 'cloud'
          ? '持股存在你的雲端帳號。'
          : access.storageMode === 'device'
            ? '持股只存在這台裝置，不會上傳。'
            : '訪客持股重新開啟就會消失。'}
      </p>
    </section>
  );
}
