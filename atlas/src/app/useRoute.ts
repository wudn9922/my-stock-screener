import { useCallback, useEffect, useRef, useState } from 'react';
import { parseRoute, sameRoute, serializeRoute, type Page, type Route } from './routes';

export interface NavigationState {
  route: Route;
  /** Increments on every user navigation (push/pop), not on URL syncs (`replace`). */
  id: number;
  /** `url`: page load or back/forward; `app`: an in-app navigation (search, lists, tabs). */
  source: 'url' | 'app';
  /** `history.state` of the entry (e.g. the list a chart was opened from); kept across URL syncs. */
  state: unknown;
}

function currentUrl(route: Route) {
  return `${window.location.pathname}${serializeRoute(route)}`;
}

/** History-API routing over query parameters; back/forward re-parse the URL. */
export function useRoute(fallback: Page) {
  const [state, setState] = useState<NavigationState>(() => {
    const parsed = parseRoute(window.location.search, fallback);
    if (parsed.rewrite) window.history.replaceState(window.history.state, '', currentUrl(parsed.route));
    return { route: parsed.route, id: 1, source: 'url', state: window.history.state };
  });
  // Keep a synchronous navigation snapshot. React may batch or replay state updaters;
  // browser history must change only once and not from a stale render.
  const latest = useRef(state);
  const publish = useCallback((next: NavigationState) => {
    latest.current = next;
    setState(next);
  }, []);
  useEffect(() => {
    const pop = () => {
      const parsed = parseRoute(window.location.search, fallback);
      if (parsed.rewrite) window.history.replaceState(window.history.state, '', currentUrl(parsed.route));
      publish({ route: parsed.route, id: latest.current.id + 1, source: 'url', state: window.history.state });
    };
    window.addEventListener('popstate', pop);
    // A notification can change the URL between the initial render and this effect.
    // Reconcile after subscribing so a tap already acknowledged by the push worker isn't lost.
    if (!sameRoute(parseRoute(window.location.search, fallback).route, latest.current.route)) pop();
    return () => window.removeEventListener('popstate', pop);
  }, [fallback, publish]);
  /**
   * User navigation: pushes a history entry (or replaces it when `replace`). `state` is stored on the entry (only
   * this page load reads it); the same URL again replaces the entry so its state is current.
   */
  const navigate = useCallback((route: Route, options: { replace?: boolean; state?: unknown } = {}) => {
    const url = currentUrl(route);
    const state = options.state ?? null;
    if (options.replace || `${window.location.pathname}${window.location.search}` === url) window.history.replaceState(state, '', url);
    else window.history.pushState(state, '', url);
    publish({ route, id: latest.current.id + 1, source: 'app', state });
  }, [publish]);
  /** Keeps the URL in sync with the active entry, never a different navigation or page. */
  const syncRoute = useCallback((route: Route, navigationId: number) => {
    const current = latest.current;
    if (current.id !== navigationId || current.route.page !== route.page || sameRoute(current.route, route)) return;
    // Safari can update location for Back before React sees the popstate. A chart
    // that is leaving must not replace the watchlist (or another stock) entry.
    if (!sameRoute(parseRoute(window.location.search, fallback).route, current.route)) return;
    window.history.replaceState(window.history.state, '', currentUrl(route));
    publish({ ...current, route });
  }, [fallback, publish]);
  return { ...state, navigate, syncRoute };
}
