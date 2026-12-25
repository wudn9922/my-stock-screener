// Browser requests not explicitly fulfilled by a test may only reach loopback.
// The rejecting proxy is a second boundary for traffic Playwright routes cannot
// see (e.g. service workers in WebKit, followed redirects and APIRequestContext).
import { createServer } from 'node:http';

const loopback = new Set(['127.0.0.1', 'localhost', '[::1]']);
const productionDevProxy = /^\/api\/(yahoo(?:\/events)?|fundamentals)$/;
const isWeb = (url) => ['http:', 'https:', 'ws:', 'wss:'].includes(url.protocol);
// A Web Push endpoint is itself a capability. Never print its path, even
// for short or percent-encoded tokens. Keep this in sync with webPush.ts.
const pushHosts = [
  'fcm.googleapis.com', 'gcm-http.googleapis.com', 'android.googleapis.com',
  'push.apple.com', 'notify.windows.com', 'push.services.mozilla.com',
];
function pushFamily(host) {
  return pushHosts.find((family) => host === family || host.endsWith('.' + family));
}
function safeHost(url) {
  const host = url.hostname.toLowerCase().replace(/\.$/, '');
  return pushFamily(host) ?? host;
}
function label(url) {
  const host = safeHost(url);
  if (pushFamily(host)) return host + '/[push-path-redacted]';

  const parts = url.pathname.split('/');
  const namedFunction = (host === 'supabase.co' || host.endsWith('.supabase.co')) &&
    parts[1] === 'functions' && parts[2] === 'v1' && /^[a-z][a-z0-9-]{0,62}$/.test(parts[3] ?? '');
  if (namedFunction) {
    return host + parts.slice(0, 4).join('/') + (parts.length > 4 ? '/[redacted]' : '');
  }

  let sensitiveTail = false;
  const redacted = parts.map((part) => {
    if (!part) return part;
    const hide = sensitiveTail || !/^[a-zA-Z0-9_.^-]{1,32}$/.test(part) ||
      (part.length >= 16 && /[A-Z]/.test(part) && /[a-z]/.test(part) && /[0-9]/.test(part)) ||
      (part.length >= 24 && /[0-9].*[0-9]/.test(part)) || /^[a-f0-9]{16,}$/i.test(part) ||
      /^(?:pk|sk|sb)[_.-]/i.test(part);
    if (/^(?:send|push|subscription|subscriptions|token|tokens|secret|secrets|apikey|key|keys)$/i.test(part)) {
      sensitiveTail = true;
    }
    return hide ? '[redacted]' : part;
  });
  return host + redacted.join('/');
}
const needsMock = (url) => isWeb(url) && (!loopback.has(url.hostname) || productionDevProxy.test(url.pathname));

export async function networkBoundary() {
  const violations = new Map();
  const refusedTunnels = new Map();
  const fixtureTraffic = new Map();
  const unanswered = new Set();
  const violating = new WeakSet();
  const servedByFixture = new WeakSet();
  const tally = (map, key) => map.set(key, (map.get(key) ?? 0) + 1);
  function record(label) {
    tally(violations, label);
  }
  const rejectProxyRequest = (request, response) => {
    try { record(label(new URL(request.url))); }
    catch { record('<unidentified external host>'); }
    response.writeHead(403).end();
  };
  const server = createServer(rejectProxyRequest);
  // Node removes the HTTP server's socket error handler before 'connect' and
  // 'upgrade'. A browser that resets its speculative connection would otherwise
  // raise an uncaught ECONNRESET and fail whichever test is running.
  const ignoreReset = (socket) => socket.on('error', () => {});
  server.on('connect', (request, socket) => {
    ignoreReset(socket);
    try {
      // CONNECT provides only the authority; never open a tunnel to inspect it.
      const destination = new URL('https://' + request.url);
      tally(refusedTunnels, destination.host);
    } catch { record('<unidentified external host>'); }
    socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
  });
  server.on('upgrade', (request, socket) => {
    ignoreReset(socket);
    try { record(label(new URL(request.url))); }
    catch { record('<unidentified external host>'); }
    socket.destroy();
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });

  server.unref();

  return {
    proxy: {
      server: 'http://127.0.0.1:' + server.address().port,
      bypass: 'localhost,127.0.0.1,::1',
    },
    async register(context) {
      await context.route(needsMock, async (route) => {
        violating.add(route.request());
        record(label(new URL(route.request().url())));
        await route.abort('blockedbyclient');
      });
      // A test's own page/context route that fulfilled an external HTTPS request
      // counts as fixture traffic too (see registerHttpsFixture). Aborted or
      // unmocked requests fail and are never counted here.
      context.on('requestfinished', (request) => {
        if (servedByFixture.has(request)) return;
        try {
          const url = new URL(request.url());
          if (url.protocol === 'https:' && !loopback.has(url.hostname)) tally(fixtureTraffic, url.host);
        } catch { /* unparsable URLs explain nothing */ }
      });
      // A page that navigates away drops its mocked requests, although their speculative CONNECT may already
      // have reached the proxy: Chromium reports nothing more about them, WebKit reports them as cancelled.
      // What is left here at the end was taken by a route of the test: an unmocked request is a violation
      // of its own (recorded above), and a mock that aborts has another error text.
      context.on('request', (request) => unanswered.add(request));
      context.on('requestfinished', (request) => unanswered.delete(request));
      context.on('requestfailed', (request) => {
        if (!/cancelled|net::ERR_ABORTED/i.test(request.failure()?.errorText ?? '')) unanswered.delete(request);
      });
    },
    // WebKit and Chromium may speculatively CONNECT before Playwright completes
    // an HTTPS mock. A fixture actually served in this test can explain one
    // attempt to that exact authority. The socket still gets 403, and an
    // unmocked request with a known path is never excused.
    async registerHttpsFixture(target, origin, matches, respond) {
      const base = new URL(origin);
      if (base.protocol !== 'https:' || base.origin !== origin) throw new Error('Invalid HTTPS fixture origin');
      await target.route((url) => url.origin === origin && matches(url), async (route) => {
        const result = await respond(new URL(route.request().url()));
        servedByFixture.add(route.request());
        if (result === 'abort') await route.abort('blockedbyclient');
        else await route.fulfill(result);
        tally(fixtureTraffic, base.host);
      });
    },
    assertClean() {
      const unexplained = new Map(violations);
      const leftBehind = new Map();
      for (const request of unanswered) {
        const url = new URL(request.url());
        if (url.protocol === 'https:' && !violating.has(request) && !servedByFixture.has(request)) tally(leftBehind, url.host);
      }
      for (const [authority, count] of refusedTunnels) {
        const remaining = count - (fixtureTraffic.get(authority) ?? 0) - (leftBehind.get(authority) ?? 0);
        if (remaining <= 0) continue;
        const host = safeHost(new URL('https://' + authority));
        const key = host + ' (TLS tunnel blocked before any path was sent)';
        unexplained.set(key, (unexplained.get(key) ?? 0) + remaining);
      }
      if (unexplained.size) {
        const repr = Array.from(unexplained, ([destination, count]) => `  ${destination} (${count})`).join('\n');
        throw new Error('Unmocked external request blocked; add an explicit fixture:\n' + repr);
      }
    },
    async close() {
      await new Promise((resolve, reject) => {
        server.close((error) => error ? reject(error) : resolve());
        server.closeAllConnections();
      });
    },
  };
}
