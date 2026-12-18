import { accessState } from '../auth/access';
import { extendedWindowAt, fetchLiveExtendedQuote, LiveExtendedResponseError, LIVE_EXTENDED_INTERVAL_MS, watchLiveExtendedQuote, type LiveExtendedQuote } from './liveExtendedQuotes';
import { marketCalendar, type MarketCalendarStore } from './MarketCalendar';
import { marketProxyAccess, isMarketQuotaError } from './marketProxyAccess';

const MINUTE = LIVE_EXTENDED_INTERVAL_MS;
export const WATCHLIST_SYMBOL_INTERVAL_MS = 5 * MINUTE;
const BUDGETS = [
  { window: MINUTE, cap: 1 },
  { window: 10 * MINUTE, cap: 8 },
  { window: 60 * MINUTE, cap: 40 },
  { window: 24 * 60 * MINUTE, cap: 200 },
] as const;

/** Page-session budget, independent of rows/mounts and deliberately much smaller than the server quota. */
export class WatchlistExtendedBudget {
  private starts: number[] = [];

  next(now: number): number {
    const day = BUDGETS.at(-1)!.window;
    this.starts = this.starts.filter(time => time > now - day);
    let earliest = now;
    for (const { window, cap } of BUDGETS) {
      const active = this.starts.filter(time => time > now - window);
      if (active.length >= cap) earliest = Math.max(earliest, active.at(-cap)! + window);
    }
    return earliest;
  }

  reserve(now: number): boolean {
    if (this.next(now) > now) return false;
    this.starts.push(now);
    this.starts.sort((a, b) => a - b);
    return true;
  }
}

type Listener = (value: LiveExtendedQuote | null) => void;
interface Entry {
  chart: Set<Listener>;
  board: Set<Listener>;
  stopChart?: () => void;
  pending?: Promise<LiveExtendedQuote | null>;
  value?: LiveExtendedQuote | null;
  scope?: string;
}

interface ExtendedQuotePollOptions {
  fetchQuote: (symbol: string, signal: AbortSignal) => Promise<LiveExtendedQuote | null>;
  calendar: Pick<MarketCalendarStore, 'sessionForDate' | 'ensure'>;
  now: () => number;
  visible: () => boolean;
  visibilityTarget?: EventTarget;
  scope: () => string | undefined;
  canRequest: () => boolean;
  subscribeAccess?: (listener: () => void) => () => void;
}

/** One rotating list poller plus the existing chart clock. All consumers of a symbol share the pending request and result. */
export class ExtendedQuotePolls {
  private entries = new Map<string, Entry>();
  // Keep attempts separately so remounting or evicting a list row never resets its minimum interval.
  private attempts = new Map<string, number>();
  private budget = new WatchlistExtendedBudget();
  private timer?: ReturnType<typeof setTimeout>;
  private boardRequest?: { controller: AbortController; scope: string };
  private checking = false;
  private failureCount = 0;
  private boardPausedUntil = 0;
  private stopAccess?: () => void;

  constructor(private readonly options: ExtendedQuotePollOptions) {}

  private lastAttempt(symbol: string): number {
    return this.attempts.get(symbol) ?? -Infinity;
  }

  private hasBoard(): boolean {
    for (const entry of this.entries.values()) if (entry.board.size) return true;
    return false;
  }

  private entry(symbol: string): Entry {
    let entry = this.entries.get(symbol);
    if (!entry) {
      entry = { chart: new Set(), board: new Set() };
      this.entries.set(symbol, entry);
      if (this.entries.size > 80) {
        const idle = [...this.entries].find(([key, row]) => key !== symbol && !row.chart.size && !row.board.size && !row.pending);
        if (idle) this.entries.delete(idle[0]);
      }
    }
    return entry;
  }

  private request(symbol: string, entry: Entry, signal: AbortSignal): Promise<LiveExtendedQuote | null> {
    const { canRequest, scope, now } = this.options;
    const requestScope = scope();
    if (!requestScope || !canRequest() || signal.aborted) return Promise.resolve(null);
    if (entry.pending) return entry.pending;
    const started = now();
    for (const [key, time] of this.attempts) {
      const active = this.entries.get(key);
      if (started - time >= WATCHLIST_SYMBOL_INTERVAL_MS && !active?.board.size && !active?.chart.size) this.attempts.delete(key);
    }
    this.attempts.set(symbol, started);
    const pending = Promise.resolve().then(() => {
      if (signal.aborted || scope() !== requestScope || !canRequest()) return null;
      return this.options.fetchQuote(symbol, signal);
    }).then(value => {
      if (scope() === requestScope && !signal.aborted && canRequest()) {
        entry.value = value;
        entry.scope = requestScope;
        for (const notify of [...entry.chart, ...entry.board]) notify(value);
      }
      return value;
    }).finally(() => {
      if (entry.pending === pending) entry.pending = undefined;
    });
    entry.pending = pending;
    return pending;
  }

