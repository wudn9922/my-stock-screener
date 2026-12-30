import { z } from 'zod';
import { trustedCitationNumber } from './quantCitationNumber';
import { financialsKey, type FinancialHistory } from './FinancialHistory';
import { assessEligibility, conservativeEps, conservativePePriceIssue } from './conservativePe';
import { reportUrl } from '../report/loadReport';

const date = z.iso.date();
const daysBetween = (later: string, earlier: string) => (Date.parse(later) - Date.parse(earlier)) / 86_400_000;
const https = z.string().max(4096).refine(value => {
  try { const url = new URL(value); return url.protocol === 'https:' && !url.username && !url.password; } catch { return false; }
});
const baselineSchema = z.object({
  eps: z.number().positive(), basis: z.enum(['ttm', 'annual']), end: date, annualEnd: date,
  currency: z.enum(['USD', 'TWD']), shareBasis: z.enum(['tw-restated', 'us-reported', 'adr']),
  adrRatio: z.number().positive().nullable(),
}).strict().refine(value => (value.shareBasis === 'adr') === (value.adrRatio !== null)
  && (value.shareBasis === 'tw-restated') === (value.currency === 'TWD')
  && daysBetween(value.end, value.annualEnd) >= -7
  && daysBetween(value.end, value.annualEnd) <= (value.basis === 'annual' ? 7 : 395));

export type ScenarioBaseline = z.infer<typeof baselineSchema>;

/** Both the report builder and the card must agree on W6 eligibility, period and EPS basis. */
export function conservativePeScenarioBaseline(history: FinancialHistory): ScenarioBaseline | null {
  const annual = conservativeEps(history, 'annual');
  const eligibility = assessEligibility(annual);
  if (!eligibility.applicable || conservativePePriceIssue(history)) return null;
  const quarters = conservativeEps(history, 'quarterly').slice(-4);
  const ttm = quarters.length === 4 && quarters.every((row, i) => {
    if (row.eps === null || !Number.isFinite(row.eps) || row.period === null) return false;
    if (i === 0) return true;
    const previous = quarters[i - 1]!;
    const days = daysBetween(row.end, previous.end);
    return row.period === previous.period! + 1 && days >= 65 && days <= 115;
  });
  const total = ttm ? quarters.reduce((sum, row) => sum + row.eps!, 0) : 0;
  const year = annual.at(-1)!;
  const period = ttm && total > 0 && quarters.at(-1)!.end >= year.end
    ? { eps: total, end: quarters.at(-1)!.end, basis: 'ttm' as const }
    : { eps: year.eps!, end: year.end, basis: 'annual' as const };
  const baseline = baselineSchema.safeParse({ ...period, annualEnd: history.annual.secEnd?.at(-1) ?? year.end, currency: history.currency,
    shareBasis: history.market === 'TW' ? 'tw-restated' : history.adrRatio ? 'adr' : 'us-reported',
    adrRatio: history.adrRatio?.epsFactor ?? null,
  });
  return baseline.success ? baseline.data : null;
}

const internalNarrativeLabels = {
  segments: '分部資料', riskFactors: '財報揭露的風險因素', affectedEarningsRatio: '盈餘減損比例',
  scenarioEps: '情境 EPS', segmentEvidence: '分部資料依據', riskEvidence: '引用的風險因素',
};
const internalNarrativeKeys = new RegExp(`(?<![A-Za-z0-9_])(${Object.keys(internalNarrativeLabels).join('|')})(?![A-Za-z0-9_])`, 'g');

/** Compatibility for already-published model commentary, not filing citations. */
export function naturalizeScenarioNarrative(text: string): string {
  return text
    .replace(/\bsegments\s*(?:為|[:=]|is)\s*`?null\b`?/g, '沒有可核對的分部資料')
    .replace(/(?:將\s*)?\baffectedEarningsRatio\s*(?:設為|為|[:=]|is)\s*`?null\b`?/g, '無法估計盈餘減損比例')
    .replace(internalNarrativeKeys, key => internalNarrativeLabels[key as keyof typeof internalNarrativeLabels]!);
}

