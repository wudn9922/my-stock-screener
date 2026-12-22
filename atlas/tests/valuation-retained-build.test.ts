import { execFile } from 'node:child_process';
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';
import { expect, it } from 'vitest';
import type { ValuationDocument, ValuationRecord } from '../scripts/valuation';
import { getPeFigures } from '../src/fundamentals/peFigures';
import { ValuationProvider } from '../src/fundamentals/ValuationProvider';

const run = promisify(execFile), root = fileURLToPath(new URL('../', import.meta.url));

it('rebuilds the published retained TWSE snapshot: verifies a newer year, keeps incomplete EPS and is byte-idempotent', async () => {
  const tmp = await mkdtemp(join(tmpdir(), 'atlas-twse-retained-'));
  try {
    const fixtures = join(tmp, 'fixtures'), out = join(tmp, 'out'), financials = join(fixtures, 'financials');
    await cp(join(root, 'tests/fixtures/valuation'), fixtures, { recursive: true });
    await Promise.all([mkdir(out), mkdir(financials, { recursive: true }), mkdir(join(fixtures, 'fundamentals'), { recursive: true })]);
    const prior: ValuationRecord = { epsTtm: 10.43, exchangePeTtm: 4.07, asOf: '2026-12-22', source: 'TWSE',
      fiscalYear: 2024, epsAnnual: 3.14, annualSource: 'Yahoo Finance' };
    const old = { ...prior, epsAnnualRestated: 3.10, epsTtmCalculated: 10.22, epsTtmCalculation: 'restated' as const,
      epsNote: '本益比以目前股數的還原 EPS 計算：近四季 EPS 公告 10.43 → 還原 10.22；2024 年 EPS 公告 3.14 → 還原 3.10' };
    const records = { '2851.TW': old, '2852.TW': prior, '7874.TW': prior };
    await writeFile(join(out, 'tw.json'), JSON.stringify({ items: records }));
    const fin = (symbol: string, q4: boolean) => ({
      version: 1, symbol, market: 'TW', currency: 'TWD', fyEndMonth: 12,
      annual: { end: ['2025-12-31'], fy: [2025], src: ['finmind'], values: { epsBasic: [3.66] } },
      quarterly: { end: ['2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31'].slice(0, q4 ? 4 : 3),
        values: { epsBasic: [0.78, 0.23, 0.99, 1.66].slice(0, q4 ? 4 : 3) } },
    });
    await writeFile(join(financials, '2851.TW.json'), JSON.stringify(fin('2851.TW', true)));
    await writeFile(join(financials, '2852.TW.json'), JSON.stringify(fin('2852.TW', false)));
    await writeFile(join(fixtures, 'fundamentals', 'tw.json'), JSON.stringify({ version: 1, fields: ['rev', 'eps', 'ni'],
      seasons: ['2025Q3', '2025Q4', '2026Q4'], data: { '2852': [[1, 2, 3], null, null], '7874': [null, [1, 10.62, 2], [1, 100, 2]] } }));
    const execute = () => run(process.execPath, ['scripts/build-valuation.mjs', '--market=tw', '--fixtures=' + fixtures], {
      cwd: root, env: { ...process.env, ATLAS_VALUATION_OUT_DIR: out, ATLAS_TODAY: '2026-12-22',
        ATLAS_FINANCIALS_DIR: financials, ATLAS_TW_FUNDAMENTALS_PATH: join(fixtures, 'fundamentals', 'tw.json'),
        ATLAS_NOW_MS: String(Date.parse('2026-12-22T17:00:19.643Z')) },
    });
    expect((await execute()).stdout).toContain('"peFeed":"retained"');
    const first = await readFile(join(out, 'tw.json'), 'utf8');
    const { items } = JSON.parse(first) as ValuationDocument;
    expect(items['2851.TW']).toEqual({ ...prior, epsAnnual: 3.66, fiscalYear: 2025, annualSource: 'FinMind（財報）',
      epsTtmCalculated: 10.22, epsTtmCalculation: 'restated', epsNote: '本益比以目前股數的還原 EPS 計算：近四季 EPS 公告 10.43 → 還原 10.22' });
    expect(items['2852.TW']).toEqual(prior); // 12/31 label and only three quarters are not an annual statement.
    expect(items['7874.TW']).toEqual({ ...prior, epsAnnual: 10.62, fiscalYear: 2025, annualSource: '公開資訊觀測站（財報）' });
    const provider = new ValuationProvider('/valuation/', { fetcher: async () => new Response(first) });
    expect(await getPeFigures('2851.TW', 42.45, provider.getValuation.bind(provider))).toMatchObject({ pe: 11.60, fiscalYear: 2025 });
    expect((await execute()).stdout).toContain('"peFeed":"retained"');
    expect(await readFile(join(out, 'tw.json'), 'utf8')).toBe(first);
  } finally { await rm(tmp, { recursive: true, force: true }); }
});
