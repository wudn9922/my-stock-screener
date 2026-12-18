/** Build-time Web Push configuration and account-scoped notification navigation. */
import { parseLaunchParams } from '../app/LaunchParams';
import { installPlatform } from '../pwa/install';

const PUBLIC_KEY_PATTERN = /^B[A-Za-z0-9_-]{86}$/;

export function configuredPublicKey(value: unknown = import.meta.env?.VITE_WEB_PUSH_PUBLIC_KEY): string {
  return typeof value === 'string' && PUBLIC_KEY_PATTERN.test(value.trim()) ? value.trim() : '';
}
export const WEB_PUSH_PUBLIC_KEY = configuredPublicKey();
export const webPushEnabled = () => WEB_PUSH_PUBLIC_KEY !== '';

const base = () => new URL(import.meta.env?.BASE_URL || '/', location.origin);
export const pushScope = () => new URL('push/', base()).href;
export const pushScript = () => new URL('push-sw.js', base()).href;
const WORKER_REFRESH_MS = 10 * 60 * 1000;
const TAP_PULL_DELAYS_MS = [0, 500, 1500, 3000, 6000, 10000];
const TAP_DB = 'atlas-push-tap';
const TAP_STORE = 'tap';
const TAP_TTL_MS = 120000;
const PUSH_RETENTION_MS = 24 * 60 * 60 * 1000;
const FRESH_WITNESS_MS = 120000;
const WITNESS_WRITE_MS = 30000;
const OPEN_LIMIT_MS = 2000;
const PULL_LIMIT_MS = 5000;
const PUSH_POLL_MS = 30000;
const RESUME_EVIDENCE_MS = 10000;
const NATIVE_REPLY_MS = 500;
const PUSH_ID = /^[A-Za-z0-9-]{1,80}$/;

type Timed = { id: string; at: number };
type Tap = Timed & { url: string };
type Shown = Tap & { listed: boolean; seenAt?: number };
type Inbox = { taps?: Tap[]; pushes?: Shown[]; handled?: Timed[] };

/** Matches the encrypted Edge payload; no raw account identifier is put in web storage or URLs. */
export async function pushRoutingScope(userId: string): Promise<string> {
  const bytes = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(`atlas-push-route-v1:${userId}`)));
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function validRecord(entry: Timed, at: number, ttl: number) {
  return typeof entry?.id === 'string' && PUSH_ID.test(entry.id) && Number.isFinite(entry.at)
    && at - entry.at >= -5000 && at - entry.at <= ttl;
}

/**
 * Resumed WebKit can leave an IndexedDB open or transaction pending forever.
 * Expiration/abort disarms the callbacks, closes late connections and aborts
 * in-progress writes so a timed-out generation cannot take another tap.
 */
function tapStore<T>(mode: IDBTransactionMode, lease: TapRead, run: (inbox: Inbox, save: (value: Inbox) => void) => T, fallback: T): Promise<T> {
  return new Promise(resolve => {
    if (typeof indexedDB === 'undefined' || !lease.authorized() || lease.signal?.aborted) { resolve(fallback); return; }
    let request: IDBOpenDBRequest;
    try { request = indexedDB.open(TAP_DB, 1); } catch { resolve(fallback); return; }
    let finished = false;
    let db: IDBDatabase | undefined;
    let transaction: IDBTransaction | undefined;
    const close = (value: T) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      lease.signal?.removeEventListener('abort', cancel);
      db?.close();
      resolve(value);
    };
    const cancel = () => {
      if (finished) return;
      try { transaction?.abort(); } catch { /* Already closed. */ }
      close(fallback);
    };
    const openDeadline = Date.now() + OPEN_LIMIT_MS;
    const timer = setTimeout(cancel, OPEN_LIMIT_MS);
    lease.signal?.addEventListener('abort', cancel, { once: true });
    request.onupgradeneeded = () => {
      if (finished || !lease.authorized() || Date.now() >= openDeadline) { request.transaction?.abort(); return; }
      request.result.createObjectStore(TAP_STORE);
    };
    request.onerror = request.onblocked = cancel;
    request.onsuccess = () => {
      db = request.result;
      if (finished) { db.close(); return; }
      if (!lease.authorized() || Date.now() >= openDeadline) { cancel(); return; }
      clearTimeout(timer);
      try {
        let result = fallback;
        transaction = db.transaction(TAP_STORE, mode);
        const store = transaction.objectStore(TAP_STORE);
        const key = 'account:' + lease.recipient;
        const read = store.get(key);
        read.onsuccess = () => {
          if (finished || !lease.authorized()) { cancel(); return; }
          result = run(read.result ?? {}, value => {
            if (!finished && lease.authorized()) store.put(value, key);
          });
        };
        transaction.oncomplete = () => close(lease.authorized() ? result : fallback);
        transaction.onerror = transaction.onabort = cancel;
      } catch { cancel(); }
    };
  });
}

