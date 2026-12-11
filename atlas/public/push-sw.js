/*
 * Atlas push-only worker (registered at <base>push/ only after the user turns on notifications).
 *
 * Deliberately NO fetch handler and NO CacheStorage: the screener deployment stays memory-only
 * (ADR-016) and the retired offline shell worker (sw.js) is not reintroduced. Its scope does not
 * contain any Atlas page, so it never controls or intercepts a page either.
 *
 * Tap handoff: iOS runs the push/click handlers in a worker instance the page cannot reach, delivers no
 * message to a resumed Home Screen app, and openWindow does not move it. So a tap also records the chart
 * URL in a small IndexedDB store that the page takes (and deletes) when it comes to the foreground.
 * iOS may also bring the app forward without firing notificationclick at all (a tap while Atlas is open,
 * or just after leaving it), so each push records a bounded set of coexisting notifications: the iOS Home
 * Screen app treats that notification disappearing within two minutes as a tap (see pushConfig.ts).
 * Push requires the account's cloud storage grant (user-settings checks it on every push request), and the
 * records are only public chart URLs that expire within minutes.
 */
const scopeURL = new URL(self.registration.scope);
// The Atlas app root is the parent of this worker's push/ scope.
const atlasRoot = new URL('../', scopeURL);
const iconURL = new URL('icon-192.png', atlasRoot).href;
const badgeURL = new URL('badge-96.png', atlasRoot).href;
const TAP_DB = 'atlas-push-tap';
const TAP_STORE = 'tap';
const TAP_KEY = 'latest';
const PUSH_KEY = 'push';
const MAX_RECENT = 16;
const PUSH_TTL_MS = 120000;

// Keep the newest record at the top level so older pages/workers still understand it.
function updatePush(store, update) {
  const read = store.get(PUSH_KEY);
  read.onsuccess = () => {
    const row = read.result;
    const { previous = [], ...latest } = row || {};
    const rows = update(row ? [latest, ...previous] : []);
    if (rows.length) store.put({ ...rows[0], previous: rows.slice(1, MAX_RECENT) }, PUSH_KEY);
    else store.delete(PUSH_KEY);
  };
}

function atlasURL(value) {
  try {
    const url = new URL(String(value || ''), atlasRoot);
    if (url.origin === atlasRoot.origin && url.pathname.startsWith(atlasRoot.pathname)) return url.href;
  } catch {
    // Fall through to the app root.
  }
  return atlasRoot.href;
}

/** Run one request against the tap store; resolves when its transaction commits. */
function tapStore(mode, run) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(TAP_DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(TAP_STORE);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction(TAP_STORE, mode);
      run(transaction.objectStore(TAP_STORE));
      transaction.oncomplete = () => { db.close(); resolve(); };
      transaction.onerror = transaction.onabort = () => { db.close(); reject(transaction.error); };
    };
  });
}
// An explicit tap consumes only its own fallback record; other stock notifications can still be tapped.
const saveTap = (url, id) => tapStore('readwrite', (store) => {
  store.put({ url, at: Date.now() }, TAP_KEY);
  updatePush(store, (rows) => rows.filter(row => id ? row.id !== id : row.url !== url));
}).catch(() => {});
const clearTap = () => tapStore('readwrite', (store) => store.delete(TAP_KEY)).catch(() => {});

self.addEventListener('install', () => { self.skipWaiting(); });
self.addEventListener('activate', (event) => { event.waitUntil(self.clients.claim()); });

self.addEventListener('push', (event) => {
  let message = {};
  try {
    message = event.data ? event.data.json() : {};
  } catch {
    message = { body: event.data ? event.data.text() : '' };
  }
  // Every push must show a notification (iOS/Chrome revoke silent subscriptions).
  const title = String(message.title || 'Atlas 提醒').slice(0, 120);
  const url = atlasURL(message.url);
  const pushId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  event.waitUntil((async () => {
    await self.registration.showNotification(title, {
      body: String(message.body || '').slice(0, 500),
      icon: iconURL,
      badge: badgeURL,
      tag: String(message.tag || 'atlas'),
      renotify: true,
      timestamp: Number(message.ts) || Date.now(),
      data: { url, pushId },
      lang: 'zh-Hant',
    });
    await rememberPush(pushId, url);
  })());
});

/** Record the shown notification; `listed` says whether this platform reports it in getNotifications(). */
async function rememberPush(id, url) {
  let shownIds = new Set();
  try {
    const shown = await self.registration.getNotifications();
    shownIds = new Set(shown.map(notification => notification.data && notification.data.pushId));
  } catch { /* Without a listing the page never guesses a tap from this push. */ }
  const at = Date.now();
  // A tag replacement removes the old notification without a tap. Retain only earlier IDs
  // still observed together with the newly shown notification.
  await tapStore('readwrite', (store) => updatePush(store, (rows) => [
    { id, url, at, listed: shownIds.has(id) },
    ...rows.filter(row => row.id !== id && shownIds.has(row.id) && at - row.at <= PUSH_TTL_MS),
  ])).catch(() => {});
}

function routeInWindow(client, url) {
  const channel = new MessageChannel();
  let timer;
  return new Promise((resolve) => {
    timer = setTimeout(() => resolve(false), 750);
    channel.port1.onmessage = (event) => resolve(event.data === url);
    client.postMessage({ type: 'atlas-push-open', url }, [channel.port2]);
  }).finally(() => {
    clearTimeout(timer);
    channel.port1.close();
  });
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = atlasURL(event.notification.data && event.notification.data.url);
  event.waitUntil((async () => {
    // Record first: on iOS this is the only path that reaches a resumed app.
    await saveTap(url, event.notification.data && event.notification.data.pushId);
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const open = windows.find((client) => {
      try { return new URL(client.url).pathname.startsWith(atlasRoot.pathname); } catch { return false; }
    });
    if (open) {
      // Prefer in-page routing to keep the active Atlas session and workspace. Focus can be refused
      // (iOS Home Screen apps), so route the window whether or not focusing it worked.
      let target = open;
      try { target = (await open.focus()) || open; } catch { /* Route the unfocused window below. */ }
      try {
        if (await routeInWindow(target, url)) { await clearTap(); return; }
      } catch { /* Fall back to navigation with the actual stock URL. */ }
      // Keep the tap record after navigate(): iOS can still list a Home Screen app the user just left and
      // resolve navigate() without moving it, so only an acknowledged in-page route clears the record. A page
      // that did navigate takes the record at startup for the URL it already shows, which changes nothing.
      try {
        const navigated = await open.navigate(url);
        if (navigated) {
          await navigated.focus();
          return;
        }
      } catch { /* The original window may already have closed. */ }
    }
    await self.clients.openWindow(url).catch(() => null);
  })());
});