const segmentMetric = z.enum(['operating-income', 'pre-tax-income', 'net-income', 'issuer-reported-profit']);
// Keep in sync with the report writer. Apply to legacy scenarios too.
const FILING_ONLY_MAX_SHARE = 0.5;
const REFRESH_LOOKBACK_DAYS = 30;
const FIRST_LOOKBACK_DAYS = 183;
const windowDays = (value: { evidenceWindowDays?: number }) => value.evidenceWindowDays ?? REFRESH_LOOKBACK_DAYS;
const missingClickableSource = {
  code: 'custom' as const,
  message: 'No verified clickable scenario source',
  params: { reason: 'missing-clickable-source' },
};
const officialCorroboration = {
  'official-monthly': ['https://openapi.twse.com.tw/v1/opendata/t187ap05_L', 'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O'],
  'official-quarterly': ['https://mops.twse.com.tw/mops/web/t163sb04'],
} as const satisfies Record<string, readonly string[]>;

const annualFilingSource = z.enum(['official-mops-annual', 'official-issuer-annual']);
const annualRiskSchema = z.object({ url: https, date, periodEnd: date, source: annualFilingSource,
  page: z.number().int().min(1).max(320) }).strict();
const secRiskSchema = z.object({ url: https, date, periodEnd: date, source: z.literal('official-sec-filing') }).strict();
function secFilingLink(raw: string): boolean {
  const url = new URL(raw);
  return url.host === 'www.sec.gov' && /^\/Archives\/edgar\/.+\.(?:html?|txt)$/i.test(url.pathname);
}
export const officialAnnouncementSchema = z.object({ id: z.string().regex(/^A[1-4]$/), date,
  publishedAt: z.iso.datetime({ offset: true }), title: z.string().min(1).max(150),
  summary: z.string().max(100), url: z.enum(['https://data.gov.tw/dataset/18415', 'https://data.gov.tw/dataset/18418']),
  attribution: z.string().min(1).max(95), license: z.literal('https://data.gov.tw/license'),
}).strict();
function annualFilingLink(url: string, source: z.infer<typeof annualFilingSource>, symbol: string, period: string): boolean {
  const stock = /^([1-9][0-9]{3}[A-Z]?)\.(?:TW|TWO)$/.exec(symbol);
  if (!stock) return false;
  const parsed = new URL(url);
  const fiscalYear = Number(period.slice(0, 4));
  if (source === 'official-mops-annual') {
    const year = parsed.searchParams.getAll('year');
    const code = parsed.searchParams.getAll('co_id');
    return parsed.host === 'doc.twse.com.tw' && parsed.pathname === '/server-java/t57sb01'
      && code.length === 1 && code[0] === stock[1] && year.length === 1
      && [String(fiscalYear - 1911), String(fiscalYear + 1 - 1911)].includes(year[0]!);
  }
  return symbol === '2330.TW' && parsed.host === 'investor.tsmc.com'
    && new RegExp(`^/sites/ir/annual-report/${fiscalYear}/[^/]+\\.pdf$`, 'i').test(parsed.pathname);
}
const taipeiDay = (value: string) => new Date(Date.parse(value) + 8 * 3600000).toISOString().slice(0, 10);

const quantitativeCitationSchema = z.object({
  id: z.string().regex(/^Q[1-8]$/),
  kind: z.enum(['segment', 'product', 'geography', 'customer', 'revenue-proxy', 'earnings-charge', 'earnings-trend', 'earnings-history', 'margin-now', 'margin-year', 'pretax-year', 'demand-drop', 'other-income', 'interest-cost', 'product-loss', 'loss-year', 'rate-lag', 'spread-year', 'one-off']),
  source: z.enum(['official-filing', 'official-issuer-release', 'official-mops-annual', 'official-issuer-annual', 'official-monthly', 'official-quarterly', 'official-quarterly-trend', 'official-quarterly-history', 'official-quarterly-margin', 'official-quarterly-margin-year', 'official-quarterly-pretax-year', 'official-quarterly-demand', 'official-quarterly-other-income', 'official-quarterly-debt', 'official-quarterly-losses', 'official-quarterly-spread', 'official-quarterly-rate-lag', 'official-quarterly-one-off', 'official-product-sales', 'article']),
  url: https, date,
  excerpt: z.string().min(1).max(2000),
  number: z.string().min(1).max(48).regex(/^[0-9,.]+[%％]?$/),
  cap: z.number().positive().max(1),
  period: z.string().regex(/^[0-9]{4}-(?:0[1-9]|1[0-2])(?:-[0-9]{2})?$|^[0-9]{4}(?:Q[1-4]|FY)$/).nullable(),
  corroborates: z.boolean(),
}).strict();
type QuantitativeCitation = z.infer<typeof quantitativeCitationSchema>;