/** URL validation is deliberately independent of route fallback/Liff unwrapping. */
export function notificationUrl(value: unknown, root: URL): URL | null {
  if (typeof value !== 'string') return null;
  let url: URL;
  try { url = new URL(value, root); } catch { return null; }
  if (url.origin !== root.origin || url.pathname !== root.pathname || url.username || url.password) return null;
  if (!url.search) return new URL(root); // An explicitly tapped test notification opens the app root.
  // The existing account event digest navigates to its recipient's own watchlist.
  if (url.searchParams.get('page') === 'watchlist') return new URL('?page=watchlist', root);
  if (url.searchParams.get('page') !== 'chart') return null;
  const launch = parseLaunchParams(url.search);
  if (!launch?.symbol || launch.error || launch.ignoredTimeframe) return null;
  const target = new URL(root);
  target.searchParams.set('page', 'chart');
  target.searchParams.set('symbol', launch.symbol);
  if (launch.timeframe) target.searchParams.set('tf', launch.timeframe);
  return target;
}

interface TapRead {
  recipient: string;
  /** Rechecked inside the write transaction as well as before routing. */
  authorized: () => boolean;
  root: URL;
  signal?: AbortSignal;
  now?: () => number;
}

/** Consume the same ID at most once, even when both the iOS guess and explicit SW message arrive. */
export function takeRecordedTap(read: TapRead, id?: string, fromWindowLaunch = false) {
  return tapStore('readwrite', read, (inbox, save) => {
    const at = read.now?.() ?? Date.now();
    const live = (inbox.taps ?? []).filter(row => validRecord(row, at, TAP_TTL_MS));
    const handled = (inbox.handled ?? []).filter(row => validRecord(row, at, PUSH_RETENTION_MS));
    const candidate = live.find(row => (!id || row.id === id) && !handled.some(done => done.id === row.id));
    const url = candidate && notificationUrl(candidate.url, read.root);
    // A fallback launch explicitly chooses one ID. Later polls must not reopen already
    // queued clicks older than the user's chosen launch. A genuinely newer tap is retained.
    const retired = url && candidate ? live.filter(row =>
      row.id === candidate.id || fromWindowLaunch && row.at <= candidate.at) : [];
    const retiredIds = new Set(retired.map(row => row.id));
    const taps = live.filter(row => row.id !== candidate?.id && !retiredIds.has(row.id));
    if (taps.length !== (inbox.taps ?? []).length) save({
      ...inbox, taps, handled: [...retired.map(row => ({ id: row.id, at })), ...handled],
    });
    return url && candidate ? { id: candidate.id, url } : null;
  }, null);
}

