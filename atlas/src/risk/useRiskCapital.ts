import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { getDailyBarResult } from '../app/dataSources';
import { accessState } from '../auth/access';
import { canPersist } from '../auth/storage';
import { mexcStore } from '../holdings/mexc';
import type { FxRate, HoldingQuote, HoldingsDocument } from '../holdings/model';
import { holdingCloseQuote, loadHoldingQuotes } from '../holdings/quotes';
import { sharedCapital } from '../holdings/principal';
import { holdingsStore } from '../holdings/store';
import { useOwnedCashLedgers } from '../holdings/useOwnedCashLedgers';
import { brokerCapital, capitalAccounts, mexcCapital, withCombined, type CapitalOption, type MexcVenue, type RiskMarket } from './riskCapital';

const noSnapshot = () => null;
const noSubscription = () => () => {};
const noAccounts: HoldingsDocument['accounts'] = [];
export interface RiskCapital { options: CapitalOption[]; loading: boolean; error: string }

/** The owner's account totals for one market; `reuse` also serves any cloud account, whose page already shows them.
 * Read only: it never starts a broker or MEXC sync.
 * `reuse`: the caller's page already keeps both stores fresh, and reloading them would blank it. */
export function useRiskCapital(market: RiskMarket, { venue = 'spot', reuse = false }: { venue?: MexcVenue; reuse?: boolean } = {}): RiskCapital {
  const access = useSyncExternalStore(accessState.subscribe, accessState.getSnapshot, accessState.getSnapshot);
  const store = access.ready && (access.isAdmin || reuse) && access.storageMode === 'cloud' && canPersist() ? holdingsStore() : null;
  const snapshot = useSyncExternalStore(store?.subscribe ?? noSubscription, store?.getSnapshot ?? noSnapshot, noSnapshot);
  const [loadedStore, setLoadedStore] = useState<typeof store>(null);
  useEffect(() => {
    if (!store) return;
    if (reuse && !store.getSnapshot().loading && store.getSnapshot().document.accounts.length) { setLoadedStore(store); return; }
    let active = true;
    void store.reload().catch(() => { /* Signed out meanwhile; the form remounts for the new identity. */ })
      .then(() => { if (active) setLoadedStore(store); });
    return () => { active = false; };
  }, [store, reuse]);
  const document = store && loadedStore === store && !snapshot?.error ? snapshot?.document : undefined;
  const ledger = useOwnedCashLedgers(document, Boolean(document));
  const accounts = useMemo(() => capitalAccounts(document?.accounts ?? noAccounts, market), [document, market]);

  const shared = useMemo(() => sharedCapital(accounts), [accounts]);

  const symbols = [...new Set(accounts.filter(a => a.account.broker !== 'mexc' && (a.account.principal !== undefined || shared?.sharing.includes(a)))
    .flatMap(a => a.holdings.map(h => h.symbol)))].sort().join(',');
  const [closes, setCloses] = useState<{ symbols: string; quotes: Map<string, HoldingQuote & { dated?: boolean }> } | null>(null);
  useEffect(() => {
    if (!symbols) return;
    let active = true;
    const list = symbols.split(','), quotes = new Map<string, HoldingQuote & { dated?: boolean }>();
    let cursor = 0;
    void Promise.all(Array.from({ length: Math.min(4, list.length) }, async () => {
      while (active && cursor < list.length) {
        const symbol = list[cursor++]!;
        try {
          const bars = await getDailyBarResult(symbol);
          const quote = holdingCloseQuote(symbol, bars);
          if (quote) quotes.set(symbol, { ...quote, dated: bars.cacheStatus === 'stale' || bars.sourceStale || bars.archive?.incomplete });
        } catch { /* An unavailable mark never becomes zero account capital. */ }
      }
    })).then(() => { if (active) setCloses({ symbols, quotes }); });
    return () => { active = false; };
  }, [symbols]);
  const quotes = !symbols ? new Map<string, HoldingQuote>() : closes?.symbols === symbols ? closes.quotes : null;

  const mexcIds = accounts.filter(a => a.account.broker === 'mexc').map(a => a.account.id).sort().join(',');
  const mexc = store && mexcIds ? mexcStore() : null;
  const exchange = useSyncExternalStore(mexc?.subscribe ?? noSubscription, mexc?.getSnapshot ?? noSnapshot, noSnapshot);
  const [loadedMexc, setLoadedMexc] = useState<typeof mexc>(null);
  const needsRates = market !== 'MEXC';
  const [rates, setRates] = useState<FxRate[] | null>(null);
  useEffect(() => {
    if (!mexc) return;
    const abort = new AbortController();
    void (reuse && mexc.getSnapshot().state.connections.length ? Promise.resolve() : mexc.load()).catch(() => { /* The failed account state is reported below. */ })
      .then(() => { if (!abort.signal.aborted) setLoadedMexc(mexc); });
    if (needsRates) void loadHoldingQuotes([], abort.signal).then(result => result.rates, () => [])
      .then(next => { if (!abort.signal.aborted) setRates(next); });
    return () => abort.abort();
  }, [mexc, reuse, needsRates]);
  const mexcReady = !!mexc && loadedMexc === mexc && !exchange?.loading;
  useEffect(() => {
    if (mexc && mexcReady) for (const id of mexcIds.split(',')) void mexc.loadFutures(id);
  }, [mexc, mexcReady, mexcIds]);

  const options = accounts.filter(entry => !shared?.sharing.includes(entry)).map(entry => {
    const { id, broker } = entry.account;
    if (broker !== 'mexc') return brokerCapital(entry, ledger.get(id), quotes, entry === shared?.owner ? shared.sharing : []);
    return mexcCapital(entry, {
      loading: !mexcReady,
      failed: !!exchange?.error && !exchange.state.connections.length,
      connection: exchange?.state.connections.find(c => c.accountId === id),
      futures: exchange?.accountFutures[id],
      futuresFailed: exchange?.futuresErrors[id],
      spotFailed: !!exchange?.accountErrors[id],
      skippedAssets: exchange?.accountSkippedAssets[id],
      skippedValue: exchange?.accountSkippedValues[id],
      retainedQuotes: exchange?.accountRetainedQuotes[id],
    }, rates, needsRates ? undefined : venue);
  });
  return { options: withCombined(options), loading: !!store && loadedStore !== store, error: store && snapshot?.error ? snapshot.error : '' };
}