const exposureKinds = new Set<QuantitativeCitation['kind']>(['segment', 'product', 'geography', 'customer']);
// The disclosed exposure share behind a row's cap, before any kind cap.
function exposureShare(row: QuantitativeCitation): number {
  return row.kind !== 'segment' && /^[0-9]{1,3}(?:\.[0-9]{1,4})?[%％]$/.test(row.number)
    ? Number(row.number.slice(0, -1)) / 100 : row.cap;
}

function containsNumber(text: string, number: string): boolean {
  const literal = number.replaceAll('.', '\\.');
  return new RegExp(`(?:^|[^0-9.,%％])${literal}(?![0-9,%％]|\\.[0-9])`).test(text);
}

// Computed from the company's own quarterly statements: two straight quarters of falling profit (only until the
// next report is due), how much its yearly profit fell in its own bad years (until a later statement replaces it),
// a year at the latest quarter's lower gross margin, its own bad year for that margin once more, no income from outside the
// business (or no gain from a business it sold), one more point of interest on all its debt, one product of its latest 10-K no longer sold,
// or a bank's credit losses or interest margin, or an insurer's claims, back at the company's own bad year.
const COMPUTED_ROWS: Partial<Record<QuantitativeCitation['kind'], { source: QuantitativeCitation['source']; days: number; cap: number }>> = {
  'earnings-trend': { source: 'official-quarterly-trend', days: 135, cap: 0.5 },
  'earnings-history': { source: 'official-quarterly-history', days: 200, cap: 0.5 },
  'margin-now': { source: 'official-quarterly-margin', days: 135, cap: 0.5 },
  'pretax-year': { source: 'official-quarterly-pretax-year', days: 135, cap: 0.5 },
  'margin-year': { source: 'official-quarterly-margin-year', days: 135, cap: 0.5 },
  'other-income': { source: 'official-quarterly-other-income', days: 135, cap: 0.8 },
  'demand-drop': { source: 'official-quarterly-demand', days: 135, cap: 0.5 },
  'interest-cost': { source: 'official-quarterly-debt', days: 135, cap: 0.5 },
  'loss-year': { source: 'official-quarterly-losses', days: 135, cap: 0.5 },
  'one-off': { source: 'official-quarterly-one-off', days: 135, cap: 0.5 },
  'rate-lag': { source: 'official-quarterly-rate-lag', days: 135, cap: 0.5 },
  'spread-year': { source: 'official-quarterly-spread', days: 135, cap: 0.5 },
  'product-loss': { source: 'official-product-sales', days: 540, cap: 0.9 },
};
const COMPUTED_SOURCES = new Set(Object.values(COMPUTED_ROWS).map(row => row.source));
// Bad years read from annual statements ("2025FY") hold until the next annual statement is filed.
const ANNUAL_HISTORY_DAYS = 460;

function eligibleCitation(row: QuantitativeCitation, generatedDay: string, lookbackDays: number): boolean {
  const age = daysBetween(generatedDay, row.date);
  const computed = COMPUTED_ROWS[row.kind];
  if (computed ? row.source !== computed.source : COMPUTED_SOURCES.has(row.source)) return false;
  if (computed) {
    const days = row.kind === 'earnings-history' && row.period?.endsWith('FY') ? ANNUAL_HISTORY_DAYS : computed.days;
    return age >= 0 && age <= days && row.cap <= computed.cap
      && !row.corroborates && containsNumber(row.excerpt, row.number);
  }
  return age >= 0 && age <= (row.source === 'article' ? lookbackDays
    : row.source === 'official-issuer-release' ? Math.max(90, lookbackDays) : 540)
    && containsNumber(row.excerpt, row.number)
    && (row.kind !== 'customer' || row.cap <= 0.15)
    && (row.kind !== 'revenue-proxy' && row.kind !== 'earnings-charge' || row.cap <= 0.10)
    && (!row.corroborates || row.source === 'article' && row.kind === 'revenue-proxy');
}


