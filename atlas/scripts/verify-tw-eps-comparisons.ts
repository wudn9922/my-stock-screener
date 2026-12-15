/**
 * Compare a financials snapshot with the isolated output of apply_tw_historical_eps.py.
 * From atlas/ with dependencies installed:
 * node_modules/.bin/esbuild scripts/verify-tw-eps-comparisons.ts --bundle --platform=node --format=esm --outfile=node_modules/.cache/check-eps.mjs
 * node node_modules/.cache/check-eps.mjs BEFORE_DIR STAGED_DIR
 */
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { buildEpsPeriods, dateToSec, DAY_SECONDS, epsAt } from '../src/fundamentals/peRiver';

function read(dir: string, file: string) {
  const parsed = parseFinancials(JSON.parse(readFileSync(join(dir, file), 'utf8')), file);
  assert.equal(parsed.status, 'ok', file);
  return parsed.data;
}

const [baseline, staged] = process.argv.slice(2);
assert(baseline && staged, 'Supply original and staged financials directories');
let cells = 0, days = 0;
for (const file of readdirSync(staged).filter(name => /\.TWO?\.json$/.test(name))) {
  const before = read(baseline, file);
  const after = read(staged, file);
  assert.equal(before.symbol, after.symbol);
  const original = buildEpsPeriods(before), revised = buildEpsPeriods(after);
  const dates = new Set<number>();
  let changes = 0;
  for (const kind of ['quarterly', 'annual'] as const) {
    const old = before[kind], next = after[kind];
    assert.deepEqual(next.end, old.end);
    for (const [index, end] of old.end.entries()) {
      for (const field of Object.keys(old.values) as (keyof typeof old.values)[]) {
        const value = next.values[field][index];
        if (value === old.values[field][index]) continue;
        assert(field === 'epsBasic' || field === 'epsDiluted');
        assert.equal(old.values[field][index], null);
        assert.equal(next.fieldSrc?.[index]?.[field], 'issuer');
        const filed = next.epsQuality?.[index]?.[field === 'epsBasic' ? 'epsBasicFiled' : 'epsDilutedFiled'];
        assert(filed);
        const periods = kind === 'quarterly' ? revised.quarters : revised.annuals;
        const row = periods.find(item => item.end === end);
        assert.equal(row?.availSec, dateToSec(filed));
        if (field === 'epsDiluted') assert.equal(row.eps, value);
        dates.add(row.availSec);
        changes++;
      }
    }
  }
  if (!changes) continue;
  assert.equal(dates.size, 1, 'one first-use date per batch');
  const until = Math.min(...dates);
  const start = Math.min(...[...original.quarters, ...original.annuals].map(item => item.endSec));
  assert(start < until);
  for (let day = start; day < until; day += DAY_SECONDS) {
    assert.deepEqual(epsAt(day, revised), epsAt(day, original), file + ' ' + new Date(day * 1000).toISOString());
    days++;
  }
  cells += changes;
  console.log(file, changes, 'null EPS cells,', (until - start) / DAY_SECONDS, 'unchanged observation days');
}
console.log({ cells, days });
