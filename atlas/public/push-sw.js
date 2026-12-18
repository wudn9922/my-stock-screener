/*
 * Atlas opt-in push-only worker. No fetch handler or CacheStorage.
 * Worker and page share a short-lived, per-account tap inbox in IndexedDB.
 * Window URLs and messages carry only an opaque notification ID. Only the page
 * with the matching verified account may consume and navigate to the chart.
 */
const scopeURL = new URL(self.registration.scope);
const atlasRoot = new URL('../', scopeURL);
const iconURL = new URL('icon-192.png', atlasRoot).href;
const badgeURL = new URL('badge-96.png', atlasRoot).href;
const TAP_DB = 'atlas-push-tap';
const TAP_STORE = 'tap';
const MAX_RECENT = 16;
const TAP_TTL_MS = 120000;
const PUSH_RETENTION_MS = 24 * 60 * 60 * 1000;
const RECIPIENT = /^[A-Za-z0-9_-]{43}$/;
const PUSH_ID = /^[A-Za-z0-9-]{1,80}$/;
const INBOX_LIMIT_MS = 1500;
const NATIVE_HANDOFF_MS = 15000;
const nativeTaps = new Map();
const usedNativeTaps = new Map();

function atlasURL(value) {
  try {
    const url = new URL(String(value || ''), atlasRoot);
    if (url.origin === atlasRoot.origin && url.pathname === atlasRoot.pathname) return url.href;
  } catch { /* Fall through to the app root. */ }
  return atlasRoot.href;
}

function updateInbox(recipient, update) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(TAP_DB, 1);
    let finished = false, db, transaction;
    const deadline = Date.now() + INBOX_LIMIT_MS;
    const finish = (ok, error) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      db?.close();
      if (ok) resolve();
      else reject(error);
    };
    const cancel = () => {
      if (finished) return;
      let uncertain = false;
      try { transaction?.abort(); } catch { uncertain = true; } // May already have committed.
      finish(false, { uncertain });
    };
    const timer = setTimeout(cancel, INBOX_LIMIT_MS);
    request.onupgradeneeded = () => {
      if (finished || Date.now() >= deadline) { request.transaction?.abort(); return; }
      request.result.createObjectStore(TAP_STORE);
    };
    request.onerror = request.onblocked = () => finish(false);
    request.onsuccess = () => {
      db = request.result;
      if (finished) { db.close(); return; }
      if (Date.now() >= deadline) { cancel(); return; }
      try {
        transaction = db.transaction(TAP_STORE, 'readwrite');
        const store = transaction.objectStore(TAP_STORE);
        const key = 'account:' + recipient;
        const read = store.get(key);
        read.onsuccess = () => {
          if (finished || Date.now() >= deadline) { cancel(); return; }
          const { taps = [], pushes = [], handled = [] } = read.result || {};
          const now = Date.now();
          const fresh = (rows, ttl) => rows.filter(row => now - row.at <= ttl);
          store.put(update({ taps: fresh(taps, TAP_TTL_MS).slice(0, MAX_RECENT),
            pushes: fresh(pushes, PUSH_RETENTION_MS).slice(0, MAX_RECENT),
            handled: fresh(handled, PUSH_RETENTION_MS) }), key);
        };
        transaction.oncomplete = () => finish(true);
        transaction.onerror = transaction.onabort = () => finish(false);
      } catch { cancel(); }
    };
  });
}

function isAtlasClient(client) {
  try {
    const location = new URL(client.url);
    return location.origin === atlasRoot.origin && location.pathname === atlasRoot.pathname;
  } catch { return false; }
}

function publicChartURL(value) {
  const url = new URL(atlasURL(value));
  return url.searchParams.get('page') === 'chart'
    && /^[A-Za-z0-9^._=-]{1,32}$/.test(url.searchParams.get('symbol') || '') ? url.href : null;
}

/** The fallback is memory-only native click evidence. Only an Atlas window with the same scope can take it. */
self.addEventListener('message', event => {
  const data = event.data;
  const port = event.ports?.[0];
  if (!port || data?.type !== 'atlas-push-take-native' || !isAtlasClient(event.source)) return;
  const tap = nativeTaps.get(data.tapId);
  if (tap && tap.expires > Date.now() && tap.recipient === data.recipient) {
    usedNativeTaps.set(data.tapId, Date.now());
    nativeTaps.delete(data.tapId);
    port.postMessage({ id: data.tapId, url: tap.url });
    tap.finish();
  } else port.postMessage(null);
});

function nativeHandoff(id, recipient, url) {
  const current = nativeTaps.get(id);
  if (current) return current.wait;
  if (usedNativeTaps.has(id)) return undefined;
  let finish, timer;
  const wait = new Promise(resolve => { finish = resolve; });
  const expire = () => { clearTimeout(timer); nativeTaps.delete(id); finish(); };
  nativeTaps.set(id, { url, recipient, expires: Date.now() + NATIVE_HANDOFF_MS, finish: expire, wait });
  timer = setTimeout(expire, NATIVE_HANDOFF_MS);
  return wait;
}

self.addEventListener('install', () => { self.skipWaiting(); });
self.addEventListener('activate', (event) => { event.waitUntil(self.clients.claim()); });