export const scenarioSchema = z.object({
  version: z.literal(1),
  scenarioRules: z.number().int().nonnegative().optional(),
  pendingLossFigures: z.boolean().optional(),
  promptVersion: z.number().int().positive().optional(),
  riskEvidence: z.string().min(1).refine(value => Array.from(value).length <= 250).nullable().optional(),
  riskSource: z.union([annualRiskSchema, secRiskSchema]).optional(),
  officialAnnouncements: z.array(officialAnnouncementSchema).max(4).optional(),
  officialAnnouncementCoverage: z.number().int().min(0).max(FIRST_LOOKBACK_DAYS).optional(),
  // A stock's first analysis reads about half a year of evidence; later refreshes read 30 days.
  evidenceWindowDays: z.union([z.literal(REFRESH_LOOKBACK_DAYS), z.literal(FIRST_LOOKBACK_DAYS)]).optional(),
  halfYearReviewedOn: date.optional(),
  symbol: z.string(),
  generatedAt: z.iso.datetime({ offset: true }),
  baseline: baselineSchema,
  scenarioEps: z.number().nonnegative().nullable(),
  affectedEarningsRatio: z.number().min(0).max(1).nullable(),
  concern: z.string().min(1).max(2000),
  evidence: z.string().min(1).max(2000),
  confidence: z.enum(['low', 'medium', 'high']),
  // Legacy provider ids remain readable; new ids are reviewed in the backend config.
  provider: z.string().regex(/^[a-z][a-z0-9-]{0,39}$/).nullish(),
  model: z.string().trim().min(1).nullish(),
  modelRevision: z.string().min(1).optional(),
  modelEffort: z.string().min(1).optional(),
  news: z.array(z.object({ url: https, date, title: z.string().min(1).max(300) })).max(20),
  quantitativeCitations: z.array(quantitativeCitationSchema).max(8).optional(),
  segment: z.object({ url: https, date, periodEnd: date,
    metric: segmentMetric,
    excerpt: z.string().min(1).max(2000), maxRatio: z.number().positive().max(1) }).nullable(),
}).strict().refine(value => {
  const generatedDay = new Date(value.generatedAt).toISOString().slice(0, 10);
  if (value.baseline.end > generatedDay || value.baseline.annualEnd > generatedDay
      || value.news.some(item => daysBetween(generatedDay, item.date) > windowDays(value) || item.date > generatedDay)
      || (value.halfYearReviewedOn !== undefined && value.halfYearReviewedOn > taipeiDay(value.generatedAt))) return false;
  if (value.segment && (value.segment.date > generatedDay || value.segment.date < value.segment.periodEnd
      || Math.abs(daysBetween(value.baseline.annualEnd, value.segment.periodEnd)) > 7
      || daysBetween(generatedDay, value.segment.periodEnd) > 540)) return false;
  const taipei = taipeiDay(value.generatedAt);
  const risk = value.riskSource;
  const secRisk = risk?.source === 'official-sec-filing';
  if (risk && (!value.riskEvidence || risk.date < risk.periodEnd || risk.date > (secRisk ? generatedDay : taipei)
      || daysBetween(secRisk ? generatedDay : taipei, risk.periodEnd) > 540
      || (risk.source === 'official-sec-filing'
        ? !secFilingLink(risk.url) || Math.abs(daysBetween(value.baseline.annualEnd, risk.periodEnd)) > 7
        : risk.periodEnd !== value.baseline.annualEnd || !annualFilingLink(risk.url, risk.source, value.symbol, risk.periodEnd)))) return false;
  if (value.officialAnnouncements?.some(item => !item.publishedAt.endsWith('+08:00')
      || Date.parse(item.publishedAt) > Date.parse(value.generatedAt)
      || taipeiDay(item.publishedAt) !== item.date || daysBetween(taipei, item.date) >= Math.max(90, windowDays(value))
      || !value.symbol.endsWith(item.url.endsWith('18415') ? '.TW' : '.TWO'))) return false;
  if (value.quantitativeCitations !== undefined) return true; // Validation of new estimates sanitizes numbers, not prose.
  if (value.scenarioEps === null || value.affectedEarningsRatio === null)
    return value.scenarioEps === null && value.affectedEarningsRatio === null && value.confidence === 'low';
  return value.segment !== null && value.confidence !== 'high'
    && value.affectedEarningsRatio <= value.segment.maxRatio * (value.news.length ? 1 : FILING_ONLY_MAX_SHARE)
    && Math.abs(value.scenarioEps - value.baseline.eps * (1 - value.affectedEarningsRatio)) <= 1e-8;
}).superRefine((value, ctx) => {
  if (value.quantitativeCitations === undefined && !value.news.length && !value.riskSource
    && (!value.riskEvidence || !value.segment || !secFilingLink(value.segment.url) || value.confidence !== 'low')) {
    ctx.addIssue(missingClickableSource);
  }
}).transform((value, ctx) => {
  if (value.quantitativeCitations === undefined) return value; // Historical reports keep their original caps.
  const generatedDay = new Date(value.generatedAt).toISOString().slice(0, 10);
  const idCounts = new Map<string, number>();
  for (const row of value.quantitativeCitations) idCounts.set(row.id, (idCounts.get(row.id) ?? 0) + 1);
  const citations = value.quantitativeCitations.filter(row => {
    if (idCounts.get(row.id) !== 1 || !trustedCitationNumber(row, value.evidence)) return false;
    if (row.kind === 'segment' && (row.excerpt !== value.segment?.excerpt || row.url !== value.segment?.url
        || row.date !== value.segment?.date || !secFilingLink(row.url))) return false;
    if (row.source === 'official-monthly') return eligibleCitation(row, taipeiDay(value.generatedAt), windowDays(value));
    if (row.source !== 'official-mops-annual' && row.source !== 'official-issuer-annual') return eligibleCitation(row, generatedDay, windowDays(value));
    const share = /^[0-9]{1,3}(?:\.[0-9]{1,4})?[%％]$/.test(row.number) ? Number(row.number.slice(0, -1)) / 100 : NaN;
    return eligibleCitation(row, taipeiDay(value.generatedAt), windowDays(value)) && row.period === value.baseline.annualEnd
      && row.date >= value.baseline.annualEnd && Number.isFinite(share) && share <= 1 && row.cap <= share
      && ['product', 'geography', 'customer'].includes(row.kind)
      && annualFilingLink(row.url, row.source, value.symbol, value.baseline.annualEnd);
  });
  if (!value.news.length && !value.riskSource && !citations.length) {
    ctx.addIssue(missingClickableSource);
    return z.NEVER;
  }
  const segment = value.segment;
  // Same rule as scripts/conservative_pe_quantitative.py supported_cap: without a
  // separately sourced adverse measurement, at most half of any cited exposure.
  const corroborated = citations.some(row => row.kind === 'revenue-proxy'
    && (segment === null || row.url.split('#')[0] !== segment.url.split('#')[0])
    && ((row.source === 'official-monthly' || row.source === 'official-quarterly')
      ? (officialCorroboration[row.source] as readonly string[]).includes(row.url)
      : row.source === 'article' && row.corroborates));
  const ratio = value.affectedEarningsRatio;
  const eps = value.scenarioEps;
  const admitted = ratio !== null && eps !== null && citations.length > 0
    && citations.length === value.quantitativeCitations.length
    && citations.every(row => ratio <= (corroborated || !exposureKinds.has(row.kind) ? row.cap
      : Math.min(row.cap, exposureShare(row) * FILING_ONLY_MAX_SHARE)))
    && (segment === null || ratio <= segment.maxRatio * (corroborated ? 1 : FILING_ONLY_MAX_SHARE))
    && Math.abs(eps - value.baseline.eps * (1 - ratio)) <= 1e-8;
  return { ...value, riskEvidence: value.riskSource ? value.riskEvidence : null,
    quantitativeCitations: citations, affectedEarningsRatio: admitted ? ratio : null,
    scenarioEps: admitted ? eps : null,
    confidence: admitted && value.confidence !== 'low' && citations.some(row => row.corroborates)
      ? 'medium' as const : 'low' as const };
});

