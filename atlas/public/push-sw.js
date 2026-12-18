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
    request.onupgradeneeded = () => request.result.createObjectStore(TAP_STORE);
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error('Tap storage unavailable'));
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction(TAP_STORE, 'readwrite');
      const store = transaction.objectStore(TAP_STORE);
      const key = 'account:' + recipient;
      const read = store.get(key);
      read.onsuccess = () => {
        const { taps = [], pushes = [], handled = [] } = read.result || {};
        const now = Date.now();
        const fresh = (rows, ttl) => rows.filter(row => now - row.at <= ttl);
        store.put(update({ taps: fresh(taps, TAP_TTL_MS).slice(0, MAX_RECENT),
          pushes: fresh(pushes, PUSH_RETENTION_MS).slice(0, MAX_RECENT),
          handled: fresh(handled, PUSH_RETENTION_MS) }), key);
      };
      transaction.oncomplete = () => { db.close(); resolve(); };
      transaction.onerror = transaction.onabort = () => { db.close(); reject(transaction.error); };
    };
  });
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

function routeInWindow(client, tapId) {
  const channel = new MessageChannel();
  let timer;
  return new Promise((resolve) => {
    timer = setTimeout(() => resolve(false), 750);
    channel.port1.onmessage = (event) => resolve(event.data === tapId);
    client.postMessage({ type: 'atlas-push-open', tapId }, [channel.port2]);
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
    const scoped = typeof recipient === 'string' && RECIPIENT.test(recipient)
      && typeof pushId === 'string' && PUSH_ID.test(pushId);
    if (scoped) {
      // Commit as a click before closing the notification. Polling and the SW
      // can race, but both use its same ID and a single account transaction.
      let recorded = false;
      const saved = await updateInbox(recipient, inbox => {
        if (inbox.handled.some(row => row.id === pushId)) return inbox;
        recorded = true;
        inbox.taps = [{ id: pushId, url: atlasURL(url), at: Date.now() },
          ...inbox.taps.filter(row => row.id !== pushId)].slice(0, MAX_RECENT);
        inbox.pushes = inbox.pushes.filter(row => row.id !== pushId);
        return inbox;
      }).then(() => recorded, () => false);
      if (saved) launch = new URL('#atlasPushTap=' + pushId, atlasRoot).href;
    }
    try { event.notification.close(); } catch { /* Delivery routing can still proceed. */ }
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true }).catch(() => []);
    const open = windows.filter(client => {
      try {
        const location = new URL(client.url);
        return location.origin === atlasRoot.origin && location.pathname === atlasRoot.pathname;
      } catch { return false; }
    }).sort((a, b) => preference(b) - preference(a))[0];
    if (open) {
      let target = open;
      try { target = (await open.focus()) || open; } catch { /* iOS may refuse focus but still accept the route. */ }
      if (launch === atlasRoot.href) return;
      try { if (await routeInWindow(target, pushId)) return; }
      catch { /* Fall back using the independently verified tap inbox at startup. */ }
      try {
        // Keep an in-flight OAuth return intact; the authenticated app takes the saved
        // record once it has consumed its callback. A failed ack on iOS is not permission
        // to replace credentials or oauth state.
        const current = new URL(open.url).searchParams;
        if (current.has('code') || current.has('liff.state') || current.has('error')) return;
        const navigated = await open.navigate(launch);
        if (navigated) {
          await navigated.focus().catch(() => {});
          return;
        }
      } catch { /* The original window may already have closed. */ }
    }
    await self.clients.openWindow(launch).catch(() => null);
  })());
});
