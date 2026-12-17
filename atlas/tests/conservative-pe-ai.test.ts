import { describe, expect, it } from 'vitest';
import { conservativePeScenarioBaseline, scenarioIsCurrent, scenarioPe, scenarioSchema } from '../src/fundamentals/conservativePeAi';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import financials from './fixtures/financials/us-full.json';

const current = Date.parse('2026-11-27T12:00:00Z');
const sample = {
  version: 1, symbol: 'TEST', generatedAt: '2026-11-27T00:00:00Z',
  baseline: { eps: 10, basis: 'annual', end: '2025-12-31', annualEnd: '2025-12-31', currency: 'USD', shareBasis: 'us-reported', adrRatio: null },
  scenarioEps: 7, affectedEarningsRatio: 0.3, concern: '風險', evidence: '假設',
  confidence: 'medium', provider: 'gemini', model: 'gemini-3.8-flash',
  news: [{ url: 'https://news.google.com/rss/articles/example', date: '2026-11-25', title: 'News' }],
  segment: { url: 'https://www.sec.gov/Archives/edgar/test.htm', date: '2026-02-05', periodEnd: '2025-12-31',
    metric: 'operating-income', excerpt: 'Operating income in USD', maxRatio: 0.4 },
};
const price = { value: 70, currency: 'USD' };