export type Scenario = z.infer<typeof scenarioSchema>;
export function scenarioIsCurrent(scenario: Scenario, now = Date.now()): boolean {
  const age = now - Date.parse(scenario.generatedAt);
  // Backend REFRESH_DAYS = 30, plus 7 days of scheduling grace.
  return age >= 0 && age < 37 * 86400000;
}
export function sameScenarioBaseline(a: ScenarioBaseline, b: ScenarioBaseline): boolean {
  return a.eps === b.eps && a.basis === b.basis && a.end === b.end && a.annualEnd === b.annualEnd && a.currency === b.currency
    && a.shareBasis === b.shareBasis && a.adrRatio === b.adrRatio;
}
export function scenarioPe(price: { value: number; currency: string } | null, scenario: Scenario,
  baseline: ScenarioBaseline, now = Date.now()): number | null {
  return price !== null && Number.isFinite(price.value) && price.value > 0 && price.currency === baseline.currency
    && sameScenarioBaseline(scenario.baseline, baseline) && scenarioIsCurrent(scenario, now)
    && scenario.scenarioEps !== null && scenario.scenarioEps > 0 && Number.isFinite(price.value / scenario.scenarioEps)
    ? price.value / scenario.scenarioEps : null;
}
export class ScenarioCitationUnavailable extends Error {
  constructor() { super('No verified clickable scenario source'); }
}

