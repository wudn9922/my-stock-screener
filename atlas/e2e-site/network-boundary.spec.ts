import { test, expect } from '../e2e-support/test';
import { createServer, get, request } from 'node:http';
import { connect as tcpConnect } from 'node:net';
import { networkBoundary } from '../e2e-support/network-boundary.mjs';
import { mockMissingTaiwanArchiveIndex, optionalTaiwanArchiveIndex } from './financials-fixture';
import { loopbackMarketChartPath, mockMarketChartEndpoint, useLoopbackMarketChart } from './market-chart-fixture';

// .invalid is reserved and cannot resolve. The proxy also never resolves it.
const host = 'atlas-unmocked.invalid';
const sensitive = 'private_query_not_for_logs';
const url = `https://${host}/functions/v1/chart-drawings?apikey=${sensitive}#not_for_logs`;

test('external requests must be mocked; denied URLs only report host and path', async ({ browser }) => {
  const server = createServer((_request, response) => {
    response.writeHead(200, { 'content-type': 'text/html' }).end('<!doctype html>');
  });
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('Loopback fixture has no port');
  const boundary = await networkBoundary();
  const context = await browser.newContext({ serviceWorkers: 'block', proxy: boundary.proxy });
  try {
    await boundary.register(context);
    const page = await context.newPage();
    await page.route(`https://${host}/mocked`, route => route.fulfill({
      body: 'mocked', headers: { 'access-control-allow-origin': '*' },
    }));
    await page.goto(`http://127.0.0.1:${address.port}/probe`);
    const response = await page.evaluate((endpoint) => fetch(endpoint).then(response => response.text()), `https://${host}/mocked`);
    expect(response).toBe('mocked');
    expect(() => boundary.assertClean()).not.toThrow();
    await expect(page.evaluate((endpoint) => fetch(endpoint).then(() => undefined), url)).rejects.toThrow();
    expect(() => boundary.assertClean()).toThrow(`${host}/functions/v1/chart-drawings (1)`);
    const opaque = 'O9paQuECapabilityA17withSubstantialLength';
    const pushPath = `https://web.push.apple.com/Q1shortSecret7?token=${sensitive}`;
    await expect(page.evaluate((endpoint) => fetch(endpoint).then(() => undefined), pushPath)).rejects.toThrow();
    await expect(page.evaluate((endpoint) => fetch(endpoint).then(() => undefined), `https://${host}/files/${opaque}`)).rejects.toThrow();
    // Direct HTTP proxy fallback must sanitize the path too (not only page routing).
    await new Promise<void>((resolve, reject) => {
      get(`${boundary.proxy.server}/`, { path: `http://${host}/subscription/${opaque}?trailing=${sensitive}` },
        response => {
          expect(response.statusCode).toBe(403);
          response.resume();
          response.once('end', resolve);
        }).once('error', reject);
    });
    expect(() => boundary.assertClean()).toThrow('push.apple.com/[push-path-redacted] (1)');
    expect(() => boundary.assertClean()).toThrow(`${host}/subscription/[redacted] (1)`);
    expect(() => boundary.assertClean()).toThrow(`${host}/files/[redacted] (1)`);
    expect(() => boundary.assertClean()).not.toThrow(/apikey|private_query_not_for_logs|not_for_logs|Q1shortSecret7|O9paQuECapability/);
  } finally {
    await context.close();
    await boundary.close();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});

test('a browser request bypassing route interception still cannot open a TLS tunnel', async ({ browser }) => {
  const boundary = await networkBoundary();
  const context = await browser.newContext({ proxy: boundary.proxy });
  try {
    const page = await context.newPage();
    // Deliberately do not register the route; this exercises the same lower
    // boundary needed for redirects and service-worker traffic on WebKit.
    await expect(page.goto(url)).rejects.toThrow();
    expect(() => boundary.assertClean()).toThrow(`${host} (TLS tunnel blocked before any path was sent)`);
    expect(() => boundary.assertClean()).not.toThrow(/apikey|private_query_not_for_logs|not_for_logs/);
  } finally {
    await context.close();
    await boundary.close();
  }
});

test('refused TLS speculation is attributed only to fulfilled, exact HTTPS fixtures', async ({ browser }) => {
  const fixtureHost = 'atlas-scoped-fixture.invalid';
  const origin = `https://${fixtureHost}`;
  const boundary = await networkBoundary();
  const context = await browser.newContext({ proxy: boundary.proxy, serviceWorkers: 'block' });
  function connectThroughProxy(port: number) {
    return new Promise<void>((resolve, reject) => {
      request(boundary.proxy.server, { method: 'CONNECT', path: `${fixtureHost}:${port}` })
        .once('error', reject)
        .once('connect', (response, socket) => {
          socket.destroy();
          if (response.statusCode !== 403) reject(new Error('TLS proxy must refuse fixture authorities as well'));
          else resolve();
        }).end();
    });
  }
  try {
    await boundary.register(context);
    await boundary.registerHttpsFixture(context, origin, url => url.pathname === '/fixture',
      () => ({ body: 'fixture', headers: { 'access-control-allow-origin': '*' } }),
    );
    await connectThroughProxy(443);
    expect(() => boundary.assertClean()).toThrow(/TLS tunnel blocked/);
    const page = await context.newPage();
    await page.goto('data:text/html,<title>Offline fixture test</title>');
    expect(await page.evaluate(url => fetch(url).then(r => r.text()), origin + '/fixture')).toBe('fixture');
    expect(() => boundary.assertClean()).not.toThrow();
    // One served fixture accounts for at most one refusal. It does not spill
    // to other ports or permit even one unmatched path.
    await connectThroughProxy(443);
    await connectThroughProxy(9443);
    await expect(page.evaluate(url => fetch(url).then(() => undefined), origin + '/unmatched')).rejects.toThrow();
    expect(() => boundary.assertClean()).toThrow(`${fixtureHost}/unmatched (1)`);
    expect(() => boundary.assertClean()).toThrow(/\(TLS tunnel blocked before any path was sent\) \(2\)/);
  } finally {
    await context.close();
    await boundary.close();
  }
});


test('a plain page.route mock that served a request explains one refused TLS speculation', async ({ browser }) => {
  const mockHost = 'atlas-plain-route.invalid';
  const origin = `https://${mockHost}`;
  const boundary = await networkBoundary();
  const context = await browser.newContext({ proxy: boundary.proxy, serviceWorkers: 'block' });
  const connect = () => new Promise<void>((resolve, reject) => {
    request(boundary.proxy.server, { method: 'CONNECT', path: `${mockHost}:443` })
      .once('error', reject)
      .once('connect', (response, socket) => {
        socket.destroy();
        if (response.statusCode !== 403) reject(new Error('TLS proxy must refuse mocked authorities as well'));
        else resolve();
      }).end();
  });
  try {
    await boundary.register(context);
    const page = await context.newPage();
    await page.route(`${origin}/served`, route => route.fulfill({ body: 'ok', headers: { 'access-control-allow-origin': '*' } }));
    await page.route(`${origin}/aborted`, route => route.abort());
    await page.goto('data:text/html,<title>Plain route test</title>');
    await connect();
    expect(() => boundary.assertClean()).toThrow(/TLS tunnel blocked/);
    expect(await page.evaluate(url => fetch(url).then(r => r.text()), origin + '/served')).toBe('ok');
    expect(() => boundary.assertClean()).not.toThrow();
    // An aborted mock serves nothing, so it explains nothing.
    await expect(page.evaluate(url => fetch(url).then(() => undefined), origin + '/aborted')).rejects.toThrow();
    await connect();
    expect(() => boundary.assertClean()).toThrow(`${mockHost} (TLS tunnel blocked before any path was sent) (1)`);
  } finally {
    await context.close();
    await boundary.close();
  }
});


test('a browser resetting its refused TLS tunnel neither crashes the run nor goes unreported', async () => {
  const boundary = await networkBoundary();
  const port = Number(new URL(boundary.proxy.server).port);
  try {
    for (let attempt = 0; attempt < 20; attempt++) {
      await new Promise<void>((resolve) => {
        const socket = tcpConnect(port, '127.0.0.1', () => {
          socket.write('CONNECT atlas-reset.invalid:443 HTTP/1.1\r\nHost: atlas-reset.invalid:443\r\n\r\n');
          socket.resetAndDestroy();
          setTimeout(resolve, 20);
        });
        socket.on('error', () => {});
      });
    }
    await new Promise(resolve => setTimeout(resolve, 100));
    expect(() => boundary.assertClean()).toThrow(/atlas-reset\.invalid \(TLS tunnel blocked before any path was sent\)/);
  } finally {
    await boundary.close();
  }
});


test('financials archive fixture stays on loopback without masking any other external request', async ({ browser }) => {
  const server = createServer((_request, response) => {
    response.writeHead(200, { 'content-type': 'text/html' }).end('<!doctype html>');
  });
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('Loopback fixture has no port');
  const origin = `http://127.0.0.1:${address.port}`;
  const boundary = await networkBoundary();
  const context = await browser.newContext({ proxy: boundary.proxy, serviceWorkers: 'block' });
  try {
    await boundary.register(context);
    const page = await context.newPage();
    await mockMissingTaiwanArchiveIndex(page);
    await page.goto(origin);
    const result = await page.evaluate(async (endpoint) => {
      const response = await fetch(new Request(endpoint));
      return { status: response.status, origin: new URL(response.url).origin, fixture: response.headers.get('x-atlas-test-fixture') };
    }, optionalTaiwanArchiveIndex);
    expect(result).toEqual({ status: 404, origin, fixture: 'archive-unavailable' });
    const aborted = await page.evaluate(async (endpoint) => {
      try { await fetch(endpoint, { signal: AbortSignal.abort() }); }
      catch (error) { return (error as Error).name; }
      return null;
    }, optionalTaiwanArchiveIndex);
    expect(aborted).toBe('AbortError');
    expect(() => boundary.assertClean()).not.toThrow();

    const otherIndex = optionalTaiwanArchiveIndex.replace('2330.TW', '6488.TWO');
    await expect(page.evaluate(endpoint => fetch(endpoint).then(() => undefined), otherIndex)).rejects.toThrow();
    await expect(page.evaluate(endpoint => fetch(endpoint, { method: 'POST' }).then(() => undefined), optionalTaiwanArchiveIndex)).rejects.toThrow();
    expect(() => boundary.assertClean()).toThrow('raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/index/tw/6488.TWO.json (1)');
    expect(() => boundary.assertClean()).toThrow('raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/index/tw/2330.TW.json (1)');
  } finally {
    await context.close();
    await boundary.close();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});

test('Yahoo chart fixtures preserve GETs on loopback and leave other edge requests blocked', async ({ browser }) => {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1');
    if (url.pathname === '/') return response.writeHead(200, { 'content-type': 'text/html' }).end('<!doctype html>');
    if (url.pathname === loopbackMarketChartPath && request.method === 'GET') {
      return response.writeHead(200, { 'content-type': 'application/json' })
        .end(JSON.stringify({ query: url.search, fixtureHeader: request.headers['x-atlas-fixture'] }));
    }
    response.writeHead(404).end();
  });
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('Loopback fixture has no port');
  const origin = `http://127.0.0.1:${address.port}`;
  const boundary = await networkBoundary();
  const context = await browser.newContext({ proxy: boundary.proxy, serviceWorkers: 'block' });
  try {
    await boundary.register(context);
    const page = await context.newPage();
    await useLoopbackMarketChart(page);
    await page.goto(origin);
    const results = await page.evaluate(async (endpoint) => {
      const chart = await fetch(new Request(endpoint + '?symbol=%5ERUT&interval=1d', {
        headers: { 'x-atlas-fixture': 'kept' },
      }));
      const quotes = await fetch(new URL(endpoint + '?quotes=PYPL%2C%5ERUT'));
      const aborted = await fetch(endpoint + '?symbol=PYPL', { signal: AbortSignal.abort() })
        .then(() => null, (error: Error) => error.name);
      return { chart: await chart.json(), quotes: await quotes.json(), origin: new URL(chart.url).origin, aborted };
    }, mockMarketChartEndpoint);
    expect(results).toEqual({
      chart: { query: '?symbol=%5ERUT&interval=1d', fixtureHeader: 'kept' },
      quotes: { query: '?quotes=PYPL%2C%5ERUT' },
      origin,
      aborted: 'AbortError',
    });
    expect(() => boundary.assertClean()).not.toThrow();

    const other = new URL('/functions/v1/another-edge-function?symbol=PYPL', mockMarketChartEndpoint).href;
    await expect(page.evaluate(endpoint => fetch(endpoint), other)).rejects.toThrow();
    await expect(page.evaluate(endpoint => fetch(endpoint, { method: 'POST' }), mockMarketChartEndpoint + '?symbol=PYPL')).rejects.toThrow();
    await expect(page.evaluate(endpoint => fetch(endpoint), mockMarketChartEndpoint + '?mexcMarket=spot&mexcPair=BTC%2FUSDT')).rejects.toThrow();
    expect(() => boundary.assertClean()).toThrow('edge.test/functions/v1/another-edge-function (1)');
    expect(() => boundary.assertClean()).toThrow('edge.test/functions/v1/market-chart (2)');
  } finally {
    await context.close();
    await boundary.close();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});