  subscribe(symbol: string, mode: 'chart' | 'board', listener: Listener): () => void {
    const entry = this.entry(symbol);
    const listeners = entry[mode];
    const hadBoard = this.hasBoard();
    listeners.add(listener);
    const { canRequest, scope, now } = this.options;
    const maxAge = mode === 'board' ? WATCHLIST_SYMBOL_INTERVAL_MS : MINUTE;
    const cacheScope = entry.scope;
    if (cacheScope && cacheScope === scope() && now() - this.lastAttempt(symbol) < maxAge && entry.value !== undefined) {
      queueMicrotask(() => {
        if (listeners.has(listener) && scope() === cacheScope && canRequest()) listener(entry.value ?? null);
      });
    }
    if (mode === 'chart') {
      entry.stopChart ??= watchLiveExtendedQuote(symbol, () => {}, {
        calendar: this.options.calendar, now, visible: this.options.visible, visibilityTarget: this.options.visibilityTarget,
        lastAttemptAtMs: () => this.lastAttempt(symbol),
        fetchQuote: (key, signal) => this.request(key, entry, signal),
      });
    } else if (!hadBoard) {
      this.options.visibilityTarget?.addEventListener('visibilitychange', this.boardEnvironment);
      this.stopAccess ??= this.options.subscribeAccess?.(this.boardEnvironment);
      this.scheduleBoard(0);
    } else if (this.timer === undefined && !this.checking && !this.boardRequest) this.scheduleBoard(0);

    return () => {
      listeners.delete(listener);
      if (mode === 'chart' && !entry.chart.size) {
        entry.stopChart?.();
        entry.stopChart = undefined;
      }
      if (mode === 'board' && !this.hasBoard()) {
        this.clearTimer();
        // One already-started, bounded request may finish during same-symbol chart navigation.
        // It makes no new requests with no visible list listeners, and is aborted on hide or account change.
        this.cleanupBoardEnvironment();
      }
    };
  }

  private clearTimer() {
    if (this.timer !== undefined) clearTimeout(this.timer);
    this.timer = undefined;
  }

  private cleanupBoardEnvironment() {
    if (this.hasBoard() || this.boardRequest) return;
    this.options.visibilityTarget?.removeEventListener('visibilitychange', this.boardEnvironment);
    this.stopAccess?.();
    this.stopAccess = undefined;
  }

  private boardEnvironment = (): void => {
    if (!this.options.visible() || !this.options.canRequest() || this.boardRequest && this.options.scope() !== this.boardRequest.scope) {
      this.clearTimer();
      this.boardRequest?.controller.abort();
    } else if (this.timer === undefined && !this.checking && !this.boardRequest) this.scheduleBoard(0);
  };

  private scheduleBoard(wait: number) {
    this.clearTimer();
    if (this.hasBoard() && this.options.visible() && Number.isFinite(wait)) {
      this.timer = setTimeout(() => { this.timer = undefined; void this.tickBoard(); }, Math.min(24 * 60 * MINUTE, Math.max(0, wait)));
    }
  }

  private async tickBoard() {
    const { canRequest, now, visible, calendar, scope } = this.options;
    if (this.checking || this.boardRequest || !this.hasBoard() || !visible() || !canRequest()) return;
    this.checking = true;
    try {
      await calendar.ensure(now()).catch(() => undefined);
      const requestScope = scope(), at = now();
      if (!requestScope || !this.hasBoard() || !visible() || !canRequest()) return;
      if (!extendedWindowAt(at / 1000, calendar)) { this.scheduleBoard(MINUTE); return; }
      const budgetAt = Math.max(this.boardPausedUntil, this.budget.next(at));
      if (budgetAt > at) { this.scheduleBoard(budgetAt - at); return; }
      let chosen: [string, Entry] | undefined;
      let earliest = at + MINUTE;
      for (const [key, entry] of this.entries) {
        if (!entry.board.size || entry.chart.size || entry.pending) continue;
        const last = this.lastAttempt(key);
        if (at - last < WATCHLIST_SYMBOL_INTERVAL_MS) {
          earliest = Math.min(earliest, last + WATCHLIST_SYMBOL_INTERVAL_MS);
        } else if (!chosen || last < this.lastAttempt(chosen[0])) chosen = [key, entry];
      }
      if (!chosen) { this.scheduleBoard(earliest - at); return; }
      if (!this.budget.reserve(at)) { this.scheduleBoard(MINUTE); return; }
      const controller = new AbortController();
      this.boardRequest = { controller, scope: requestScope };
      try {
        await this.request(...chosen, controller.signal);
        if (!controller.signal.aborted) this.failureCount = 0;
      } catch (error) {
        if (!controller.signal.aborted) {
          if (isMarketQuotaError(error)) this.boardPausedUntil = Math.max(this.boardPausedUntil, error.until);
          else if (!(error instanceof LiveExtendedResponseError) || error.status !== 404) {
            this.failureCount++;
            const delay = Math.min(30 * MINUTE, 2 ** Math.min(5, this.failureCount) * MINUTE);
            const retryAt = error instanceof LiveExtendedResponseError ? error.retryAt : 0;
            this.boardPausedUntil = Math.max(this.boardPausedUntil, now() + delay, retryAt);
          }
        }
      } finally {
        this.boardRequest = undefined;
      }
      this.scheduleBoard(Math.max(at + MINUTE, this.budget.next(now()), this.boardPausedUntil) - now());
    } finally {
      this.checking = false;
      this.cleanupBoardEnvironment();
    }
  }
}

export function currentExtendedQuoteScope(): string | undefined {
  const { userId, epoch } = accessState.getSnapshot();
  return userId ? `${userId}:${epoch}` : undefined;
}

const shared = new ExtendedQuotePolls({
  fetchQuote: (symbol, signal) => fetchLiveExtendedQuote(symbol, { signal }),
  calendar: marketCalendar,
  now: () => Date.now(),
  visible: () => typeof document === 'undefined' || document.visibilityState !== 'hidden',
  visibilityTarget: typeof document === 'undefined' ? undefined : document,
  scope: currentExtendedQuoteScope,
  canRequest: () => marketProxyAccess.canRequest(),
  subscribeAccess: marketProxyAccess.subscribe,
});

export function subscribeLiveExtendedQuote(symbol: string, listener: Listener, mode: 'chart' | 'board' = 'chart') {
  return shared.subscribe(symbol, mode, listener);
}
