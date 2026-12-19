// Browser integration tests have route fixtures. Unit tests also must not call
// deployed services if a fixture forgets to mock fetch. Mocked transports still work.
export function isProductionFetch(input: RequestInfo | URL): boolean {
  try {
    const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url);
    return [ 'supabase.co', 'github.io' ].some(host => url.hostname === host || url.hostname.endsWith('.' + host));
  } catch { return false; }
}

const transport = globalThis.fetch;
globalThis.fetch = function fetch(input, init) {
  if (isProductionFetch(input)) return Promise.reject(new Error('Unit test attempted a live Atlas service fetch; provide a fixture.'));
  return transport.call(globalThis, input, init);
};