async function observeDismissedPush(
  registration: Pick<ServiceWorkerRegistration, 'getNotifications'>, read: TapRead, inferClick: boolean,
) {
  const rows = await tapStore('readonly', read, inbox => inbox.pushes ?? [], null);
  if (!rows || !read.authorized()) return null;
  if (!rows.length) return { tap: null };
  const at = read.now?.() ?? Date.now();
  const valid = rows.filter(row => validRecord(row, at, PUSH_RETENTION_MS) && notificationUrl(row.url, read.root));
  let listed = new Set<unknown>();
  if (valid.length) {
    try {
      const shown = await registration.getNotifications();
      listed = new Set(shown.map(notification => (notification.data as { pushId?: unknown } | null)?.pushId));
    } catch { return null; } // Error/timeout is not an empty notification tray.
  }
  // A listed notification can be retained all day, but infer a tap only after the same
  // registration actually saw that ID recently. Clear All, expiry, and non-listing stay ambiguous.
  const missing = valid.filter(row => row.listed && !listed.has(row.id));
  const witnessAge = missing.length === 1 ? at - (missing[0].seenAt ?? missing[0].at) : Infinity;
  const disappeared = inferClick && witnessAge >= -5000 && witnessAge <= FRESH_WITNESS_MS ? missing[0] : undefined;
  const noLongerListed = new Set(missing.map(row => row.id));
  const discard = new Set([...(inferClick ? missing : []), ...rows.filter(row => !validRecord(row, at, PUSH_RETENTION_MS))].map(row => row.id));
  const witness = new Set(valid.filter(row => listed.has(row.id) && (!row.listed || at - (row.seenAt ?? row.at) >= WITNESS_WRITE_MS))
    .map(row => row.id));
  if (!read.authorized()) return null;
  if (!discard.size && !witness.size && !noLongerListed.size) return { tap: null };
  // After the async system listing, recheck ownership, deadline and the same stored ID.
  return tapStore('readwrite', read, (inbox, save) => {
    const current = inbox.pushes ?? [];
    const handled = (inbox.handled ?? []).filter(row => validRecord(row, at, PUSH_RETENTION_MS));
    const candidate = disappeared && !handled.some(row => row.id === disappeared.id)
      && current.find(row => row.id === disappeared.id && row.listed && validRecord(row, at, PUSH_RETENTION_MS));
    const url = candidate && notificationUrl(candidate.url, read.root);
    const pushes = current.filter(row => !discard.has(row.id))
      .map(row => witness.has(row.id) ? { ...row, listed: true, seenAt: at }
        : noLongerListed.has(row.id) ? { ...row, listed: false } : row);
    if (pushes.length !== current.length || witness.size || noLongerListed.size) save({
      ...inbox, pushes, handled: url && candidate ? [{ id: candidate.id, at }, ...handled] : handled,
    });
    return { tap: url && candidate ? { id: candidate.id, url } : null };
  }, null);
}

export async function takeDismissedPush(
  registration: Pick<ServiceWorkerRegistration, 'getNotifications'>, read: TapRead, inferClick = true,
) {
  return (await observeDismissedPush(registration, read, inferClick))?.tap ?? null;
}

/** Native-click-only memory reply when the worker proved that its storage write failed. */
function takeNativeFallback(worker: ServiceWorker | null | undefined, tapId: string, script: string, read: TapRead) {
  if (!read.authorized() || worker?.scriptURL !== script || typeof worker.postMessage !== 'function') return Promise.resolve(null);
  return new Promise<{ id: string; url: URL } | null>(resolve => {
    const channel = new MessageChannel();
    const finish = (url: URL | null) => {
      clearTimeout(timer);
      read.signal?.removeEventListener('abort', cancel);
      channel.port1.close();
      resolve(url && read.authorized() ? { id: tapId, url } : null);
    };
    const cancel = () => finish(null);
    const timer = setTimeout(cancel, NATIVE_REPLY_MS);
    read.signal?.addEventListener('abort', cancel, { once: true });
    channel.port1.onmessage = event => {
      const url = event.data?.id === tapId ? notificationUrl(event.data?.url, read.root) : null;
      finish(url?.searchParams.get('page') === 'chart' ? url : null);
    };
    try { worker.postMessage({ type: 'atlas-push-take-native', tapId, recipient: read.recipient }, [channel.port2]); }
    catch { channel.port2.close(); cancel(); }
  });
}

interface PullGeneration {
  signal: AbortSignal;
  current: () => boolean;
}

/** Check wall time as well as the timer: WebKit may resume already-queued callbacks before its deadline task. */
function runBounded(run: (lease: PullGeneration) => Promise<void>) {
  const generation = new AbortController();
  const expires = Date.now() + PULL_LIMIT_MS;
  const lease = { signal: generation.signal, current: () => !generation.signal.aborted && Date.now() < expires };
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<void>(resolve => {
    timer = setTimeout(() => { generation.abort(); resolve(); }, PULL_LIMIT_MS);
  });
  return Promise.race([run(lease), deadline])
    .catch(() => {}).finally(() => { clearTimeout(timer); generation.abort(); });
}

interface NavigationAccess {
  current: () => { userId: string; epoch: number } | null;
  subscribe: (callback: () => void) => unknown;
}