export async function fetchScenario(symbol: string, signal: AbortSignal): Promise<Scenario | null> {
  const key = financialsKey(symbol);
  if (!key) return null;
  const url = new URL('conservative-pe/' + encodeURIComponent(key) + '.json', reportUrl()).href;
  const response = await fetch(url, { signal, cache: 'no-cache' });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('Scenario unavailable');
  const result = scenarioSchema.safeParse(await response.json());
  if (!result.success) {
    if (result.error.issues.some(issue => issue.code === 'custom'
      && issue.params?.reason === missingClickableSource.params.reason)) throw new ScenarioCitationUnavailable();
    throw result.error;
  }
  if (result.data.symbol !== key) throw new Error('Symbol mismatch');
  return result.data;
}

const stressSegment = z.object({
  name: z.string().min(1).max(2000), excerpt: z.string().min(1).max(2000), metric: segmentMetric,
  ratio: z.number().positive().max(1), url: https, date, periodEnd: date,
}).strict();
export const stressRowSchema = z.object({
  baseline: baselineSchema, stressRatio: z.number().positive().max(0.30),
  stressEps: z.number().positive(), segment: stressSegment,
}).strict().refine(row => row.baseline.currency === 'USD'
  && Math.abs(row.stressRatio - 0.30 * row.segment.ratio) <= 1e-8
  && Math.abs(row.stressEps - row.baseline.eps * (1 - row.stressRatio)) <= 1e-8);
const stressEnvelopeSchema = z.object({
  version: z.literal(1), generatedAt: z.iso.datetime({ offset: true }),
  haircut: z.literal(0.30), rows: z.record(z.string(), z.unknown()),
}).strict();
export type StressRow = z.infer<typeof stressRowSchema>;

export async function fetchStress(symbol: string, signal: AbortSignal): Promise<StressRow | null> {
  const key = financialsKey(symbol);
  if (!key || /\.TWO?$/.test(key)) return null;
  const response = await fetch(new URL('conservative-pe-stress.json', reportUrl()).href, { signal, cache: 'no-cache' });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('Stress report unavailable');
  const report = stressEnvelopeSchema.parse(await response.json());
  const row = stressRowSchema.safeParse(report.rows[key]);
  if (!row.success) return null;
  const generated = new Date(report.generatedAt).toISOString().slice(0, 10);
  const { baseline, segment } = row.data;
  return segment.date >= segment.periodEnd && segment.date <= generated && baseline.end <= generated
    && Math.abs(daysBetween(baseline.annualEnd, segment.periodEnd)) <= 7
    && daysBetween(generated, segment.periodEnd) <= 540
    && daysBetween(new Date().toISOString().slice(0, 10), segment.periodEnd) <= 540 ? row.data : null;
}

export function mechanicalStressPe(price: { value: number; currency: string } | null,
  row: StressRow, baseline: ScenarioBaseline): number | null {
  if (!price || !sameScenarioBaseline(row.baseline, baseline) || price.currency !== baseline.currency
      || !Number.isFinite(price.value) || price.value <= 0) return null;
  const value = price.value / row.stressEps;
  return Number.isFinite(value) ? value : null;
}
