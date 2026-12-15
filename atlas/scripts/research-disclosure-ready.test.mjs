import assert from 'node:assert/strict';
import test from 'node:test';
import { openVolumeForResearch } from './research-disclosure-ready.mjs';

const base = 'http://127.0.0.1:4188/project/atlas/';
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

// Model independently settling UI and network events, not timers. The actual
// Pages smoke clicks and asserts the real panel contents in both browsers.
for (const [symbol, monthlyState] of [['6488.TWO', 'present'], ['2330.TW', 'empty'],
  ['6488.TWO', '404'], ['6488.TWO', 'failed'], ['AAPL', 'not-requested']]) {
  test(`${symbol}: disclosure waits for layout; monthly ${monthlyState} is a legal terminal state`, async () => {
    const events = [], body = deferred(), chips = deferred(), request = deferred();
    const taiwan = monthlyState !== 'not-requested';
    const l = selector => ({
      first() { return this; }, filter() { return this; }, locator: l,
      async count() { assert.match(selector, /details[.]data-research/); events.push('no-duplicate'); return 0; },
      async waitFor() {
        if (selector.includes('fin-folds')) { assert.match(selector, /page-state/); events.push('statement'); await body.promise; }
        else if (selector.startsWith('.fin-chips-section')) { assert.match(selector, /aria-busy="false"/); events.push('chips'); await chips.promise; }
        else if (selector === 'volume-region') events.push('open');
        else throw Error('Unexpected readiness wait: ' + selector);
      },
      async click() { assert.equal(selector, 'stock-tab-volume'); events.push('click'); },
    });
    const page = {
      locator: l,
      getByTestId: l,
      getByRole(role, options) { assert.equal(role, 'region'); assert.deepEqual(options, { name: '價量', exact: true }); return l('volume-region'); },
      async goto(url) { assert.equal(new URL(url).searchParams.get('symbol'), symbol); events.push('navigate'); },
      async evaluate() { events.push('paint'); },
      async waitForRequest(matches) {
        assert(taiwan);
        assert(matches({ url: () => 'http://127.0.0.1:4188/project/report/tw-monthly-revenue.json' }));
        events.push('listen');
        return { response: async () => {
          await request.promise;
          return monthlyState === 'failed' ? null : { finished: async () => { events.push('transport-done'); } };
        } };
      },
    };
    const opened = openVolumeForResearch(page, base, symbol);
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(events, [...(taiwan ? ['listen'] : []), 'navigate', 'statement']);
    body.resolve(); request.resolve();
    await new Promise(resolve => setImmediate(resolve));
    if (taiwan) { assert.equal(events.at(-1), 'chips'); assert(!events.includes('click')); }
    chips.resolve();
    await opened;
    assert.deepEqual(events.slice(-4), ['paint', 'no-duplicate', 'click', 'open']);
    assert.equal(events.includes('transport-done'), taiwan && monthlyState !== 'failed');
  });
}
