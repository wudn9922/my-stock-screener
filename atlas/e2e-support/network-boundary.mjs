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
  function record(label) {
    violations.set(label, (violations.get(label) ?? 0) + 1);
  }
  const rejectProxyRequest = (request, response) => {
    try { record(label(new URL(request.url))); }
    catch { record('<unidentified external host>'); }
    response.writeHead(403).end();
  };
  const server = createServer(rejectProxyRequest);
  server.on('connect', (request, socket) => {
    try {
      // CONNECT provides only the authority; never open a tunnel to inspect it.
      const host = safeHost(new URL('https://' + request.url));
      record(host + ' (TLS tunnel blocked before any path was sent)');
    } catch { record('<unidentified external host>'); }
    socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
  });
  server.on('upgrade', (request, socket) => {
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
        record(label(new URL(route.request().url())));
        await route.abort('blockedbyclient');
      });
    },
    assertClean() {
      if (violations.size) {
        const repr = Array.from(violations, ([destination, count]) => `  ${destination} (${count})`).join('\n');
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