describe('scenario PE', () => {
  it('reads provenance only from each report, including older reports with no model record', () => {
    expect(scenarioSchema.parse({ ...sample, model: 'vendor/sample:free', provider: 'openrouter-free', modelRevision: 'revision-1', modelEffort: 'high' }))
      .toMatchObject({ model: 'vendor/sample:free', provider: 'openrouter-free', modelRevision: 'revision-1', modelEffort: 'high' });
    expect(scenarioSchema.parse({ ...sample, model: undefined, provider: undefined }).model).toBeUndefined();
    expect(scenarioSchema.safeParse({ ...sample, model: ' ' }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...sample, provider: 'untrusted url' }).success).toBe(false);
  });

  it('divides a comparable close by the validated scenario EPS', () => {
    const data = scenarioSchema.parse(sample);
    expect(scenarioPe(price, data, data.baseline, current)).toBe(10);
    expect(scenarioPe(null, data, data.baseline, current)).toBeNull();
    expect(scenarioPe({ value: 0, currency: 'USD' }, data, data.baseline, current)).toBeNull();
    expect(scenarioPe({ value: 70, currency: 'TWD' }, data, data.baseline, current)).toBeNull();
    const zero = scenarioSchema.parse({ ...sample, scenarioEps: 0, affectedEarningsRatio: 1, segment: { ...sample.segment, maxRatio: 1 } });
    expect(scenarioPe(price, zero, zero.baseline, current)).toBeNull();
  });

  it('requires a supported earnings measure and rejects unsupported estimates or unsafe links', () => {
    const invalid = [
      { scenarioEps: 8 }, { confidence: 'high' }, { segment: null },
      { scenarioEps: 5, affectedEarningsRatio: 0.5 },
      { segment: { ...sample.segment, periodEnd: '2024-12-31' } },
      { segment: { ...sample.segment, metric: 'gross-profit' } },
      { segment: { ...sample.segment, metric: 'revenue' } },
      { news: [{ ...sample.news[0], date: '2026-10-01' }] },
      { news: [{ ...sample.news[0], url: 'javascript:alert(1)' }] },
    ];
    for (const patch of invalid) expect(scenarioSchema.safeParse({ ...sample, ...patch }).success).toBe(false);
    for (const metric of ['pre-tax-income', 'net-income', 'issuer-reported-profit']) {
      expect(scenarioSchema.parse({ ...sample, segment: { ...sample.segment, metric } }).segment?.metric).toBe(metric);
    }
    const normalized = { ...sample, segment: { ...sample.segment, periodEnd: '2025-12-27' } };
    expect(scenarioSchema.safeParse(normalized).success).toBe(true);
    const narrative = scenarioSchema.parse({ ...sample, segment: null, scenarioEps: null, affectedEarningsRatio: null, confidence: 'low' });
    expect(scenarioPe(price, narrative, narrative.baseline, current)).toBeNull();
  });

  it('retains the new low-confidence narrative and verifiable source when a cap fails', () => {
    const source = { id: 'Q1', kind: 'customer', source: 'official-filing', url: 'https://www.sec.gov/Archives/exhibit.htm',
      date: '2026-04-16', period: '2025-12-31', excerpt: 'Customer A made up 19% of consolidated revenue.', number: '19%',
      cap: 0.15, corroborates: false };
    const base = { ...sample, segment: null, news: [], evidence: '依 [Q1] 19% 營收占比，假設合併盈餘受影響。',
      confidence: 'high', quantitativeCitations: [source] };
    const admitted = scenarioSchema.parse({ ...base, scenarioEps: 8.5, affectedEarningsRatio: 0.15 });
    expect(admitted).toMatchObject({ scenarioEps: 8.5, confidence: 'low', quantitativeCitations: [source] });
    const withheld = scenarioSchema.parse(base);
    expect(withheld).toMatchObject({ scenarioEps: null, affectedEarningsRatio: null, concern: sample.concern,
      evidence: base.evidence, confidence: 'low', quantitativeCitations: [source] });
    expect(scenarioSchema.parse({ ...base, scenarioEps: 9.99, affectedEarningsRatio: 0.001,
      quantitativeCitations: [{ ...source, number: '9%' }] })).toMatchObject({ scenarioEps: null, quantitativeCitations: [] });
    expect(scenarioSchema.parse({ ...base, scenarioEps: 9.99, affectedEarningsRatio: 0.001,
      evidence: '引用 [Q1] 119%，然後做假設。' })).toMatchObject({ scenarioEps: null });
  });

  it('hides legacy filing-only estimates above half the cited segment ceiling', () => {
    const filing = { ...sample, promptVersion: 2, news: [], confidence: 'low', riskEvidence: 'The issuer identified a downside risk.' };
    expect(scenarioSchema.safeParse(filing).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...filing, scenarioEps: 8, affectedEarningsRatio: 0.2 }).success).toBe(true);
    // CCS had no cited news and its 43.45% estimate nearly equaled the entire segment ceiling.
    expect(scenarioSchema.safeParse({
      ...filing, symbol: 'CCS', scenarioEps: 10 * (1 - 0.4345), affectedEarningsRatio: 0.4345,
      segment: { ...sample.segment, metric: 'pre-tax-income', maxRatio: 0.43452564656502685 },
    }).success).toBe(false);
    const sole = { ...filing, segment: { ...sample.segment, maxRatio: 1 } };
    expect(scenarioSchema.safeParse({ ...sole, scenarioEps: 5, affectedEarningsRatio: 0.5 }).success).toBe(true);
    expect(scenarioSchema.safeParse({ ...sole, scenarioEps: 4.99, affectedEarningsRatio: 0.501 }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...sample, scenarioEps: 6, affectedEarningsRatio: 0.4 }).success).toBe(true);
  });

  it('withholds valuation for stale reports and changed periods, EPS or shares', () => {
    const data = scenarioSchema.parse(sample);
    expect(scenarioSchema.safeParse({ ...sample, provider: 'cloudflare-qwen', model: '@cf/qwen/qwen3.8-27b' }).success).toBe(true);
    expect(scenarioSchema.safeParse({ ...sample, provider: 'gemini-hydrogen', model: 'gemini-4-hydrogen' }).success).toBe(true);
    const generated = Date.parse(sample.generatedAt);
    expect(scenarioIsCurrent(data, generated - 1)).toBe(false);
    expect(scenarioIsCurrent(data, generated + 37 * 86400000)).toBe(false);
    expect(scenarioIsCurrent(data, generated + 37 * 86400000 - 1)).toBe(true);
    expect(scenarioPe(price, data, data.baseline, generated + 37 * 86400000)).toBeNull();
    for (const patch of [{ eps: 11 }, { end: '2026-01-01' }, { shareBasis: 'adr' as const, adrRatio: 3 }]) {
      expect(scenarioPe(price, data, { ...data.baseline, ...patch }, current)).toBeNull();
    }
  });

  it('shares W6 EPS eligibility and compares genuine trailing quarters with the annual period', () => {
    const parsed = parseFinancials({ ...financials,
      annual: { end: Array.from({ length: 10 }, (_, i) => String(2016 + i) + '-12-31'),
        fy: Array.from({ length: 10 }, (_, i) => 2016 + i), values: { epsDiluted: Array(10).fill(10) } },
      quarterly: { end: ['2025-09-30', '2025-12-31', '2026-03-31', '2026-06-30'], fy: [2025, 2025, 2026, 2026],
        fq: [3, 4, 1, 2], values: { epsDiluted: [2, 3, 4, 5] } },
      quality: { ...financials.quality, issues: [] },
    });
    if (parsed.status !== 'ok') throw new Error(parsed.message);
    const data = parsed.data;
    expect(conservativePeScenarioBaseline(data)).toMatchObject({ basis: 'ttm', eps: 14, end: '2026-06-30', annualEnd: '2025-12-31' });
    expect(conservativePeScenarioBaseline({ ...data, currency: 'TWD' })).toBeNull();
    expect(conservativePeScenarioBaseline({ ...data, quality: { ...data.quality, issues: ['quarterly-ytd-suspected'] } }))
      .toMatchObject({ basis: 'annual', eps: 10 });
    data.quarterly.end[1] = '2025-10-01';
    expect(conservativePeScenarioBaseline(data)).toMatchObject({ basis: 'annual', eps: 10 });
    data.annual.values.epsDiluted[9] = -1;
    expect(conservativePeScenarioBaseline(data)).toBeNull();
  });
  it('selects a company with only five years of rising annual EPS', () => {
    const annual = (eps: number[]) => parseFinancials({ ...financials,
      annual: { end: eps.map((_, i) => String(2021 + i) + '-12-31'), fy: eps.map((_, i) => 2021 + i), values: { epsDiluted: eps } },
      quarterly: { end: [], fy: [], fq: [], values: { epsDiluted: [] } },
      quality: { ...financials.quality, issues: [] },
    });
    const rising = annual([1, 2, 3, 4, 5]);
    if (rising.status !== 'ok') throw new Error(rising.message);
    expect(conservativePeScenarioBaseline(rising.data)).toMatchObject({ basis: 'annual', eps: 5, end: '2025-12-31' });
    const flat = annual([1, 2, 3, 3, 5]);
    if (flat.status !== 'ok') throw new Error(flat.message);
    expect(conservativePeScenarioBaseline(flat.data)).toBeNull();
  });
});
