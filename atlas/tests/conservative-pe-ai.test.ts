import { describe, expect, it, vi } from 'vitest';
import { conservativePeScenarioBaseline, fetchScenario, naturalizeScenarioNarrative, ScenarioCitationUnavailable, scenarioIsCurrent, scenarioPe, scenarioSchema } from '../src/fundamentals/conservativePeAi';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import financials from './fixtures/financials/us-full.json';
import citationCases from './fixtures/quant-citation-cases.json';
import { trustedCitationNumber } from '../src/fundamentals/quantCitationNumber';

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
  it('explains internal scenario fields without changing the source or estimate', () => {
    const data = scenarioSchema.parse({ ...sample, evidence: '（segments 為 null）參考 riskFactors，故將 affectedEarningsRatio 設為 null。' });
    expect(naturalizeScenarioNarrative(data.evidence))
      .toBe('（沒有可核對的分部資料）參考 財報揭露的風險因素，故無法估計盈餘減損比例。');
    expect(data.segment).toEqual(sample.segment);
    expect(data.news).toEqual(sample.news);
    expect(data.scenarioEps).toBe(7);
  });

  it('reads provenance only from each report, including older reports with no model record', () => {
    expect(scenarioSchema.parse({ ...sample, model: 'vendor/sample:free', provider: 'openrouter-free', modelRevision: 'revision-1', modelEffort: 'high' }))
      .toMatchObject({ model: 'vendor/sample:free', provider: 'openrouter-free', modelRevision: 'revision-1', modelEffort: 'high' });
    expect(scenarioSchema.parse({ ...sample, model: undefined, provider: undefined }).model).toBeUndefined();
    expect(scenarioSchema.safeParse({ ...sample, model: ' ' }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...sample, provider: 'untrusted url' }).success).toBe(false);
  });

  it('accepts half a year of news only on a first analysis that says it read that window', () => {
    const older = { news: [{ ...sample.news[0], date: '2026-07-01' }] };
    expect(scenarioSchema.safeParse({ ...sample, ...older }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...sample, ...older, evidenceWindowDays: 30 }).success).toBe(false);
    expect(scenarioSchema.parse({ ...sample, ...older, evidenceWindowDays: 183, halfYearReviewedOn: '2026-11-27' }))
      .toMatchObject({ evidenceWindowDays: 183, halfYearReviewedOn: '2026-11-27' });
    expect(scenarioSchema.safeParse({ ...sample, news: [{ ...sample.news[0], date: '2026-05-01' }], evidenceWindowDays: 183 }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...sample, evidenceWindowDays: 90 }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...sample, evidenceWindowDays: 30, halfYearReviewedOn: '2026-12-01' }).success).toBe(false);
    expect(scenarioSchema.parse({ ...sample, evidenceWindowDays: 30, halfYearReviewedOn: '2026-10-01' }).evidenceWindowDays).toBe(30);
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
    // Filing-only: half the disclosed 19% customer share (9.5%), within the 15% customer cap.
    const admitted = scenarioSchema.parse({ ...base, scenarioEps: 9.05, affectedEarningsRatio: 0.095 });
    expect(admitted).toMatchObject({ scenarioEps: 9.05, affectedEarningsRatio: 0.095, confidence: 'low', quantitativeCitations: [source] });
    expect(scenarioSchema.parse({ ...base, scenarioEps: 8.5, affectedEarningsRatio: 0.15 }))
      .toMatchObject({ scenarioEps: null, affectedEarningsRatio: null, quantitativeCitations: [source] });
    const withheld = scenarioSchema.parse(base);
    expect(withheld).toMatchObject({ scenarioEps: null, affectedEarningsRatio: null, concern: sample.concern,
      evidence: base.evidence, confidence: 'low', quantitativeCitations: [source] });
    expect(scenarioSchema.safeParse({ ...base, scenarioEps: 9.99, affectedEarningsRatio: 0.001,
      quantitativeCitations: [{ ...source, number: '9%' }] }).success).toBe(false);
    expect(scenarioSchema.parse({ ...base, scenarioEps: 9.99, affectedEarningsRatio: 0.001, news: sample.news,
      evidence: '引用 [Q1] 119%，然後做假設。' })).toMatchObject({ scenarioEps: null, quantitativeCitations: [] });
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

  it('preserves dated Taiwan official sources without granting headline-only confidence or foreign provenance', () => {
    const generatedAt = '2026-12-17T16:20:01Z'; // 12/18 in Taiwan
    const url = 'https://doc.twse.com.tw/server-java/t57sb01?step=1&co_id=2308&year=115&mtype=F';
    const riskSource = { url, date: '2026-05-10', periodEnd: '2025-12-31', source: 'official-mops-annual', page: 19 };
    const announcement = { id: 'A1', date: '2026-12-18', publishedAt: '2026-12-18T00:20:00+08:00',
      title: '公司營運重大揭露', summary: '市場訂單減少，公司已調整營運配置。',
      url: 'https://data.gov.tw/dataset/18415', attribution: '上市公司每日重大訊息', license: 'https://data.gov.tw/license' };
    const taiwan = { ...sample, symbol: '2308.TW', generatedAt, baseline: { ...sample.baseline, currency: 'TWD',
      shareBasis: 'tw-restated' }, segment: null, news: [], riskEvidence: '重大客戶集中可能增加波動。',
      riskSource, officialAnnouncements: [announcement], officialAnnouncementCoverage: 1 };
    const cited = { id: 'Q1', kind: 'geography', source: 'official-mops-annual', url,
      date: '2026-05-10', period: '2025-12-31', excerpt: '台灣合併營收占比 35%', number: '35%', cap: .35, corroborates: false };
    const accepted = { ...taiwan, evidence: '依 [Q1] 35% 假設需求轉弱。', quantitativeCitations: [cited],
      scenarioEps: 8.5, affectedEarningsRatio: .15 };
    expect(scenarioSchema.parse(accepted)).toMatchObject({ scenarioEps: 8.5, affectedEarningsRatio: .15,
      riskSource, officialAnnouncements: [announcement], officialAnnouncementCoverage: 1, confidence: 'low' });
    // An annual 35% region share alone allows at most half of it (17.5%).
    expect(scenarioSchema.parse({ ...accepted, scenarioEps: 7, affectedEarningsRatio: .3 }))
      .toMatchObject({ scenarioEps: null, affectedEarningsRatio: null, confidence: 'low', riskSource });
    expect(scenarioSchema.parse({ ...accepted, quantitativeCitations: [{ ...cited, period: '2024-12-31' }] }).scenarioEps).toBeNull();
    expect(scenarioSchema.parse({ ...accepted, quantitativeCitations: [{ ...cited, cap: .6 }] }).scenarioEps).toBeNull();
    expect(scenarioSchema.parse({ ...accepted, quantitativeCitations: [{ ...cited, url: url.replace('2308', '2330') }] }).scenarioEps).toBeNull();
    expect(scenarioSchema.safeParse({ ...accepted, riskSource: { ...riskSource, url: 'https://example.com/valid.pdf' } }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...accepted, officialAnnouncements: [{ ...announcement, publishedAt: '2026-12-18T00:21:00+08:00' }] }).success).toBe(false);
  });

  it('uses the Taipei observation day for Taiwan monthly snapshots, not the UTC report filename day', () => {
    const citation = { id: 'Q1', kind: 'revenue-proxy', source: 'official-monthly',
      url: 'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O', date: '2026-12-18',
      excerpt: '當月營收 100 TWD；去年同月 110 TWD', number: '100', cap: .09, period: '2026-11', corroborates: false };
    const input = { ...sample, symbol: '4966.TWO', generatedAt: '2026-12-17T20:30:00Z', news: [], segment: null,
      baseline: { ...sample.baseline, currency: 'TWD', shareBasis: 'tw-restated' }, scenarioEps: 9.2,
      affectedEarningsRatio: .08, evidence: '[Q1] 假設 100 TWD 支持討論。', quantitativeCitations: [citation] };
    expect(scenarioSchema.parse(input).affectedEarningsRatio).toBe(.08);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, date: '2026-12-19' }] }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, source: 'official-quarterly' }] }).success).toBe(false);
  });

  it('caps a cited SEC earnings charge share at its own cap and at most 10%', () => {
    const citation = { id: 'Q1', kind: 'earnings-charge', source: 'official-filing',
      url: 'https://www.sec.gov/Archives/edgar/data/1/000000000126000001/ex991.htm', date: '2026-10-27',
      excerpt: 'TEST 2026Q3 charge 26 million USD; the charge equals 8.4% of that quarter\'s net income.',
      number: '8.4%', cap: .084, period: '2026Q3', corroborates: false };
    const input = { ...sample, generatedAt: '2026-12-17T20:30:00Z', news: [], segment: null, scenarioEps: 9.2,
      affectedEarningsRatio: .08, evidence: '假設準備金再增加，相當於該季淨利 8.4% [Q1]。', quantitativeCitations: [citation] };
    expect(scenarioSchema.parse(input).affectedEarningsRatio).toBe(.08);
    expect(scenarioSchema.parse({ ...input, affectedEarningsRatio: .09, scenarioEps: 9.1 }).affectedEarningsRatio).toBeNull();
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, cap: .2 }] }).success).toBe(false);
  });

  it('accepts a computed earnings-trend share up to its cap while the next report is not yet due', () => {
    const citation = { id: 'Q1', kind: 'earnings-trend', source: 'official-quarterly-trend',
      url: 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=TEST&type=10-Q', date: '2026-09-30',
      excerpt: '截至 2026-09-30 的最近兩季，營業利益分別年減 45.2%、年減 30.1%（程式依公司季報計算）。假設下一季延續最近一季年減幅度的 75%，近四季淨利約少 12.3%；下一次財報公布後重算。',
      number: '12.3%', cap: .123, period: '2026Q3', corroborates: false };
    const input = { ...sample, generatedAt: '2026-12-17T20:30:00Z', news: [], segment: null, scenarioEps: 8.77,
      affectedEarningsRatio: .123, evidence: '假設獲利延續衰退，近四季淨利約少 12.3% [Q1]。', quantitativeCitations: [citation] };
    expect(scenarioSchema.parse(input).affectedEarningsRatio).toBe(.123);
    // Past 135 days the next report is due, so the carry no longer holds.
    expect(scenarioSchema.safeParse({ ...input, generatedAt: '2027-02-20T00:00:00Z' }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, cap: .6 }] }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, source: 'official-quarterly' }] }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, kind: 'revenue-proxy' }] }).success).toBe(false);
  });

  it('accepts the size of the company\'s own bad years, capped at half, until a later statement is due', () => {
    const citation = { id: 'Q1', kind: 'earnings-history', source: 'official-quarterly-history',
      url: 'https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=TEST&type=10-Q', date: '2026-09-30',
      excerpt: '合併後以全市場經驗微調，壞年份假設淨利減少 18.0%（回測中約四次有一次實際更差）。這是歷史幅度，不代表風險已經發生。',
      number: '18.0%', cap: .18, period: '2026Q3', corroborates: false };
    const input = { ...sample, generatedAt: '2026-12-17T20:30:00Z', news: [], segment: null, scenarioEps: 8.2,
      affectedEarningsRatio: .18, evidence: '假設遇到壞年份，淨利減少 18.0% [Q1]。', quantitativeCitations: [citation] };
    expect(scenarioSchema.parse(input).affectedEarningsRatio).toBe(.18);
    expect(scenarioSchema.parse({ ...input, affectedEarningsRatio: .19, scenarioEps: 8.1 }).affectedEarningsRatio).toBeNull();
    expect(scenarioSchema.safeParse({ ...input, generatedAt: '2027-05-20T00:00:00Z' }).success).toBe(false);
    // Read from annual statements, it holds until the next annual statement is filed.
    const yearly = { ...input, quantitativeCitations: [{ ...citation, date: '2025-12-31', period: '2025FY' }] };
    expect(scenarioSchema.parse(yearly).affectedEarningsRatio).toBe(.18);
    expect(scenarioSchema.safeParse({ ...yearly, generatedAt: '2027-05-20T00:00:00Z' }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, cap: .6 }] }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, source: 'official-quarterly-trend' }] }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...citation, kind: 'revenue-proxy' }] }).success).toBe(false);
  });

  it('accepts a year at the latest lower margin and one product no longer sold, each only from its own source', () => {
    const margin = { id: 'Q1', kind: 'margin-now', source: 'official-quarterly-margin',
      url: 'https://mops.twse.com.tw/mops/web/t163sb04', date: '2026-09-30',
      excerpt: '假設接下來一年毛利率都停在最近一季、營收不變，淨利約少 23.5%。', number: '23.5%', cap: .235, period: '2026Q3', corroborates: false };
    const input = { ...sample, generatedAt: '2026-12-17T20:30:00Z', news: [], segment: null, scenarioEps: 7.65,
      affectedEarningsRatio: .235, evidence: '假設毛利率回不去，淨利減少 23.5% [Q1]。', quantitativeCitations: [margin] };
    expect(scenarioSchema.parse(input).affectedEarningsRatio).toBe(.235);
    expect(scenarioSchema.safeParse({ ...input, generatedAt: '2027-05-20T00:00:00Z' }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...margin, source: 'official-quarterly' }] }).success).toBe(false);
    expect(scenarioSchema.safeParse({ ...input, scenarioRules: 1, pendingLossFigures: true }).success).toBe(true);
    expect(scenarioSchema.safeParse({ ...input, scenarioRules: 1.5 }).success).toBe(false);
    const demand = { ...margin, kind: 'demand-drop', source: 'official-quarterly-demand' };
    expect(scenarioSchema.parse({ ...input, quantitativeCitations: [demand] }).affectedEarningsRatio).toBe(.235);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...demand, source: margin.source }] }).success).toBe(false);
    for (const [kind, source] of [['margin-year', 'official-quarterly-margin-year'], ['pretax-year', 'official-quarterly-pretax-year'], ['other-income', 'official-quarterly-other-income'],
      ['loss-year', 'official-quarterly-losses'], ['one-off', 'official-quarterly-one-off'], ['rate-lag', 'official-quarterly-rate-lag'], ['spread-year', 'official-quarterly-spread']]) {
      const row = { ...margin, kind, source };
      expect(scenarioSchema.parse({ ...input, quantitativeCitations: [row] }).affectedEarningsRatio).toBe(.235);
      expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...row, source: margin.source }] }).success).toBe(false);
    }
    // A gain from a business it sold can be more than half of a year's profit.
    const sold = { ...margin, kind: 'other-income', source: 'official-quarterly-other-income', number: '62.0%', cap: .62,
      excerpt: '假設一次性利益不再發生，淨利約少 62.0%。' };
    const without = { ...input, scenarioEps: 3.8, affectedEarningsRatio: .62, evidence: '假設一次性利益不再發生，淨利減少 62.0% [Q1]。',
      quantitativeCitations: [sold] };
    expect(scenarioSchema.parse(without).affectedEarningsRatio).toBe(.62);
    expect(scenarioSchema.safeParse({ ...without, quantitativeCitations: [{ ...sold, number: '85.0%', cap: .85 }] }).success).toBe(false);
    const interest = { ...margin, kind: 'interest-cost', source: 'official-quarterly-debt' };
    expect(scenarioSchema.parse({ ...input, quantitativeCitations: [interest] }).affectedEarningsRatio).toBe(.235);
    expect(scenarioSchema.safeParse({ ...input, quantitativeCitations: [{ ...interest, source: margin.source }] }).success).toBe(false);
    const product = { ...margin, kind: 'product-loss', source: 'official-product-sales', date: '2026-02-12', period: '2025FY',
      url: 'https://www.sec.gov/Archives/edgar/data/1/000000000126000001/a.htm', number: '62.0%', cap: .62, excerpt: '完全停賣，淨利約少 62.0%。' };
    const lost = { ...input, scenarioEps: 3.8, affectedEarningsRatio: .62, evidence: '假設完全停賣，淨利減少 62.0% [Q1]。',
      quantitativeCitations: [product] };
    expect(scenarioSchema.parse(lost).affectedEarningsRatio).toBe(.62);
    expect(scenarioSchema.parse({ ...lost, affectedEarningsRatio: .31, scenarioEps: 6.9 }).affectedEarningsRatio).toBe(.31);
    expect(scenarioSchema.safeParse({ ...lost, quantitativeCitations: [{ ...product, kind: 'product' }] }).success).toBe(false);
  });

  it('rejects a legacy or new unlinked narrative and accepts an authoritative risk-only citation', () => {
    const base = { ...sample, news: [], segment: null, scenarioEps: null,
      affectedEarningsRatio: null, confidence: 'low', riskEvidence: 'An actual risk statement.' };
    for (const value of [base, { ...base, quantitativeCitations: [] }]) {
      expect(scenarioSchema.safeParse(value)).toMatchObject({
        success: false, error: { issues: [{ params: { reason: 'missing-clickable-source' } }] },
      });
    }
    // The source is an actual SEC archive URL, but the legacy scenario exceeds its half cap.
    const sourcedOverCap = scenarioSchema.safeParse({ ...base, segment: sample.segment, scenarioEps: 7,
      affectedEarningsRatio: .3 });
    expect(sourcedOverCap.success).toBe(false);
    if (!sourcedOverCap.success) expect(sourcedOverCap.error.issues).not.toEqual(expect.arrayContaining([
      expect.objectContaining({ params: { reason: 'missing-clickable-source' } }),
    ]));
    const riskSource = { source: 'official-sec-filing', url: sample.segment.url, date: sample.segment.date,
      periodEnd: sample.segment.periodEnd };
    expect(scenarioSchema.parse({ ...base, riskSource, quantitativeCitations: [] }).riskSource).toEqual(riskSource);
    expect(scenarioSchema.safeParse({ ...base, riskSource: { ...riskSource, url: 'https://example.net/filing.htm' },
      quantitativeCitations: [] }).success).toBe(false);
    expect(scenarioSchema.parse({ ...base, news: sample.news, quantitativeCitations: [] }).riskEvidence).toBeNull();
  });

  it('reports missing evidence separately from a sourced invalid response, HTTP errors and 404', async () => {
    const without = { ...sample, scenarioEps: null, affectedEarningsRatio: null, confidence: 'low',
      news: [], segment: null, quantitativeCitations: [] };
    const overCap = { ...sample, riskEvidence: 'A filing risk.', news: [], confidence: 'low' };
    const signal = new AbortController().signal;
    const response = vi.fn()
      .mockResolvedValueOnce(Response.json(without))
      .mockResolvedValueOnce(Response.json(overCap))
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }));
    vi.stubGlobal('fetch', response);
    try {
      await expect(fetchScenario('TEST', signal)).rejects.toBeInstanceOf(ScenarioCitationUnavailable);
      await expect(fetchScenario('TEST', signal)).rejects.not.toBeInstanceOf(ScenarioCitationUnavailable);
      await expect(fetchScenario('TEST', signal)).rejects.toThrow('Scenario unavailable');
      await expect(fetchScenario('TEST', signal)).resolves.toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('binds an exact normalized amount to its own uppercase marker, period and currency', () => {
    const q = { id: 'Q1', kind: 'revenue-proxy', source: 'official-quarterly', url: 'https://mops.twse.com.tw/mops/web/t163sb04',
      date: '2026-11-17', period: '2026Q3', excerpt: '2026Q3 累計營收 1,234,567 千元；去年同期 2,345,678 千元',
      number: '1,234,567', cap: .1, corroborates: false };
    const input = { ...sample, segment: null, news: sample.news, scenarioEps: 9.4,
      affectedEarningsRatio: .06, quantitativeCitations: [q] };
    for (const evidence of ['2026Q3 [Q1] 1,234.567 百萬元（假設）', '假設 1234567 千元 [Q1]。', '假設 [Q1] 1,234,567,000 TWD。']) {
      expect(scenarioSchema.parse({ ...input, evidence }).affectedEarningsRatio).toBe(.06);
    }
    for (const evidence of ['假設 [Q1] 1,234.568 百萬元。', '假設 [Q1] 1,234.567 百萬美元。',
      '假設 [q1] 1,234.567 百萬元。', '假設 [Q1] 1,234.567。', '假設 2025Q3 [Q1] 1,234.567 百萬元。', '假設 2026 年第 4 季 [Q1] 1,234.567 百萬元。',
      '假設 [Q1]；[Q2] 1,234.567 百萬元。']) {
      expect(scenarioSchema.parse({ ...input, evidence }).affectedEarningsRatio).toBeNull();
    }
    const portion = { ...q, number: '8%', excerpt: '8% 相對下滑' };
    expect(scenarioSchema.parse({ ...input, quantitativeCitations: [portion],
      evidence: '假設 [Q1] 比例 0.08。' }).affectedEarningsRatio).toBe(.06);
    expect(scenarioSchema.parse({ ...input, quantitativeCitations: [portion],
      evidence: '假設 [Q1] 0.08。' }).affectedEarningsRatio).toBeNull();
  });

  it('matches the shared normalized-number cases exactly like the Python validator', () => {
    expect(citationCases.cases.length).toBeGreaterThanOrEqual(40);
    for (const { receipt, text, expected } of citationCases.cases) {
      expect([text, trustedCitationNumber(receipt, text)]).toEqual([text, expected]);
    }
  });

  it('halves every uncorroborated exposure kind but not an official adverse measurement', () => {
    const url = 'https://doc.twse.com.tw/server-java/t57sb01?step=1&co_id=2308&year=115&mtype=F';
    const product = { id: 'Q1', kind: 'product', source: 'official-mops-annual', url, date: '2026-05-10',
      period: '2025-12-31', excerpt: '甲產品合併營收占比 60%', number: '60%', cap: .6, corroborates: false };
    const taiwan = { ...sample, symbol: '2308.TW', generatedAt: '2026-12-17T16:20:01Z', segment: null, news: [],
      baseline: { ...sample.baseline, currency: 'TWD', shareBasis: 'tw-restated' },
      evidence: '依 [Q1] 60% 假設需求轉弱。', quantitativeCitations: [product] };
    for (const [ratio, kept] of [[.3, true], [.3001, false], [.6, false]] as const) {
      expect(scenarioSchema.parse({ ...taiwan, affectedEarningsRatio: ratio, scenarioEps: 10 * (1 - ratio) })
        .affectedEarningsRatio).toBe(kept ? ratio : null);
    }
    const monthly = { id: 'Q2', kind: 'revenue-proxy', source: 'official-monthly',
      url: 'https://openapi.twse.com.tw/v1/opendata/t187ap05_L', date: '2026-12-10', period: '2026-11',
      excerpt: '當月營收 940 TWD；去年同月 1,000 TWD', number: '940', cap: .06, corroborates: false };
    const both = { ...taiwan, evidence: '依 [Q1] 60% 假設需求轉弱；[Q2] 940 TWD。', quantitativeCitations: [product, monthly] };
    expect(scenarioSchema.parse({ ...both, affectedEarningsRatio: .06, scenarioEps: 9.4 }).affectedEarningsRatio).toBe(.06);
    expect(scenarioSchema.parse({ ...both, affectedEarningsRatio: .07, scenarioEps: 9.3 }).affectedEarningsRatio).toBeNull();
  });

  it('caps a current annual segment at half without distinct corroboration, including RSS-only', () => {
    const segment = { ...sample.segment, excerpt: 'Operating income 40 USD; consolidated 500 USD', maxRatio: .08 };
    const filed = { id: 'Q1', kind: 'segment', source: 'official-filing', url: segment.url, date: segment.date,
      period: segment.periodEnd, excerpt: segment.excerpt, number: '40', cap: .08, corroborates: false };
    const input = { ...sample, segment, evidence: '假設 [Q1] 40 USD。', quantitativeCitations: [filed] };
    for (const ratio of [.0399, .04, .0401]) {
      expect(scenarioSchema.parse({ ...input, affectedEarningsRatio: ratio, scenarioEps: 10 * (1 - ratio) })
        .affectedEarningsRatio).toBe(ratio <= .04 ? ratio : null);
    }
    const adverse = { id: 'Q2', kind: 'revenue-proxy', source: 'article',
      url: 'https://publisher.example.org/issuer-operations', date: '2026-11-25', period: '2026-11-25',
      excerpt: 'issuer declined 8%', number: '8%', cap: .08, corroborates: true };
    const both = { ...input, evidence: '假設 [Q1] 40 USD；獨立資料 [Q2] 8%。', affectedEarningsRatio: .08, scenarioEps: 9.2 };
    expect(scenarioSchema.parse({ ...both, quantitativeCitations: [filed, adverse] }).affectedEarningsRatio).toBe(.08);
    expect(scenarioSchema.parse({ ...both, quantitativeCitations: [filed, { ...adverse, url: segment.url + '#other' }] })
      .affectedEarningsRatio).toBeNull();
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