/** Never rewrite OAuth URLs before the startup entry gives the go-ahead. */
export function startPushNavigation(access?: NavigationAccess) {
  if (!webPushEnabled() || !('serviceWorker' in navigator)) return () => Promise.resolve();
  const workers = navigator.serviceWorker;
  const root = base();
  const script = pushScript();
  const launchId = () => {
    // Fragments are never sent to the server or access logs.
    const id = new URLSearchParams(new URL(location.href).hash.slice(1)).get('atlasPushTap');
    return id && PUSH_ID.test(id) ? id : undefined;
  };
  let windowTap = launchId();
  let windowTapExpires = Date.now() + TAP_TTL_MS;
  let ready = false;
  let pulling: Promise<void> | null = null;
  let cachedScope: { userId: string; value: Promise<string> } | undefined;
  let leaseEpoch: number | undefined;
  let consumed = new Map<string, number>();
  let poll: ReturnType<typeof setInterval> | undefined;
  const browser = navigator as Navigator & { standalone?: boolean };
  const iosHomeScreen = browser.standalone === true
    || (typeof matchMedia === 'function' && matchMedia('(display-mode: standalone)').matches
      && installPlatform(browser) === 'ios');
  const visible = () => typeof document === 'undefined' || document.visibilityState === 'visible';
  let wasVisible = visible();
  let visibilityGeneration = 0;
  let resumeEvidenceUntil = 0;
  let recordedResume = false;
  const recordBackground = () => {
    visibilityGeneration++;
    recordedResume = false;
    resumeEvidenceUntil = 0;
  };
  const grantResumeEvidence = () => {
    if (!iosHomeScreen || recordedResume) return undefined;
    visibilityGeneration++;
    recordedResume = true;
    resumeEvidenceUntil = Date.now() + RESUME_EVIDENCE_MS;
    return visibilityGeneration;
  };

  const readAccess = async (lease: PullGeneration): Promise<TapRead | null> => {
    const owner = access?.current();
    if (!ready || !owner || !visible() || !lease.current()) return null;
    if (leaseEpoch !== owner.epoch) {
      leaseEpoch = owner.epoch;
      consumed = new Map();
    }
    if (cachedScope?.userId !== owner.userId)
      cachedScope = { userId: owner.userId, value: pushRoutingScope(owner.userId) };
    const visibility = visibilityGeneration;
    const recipient = await cachedScope.value;
    return { recipient, root, signal: lease.signal, authorized: () => {
      const current = access?.current();
      return lease.current() && visibilityGeneration === visibility && visible() && current?.userId === owner.userId && current.epoch === owner.epoch;
    } };
  };

  const handledHere = (id: string) => {
    const owner = access?.current();
    return !!owner && owner.epoch === leaseEpoch && Date.now() - (consumed.get(id) ?? -Infinity) <= TAP_TTL_MS;
  };
  const clearHandledHint = (id: string) => {
    if (!handledHere(id)) return false;
    if (windowTap === id) windowTap = undefined;
    const url = new URL(location.href);
    if (launchId() === id) {
      url.hash = '';
      history.replaceState(history.state, '', url.href);
    }
    return true;
  };

  const open = (tap: { id: string; url: URL }, read: TapRead) => {
    if (!read.authorized()) return false;
    if (clearHandledHint(tap.id)) return true;
    resumeEvidenceUntil = 0; // An actual tap takes precedence over guessing from a disappearance.
    const nowMs = Date.now();
    for (const [id, handledAt] of consumed) if (nowMs - handledAt > TAP_TTL_MS) consumed.delete(id);
    consumed.set(tap.id, nowMs);
    // A fallback launch replaces just its opaque one-time URL; never records it in Back history.
    const replace = windowTap === tap.id || launchId() === tap.id;
    if (replace) windowTap = undefined;
    const now = new URL(location.href);
    const same = now.pathname === tap.url.pathname && now.searchParams.get('page') === tap.url.searchParams.get('page')
      && now.searchParams.get('symbol') === tap.url.searchParams.get('symbol')
      && now.searchParams.get('tf') === tap.url.searchParams.get('tf')
      && !now.searchParams.has('view');
    if (same && !replace) return true;
    if (replace) history.replaceState(null, '', tap.url.href);
    else history.pushState(null, '', tap.url.href);
    dispatchEvent(new PopStateEvent('popstate'));
    return true;
  };

  workers.addEventListener('message', (event: MessageEvent) => {
    const source = event.source as ServiceWorker | null;
    const data = event.data as { type?: string; tapId?: string; fromMemory?: boolean } | null;
    if (source?.scriptURL !== script || data?.type !== 'atlas-push-open' || typeof data.tapId !== 'string' || !PUSH_ID.test(data.tapId)) return;
    const id = data.tapId;
    void runBounded(async lease => {
      const read = await readAccess(lease);
      if (!read?.authorized()) return;
      const tap = data.fromMemory === true
        ? await takeNativeFallback(source, id, script, read)
        : await takeRecordedTap(read, id, windowTap === id);
      if (tap ? open(tap, read) : read.authorized() && handledHere(id)) event.ports[0]?.postMessage(id);
    });
  });

  const registrationForTap = async () => {
    const registration = await workers.getRegistration?.(pushScope());
    return registration?.scope === pushScope() ? registration : undefined;
  };
  const pullTap = (resumeGeneration?: number) => {
    if (!ready || !visible() || !access?.current()) return Promise.resolve();
    pulling ??= runBounded(async lease => {
      const registration = await registrationForTap();
      if (!registration || !lease.current()) return;
      const read = await readAccess(lease);
      if (!read) return;
      if (windowTap && Date.now() > windowTapExpires) windowTap = undefined;
      const hinted = windowTap;
      if (hinted && clearHandledHint(hinted)) return;
      const native = hinted ? await takeNativeFallback(registration.active, hinted, script, read) : null;
      if (native) { open(native, read); return; }
      const explicit = await takeRecordedTap(read, hinted, !!hinted);
      if (explicit) { open(explicit, read); return; }
      if (!hinted && iosHomeScreen) {
        const resumeDeadline = resumeEvidenceUntil;
        const pendingResume = resumeDeadline !== 0 && Date.now() < resumeDeadline;
        const infer = pendingResume && resumeGeneration === visibilityGeneration;
        // A normal poll or focus callback must neither infer the click nor
        // erase the old tray witness while the actual restore is examining it.
        if (pendingResume && !infer) return;
        const observation = await observeDismissedPush(registration, infer ? {
          ...read, authorized: () => read.authorized() && resumeEvidenceUntil === resumeDeadline && Date.now() < resumeDeadline,
        } : read, infer);
        // One completed observation per real return. A timeout or rejected listing
        // does not spend that return's short retry window.
        if (infer && observation && read.authorized() && resumeEvidenceUntil === resumeDeadline) resumeEvidenceUntil = 0;
        if (observation?.tap) open(observation.tap, read);
      }
    }).finally(() => { pulling = null; });
    return pulling;
  };
  const watch = () => {
    const active = iosHomeScreen && ready && visible() && !!access?.current();
    if (active && poll === undefined) poll = setInterval(pullTap, PUSH_POLL_MS);
    if (!active && poll !== undefined) { clearInterval(poll); poll = undefined; }
  };
  // navigate() to a fragment can reuse the same document, especially after bfcache restore.
  if (typeof addEventListener === 'function') addEventListener('hashchange', () => {
    const hinted = launchId();
    if (!hinted || clearHandledHint(hinted) || hinted === windowTap) return;
    windowTap = hinted;
    windowTapExpires = Date.now() + TAP_TTL_MS;
    void pullTap();
  });
  workers.startMessages?.();
  const refreshWorker = () => { void runBounded(async lease => {
    const registration = await registrationForTap();
    if (lease.current()) await registration?.update();
  }); };
  refreshWorker();
  let refreshedAt = Date.now();
  if (typeof document !== 'undefined') {
    const foreground = (resumeGeneration?: number) => {
      watch();
      if (!visible()) return;
      // notificationclick may still be in flight while iOS resumes the page.
      for (const delay of TAP_PULL_DELAYS_MS) setTimeout(() => pullTap(resumeGeneration), delay);
      if (Date.now() - refreshedAt < WORKER_REFRESH_MS) return;
      refreshedAt = Date.now();
      refreshWorker();
    };
    document.addEventListener('visibilitychange', () => {
      const nowVisible = visible();
      let resumeGeneration: number | undefined;
      if (nowVisible !== wasVisible) {
        if (nowVisible) resumeGeneration = grantResumeEvidence();
        else recordBackground();
        wasVisible = nowVisible;
      }
      foreground(resumeGeneration);
    });
    if (iosHomeScreen && typeof addEventListener === 'function') {
      addEventListener('focus', () => foreground());
      addEventListener('pagehide', recordBackground);
      addEventListener('pageshow', event => {
        const restored = visible() && (event as PageTransitionEvent).persisted === true;
        foreground(restored ? grantResumeEvidence() : undefined);
      });
    }
  }
  access?.subscribe(() => { watch(); void pullTap(); });
  return () => {
    ready = true;
    watch();
    return pullTap();
  };
}