self.addEventListener('push', (event) => {
  let message = {};
  try {
    message = event.data ? event.data.json() : {};
  } catch {
    message = { body: event.data ? event.data.text() : '' };
  }
  const title = String(message.title || 'Atlas 提醒').slice(0, 120);
  const url = atlasURL(message.url);
  const recipient = typeof message.routingScope === 'string' && RECIPIENT.test(message.routingScope) ? message.routingScope : null;
  const pushId = crypto.randomUUID();
  const tag = String(message.tag || 'atlas');
  event.waitUntil((async () => {
    // Web Push must remain visible; legacy notifications without owner evidence
    // still appear, but cannot automatically navigate an account's app.
    await self.registration.showNotification(title, {
      body: String(message.body || '').slice(0, 500),
      icon: iconURL, badge: badgeURL, tag, renotify: true,
      timestamp: Number(message.ts) || Date.now(),
      data: { url, pushId, recipient },
      lang: 'zh-Hant',
    });
    if (!recipient) return;
    let listed = false;
    try {
      const shown = await self.registration.getNotifications();
      listed = shown.some(notification => notification.data?.pushId === pushId);
    } catch { /* No reliable listing: the page cannot infer this notification was tapped. */ }
    // Only the same tag is replaced. A transient/instance-specific listing
    // must not discard other notifications whose push was already witnessed.
    await updateInbox(recipient, inbox => {
      if (!inbox.handled.some(row => row.id === pushId) && !inbox.taps.some(row => row.id === pushId))
        inbox.pushes = [{ id: pushId, url, at: Date.now(), tag, listed, ...(listed ? { seenAt: Date.now() } : {}) },
          ...inbox.pushes.filter(row => row.tag !== tag)].slice(0, MAX_RECENT);
      return inbox;
    }).catch(() => {});
  })());
});

function routeInWindow(client, tapId, fromMemory) {
  const channel = new MessageChannel();
  let timer;
  return new Promise((resolve) => {
    timer = setTimeout(() => resolve(false), 750);
    channel.port1.onmessage = (event) => resolve(event.data === tapId);
    client.postMessage({ type: 'atlas-push-open', tapId, ...(fromMemory ? { fromMemory: true } : {}) }, [channel.port2]);
  }).finally(() => {
    clearTimeout(timer);
    channel.port1.close();
  });
}

function preference(client) {
  return client.focused ? 2 : client.visibilityState === 'visible' ? 1 : 0;
}

self.addEventListener('notificationclick', (event) => {
  const { url, pushId, recipient } = event.notification.data || {};
  event.waitUntil((async () => {
    let launch = atlasRoot.href;
    let handoff;
    const now = Date.now();
    for (const [id, takenAt] of usedNativeTaps) if (now - takenAt > TAP_TTL_MS) usedNativeTaps.delete(id);
    const scoped = typeof recipient === 'string' && RECIPIENT.test(recipient)
      && typeof pushId === 'string' && PUSH_ID.test(pushId);
    if (scoped && !nativeTaps.has(pushId) && !usedNativeTaps.has(pushId)) {
      // Commit as a click before closing. The iOS observer and SW share the same ID.
      let recorded = false;
      const state = await updateInbox(recipient, inbox => {
        if (inbox.handled.some(row => row.id === pushId)) return inbox;
        recorded = true;
        inbox.taps = [{ id: pushId, url: atlasURL(url), at: Date.now() },
          ...inbox.taps.filter(row => row.id !== pushId)].slice(0, MAX_RECENT);
        inbox.pushes = inbox.pushes.filter(row => row.id !== pushId);
        return inbox;
      }).then(() => recorded ? 'stored' : 'handled', error => error?.uncertain ? 'possibly-stored' : 'unavailable');
      const chart = state === 'unavailable' && event.isTrusted === true ? publicChartURL(url) : null;
      if (chart) handoff = nativeHandoff(pushId, recipient, chart);
      if (handoff || state === 'stored' || state === 'possibly-stored') launch = new URL('#atlasPushTap=' + pushId, atlasRoot).href;
    }
    try { event.notification.close(); } catch { /* Delivery routing can still proceed. */ }
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true }).catch(() => []);
    const open = windows.filter(isAtlasClient).sort((a, b) => preference(b) - preference(a))[0];
    if (open) {
      let target = open;
      try { target = (await open.focus()) || open; } catch { /* iOS may refuse focus but still accept the route. */ }
      if (launch === atlasRoot.href) return;
      try { if (await routeInWindow(target, pushId, !!handoff)) { await handoff; return; } }
      catch { /* Fall back using the independently verified tap inbox at startup. */ }
      try {
        // Keep an in-flight OAuth return intact; the authenticated app takes the saved
        // record once it has consumed its callback. A failed ack on iOS is not permission
        // to replace credentials or oauth state.
        const current = new URL(open.url).searchParams;
        if (current.has('code') || current.has('liff.state') || current.has('error')) { await handoff; return; }
        const navigated = await open.navigate(launch);
        if (navigated) {
          await navigated.focus().catch(() => {});
          await handoff;
          return;
        }
      } catch { /* The original window may already have closed. */ }
    }
    await self.clients.openWindow(launch).catch(() => null);
    await handoff; // Keep the SW alive briefly for a verified cold-start handoff.
  })());
});
