'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {scan, identity} = require('./startup_watchdog.js');

const repo = {id: 12, default_branch: 'main'};
const run = (updates = {}) => ({
  id: 100, workflow_id: 20, status: 'completed', conclusion: 'startup_failure',
  head_sha: 'a'.repeat(40), head_branch: 'main', head_repository: {id: repo.id},
  event: 'schedule', path: '.github/workflows/offline-fixture.yml', ...updates,
});

function fixture(rows, {receipt = null, sender = {}, broken = false} = {}) {
  const outs = {}, warnings = [], listed = [], tables = [];
  const core = {
    setOutput: (k, v) => { outs[k] = v; }, warning: (value) => warnings.push(value), info: () => {},
    summary: {addHeading() { return this; }, addTable(items) { tables.push(items); return this; }, async write() {}},
  };
  const github = {rest: {actions: {
    async listWorkflowRunsForRepo(args) { listed.push(args); return {data: {workflow_runs: rows}}; },
    async listArtifacts(args) {
      if (broken) throw new Error('inert local fixture');
      assert.match(args.name, /^system-startup-notice-\d+-[a-f0-9]{40}$/);
      const artifacts = receipt ? [{
        name: args.name, expired: receipt.expired === true,
        workflow_run: {id: 678, repository_id: repo.id, head_repository_id: repo.id, head_branch: 'main', ...receipt},
      }] : [];
      return {data: {artifacts, total_count: artifacts.length}};
    },
    async getWorkflowRun() {
      return {data: {path: '.github/workflows/startup-failure-watchdog.yml', event: 'schedule',
        head_branch: 'main', head_repository: {id: repo.id}, ...sender}};
    },
  }}};
  const context = {payload: {repository: repo}, repo: {owner: 'fixture', repo: 'repo'}};
  const exec = () => scan({github, context, core, now: new Date('2026-12-17T12:00:00Z')});
  return {exec, outs, warnings, listed, tables};
}

test('no-job startup failures on main are listed, grouped per workflow+head, and capped', async () => {
  const rows = [
    run({id: 102}), run({id: 101}),
    ...Array.from({length: 8}, (_, i) => run({id: i + 300, workflow_id: i + 30})),
    run({id: 1000, head_branch: 'other'}),
    run({id: 1001, event: 'pull_request'}),
    run({id: 1002, head_repository: {id: 88}}),
    run({id: 1003, conclusion: 'failure'}),
    run({id: 1004, path: 'malformed'}),
  ];
  const f = fixture(rows);
  const result = await f.exec();
  assert.deepEqual(result.map(r => r.run_id), [307, 306, 305, 304, 303]);
  assert.equal(f.tables[0].length, 11);  // table header + ten verified main runs
  assert.equal(f.listed[0].status, 'startup_failure');
  assert.equal(f.listed[0].branch, 'main');
  assert.equal(f.listed[0].created, '>=2026-12-16T00:00:00.000Z');
  const onlyDuplicate = fixture([run({id: 101}), run({id: 100})]);
  assert.deepEqual(await onlyDuplicate.exec(), [
    {receipt: identity(run()), name: run().path, run_id: 101},
  ]);
});

test('only receipts from the trusted scheduled sender suppress messages', async () => {
  for (const [receipt, sender, expected] of [
    [{}, {}, 'false'],
    [{head_repository_id: 23}, {}, 'true'],
    [{}, {path: '.github/workflows/unrelated.yml'}, 'true'],
    [{}, {event: 'pull_request'}, 'true'],
    [{expired: true}, {}, 'true'],
  ]) {
    const f = fixture([run()], {receipt, sender});
    await f.exec();
    assert.equal(f.outs.send, expected);
  }
});

test('unknown receipt outcome suppresses send this round and only logs the count', async () => {
  const f = fixture([run()], {broken: true});
  assert.deepEqual(await f.exec(), []);
  assert.equal(f.outs.send, 'false');
  assert.equal(f.warnings.length, 1);
  assert.equal(f.warnings[0].includes('inert local fixture'), false);
});

test('silent Taiwan futures producer is visible in the summary but never sends a startup notice', async () => {
  const silent = run({id: 101, path: '.github/workflows/taifex-retail-positioning.yml'});
  const f = fixture([silent, run()]);
  assert.deepEqual((await f.exec()).map(item => item.run_id), [100]);
  assert.equal(f.tables[0].length, 3);
  const onlySilent = fixture([silent]);
  assert.deepEqual(await onlySilent.exec(), []);
  assert.equal(onlySilent.outs.send, 'false');
});
