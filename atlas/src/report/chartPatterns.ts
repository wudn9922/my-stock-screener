import { z } from 'zod';
import { forgetOptionalArtifactMissing, recordOptionalArtifactError, recordOptionalArtifactSuccess, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';
import { reportUrl } from './loadReport';

/** Chart patterns of the last close (scripts/build_chart_patterns.py). 一字型 exists only for Taiwan. */
export const CHART_PATTERNS = ['box', 'vcp', 'vbox', 'v', 'w', 'flat'] as const;
export type ChartPattern = (typeof CHART_PATTERNS)[number];
export const CHART_PATTERN_LABELS: Record<ChartPattern, string> = {
  box: '箱型', vcp: 'VCP', vbox: 'V轉小箱', v: 'V轉整理', w: 'W底／ABC', flat: '一字型',
};
export const patternsOf = (market: 'TW' | 'US') => CHART_PATTERNS.filter(pattern => market === 'TW' || pattern !== 'flat');
export const PATTERN_STAGES = ['near', 'broken'] as const;
export type PatternStage = (typeof PATTERN_STAGES)[number];
export const PATTERN_STAGE_LABELS: Record<PatternStage, string> = { near: '快突破', broken: '已突破' };
/** Empty `kinds` = any pattern; the stage applies to the same pattern. */
export interface PatternFilter { kinds: ChartPattern[]; stage: PatternStage | null }

const row = z.object({
  symbol: z.string().min(1), pattern: z.enum(CHART_PATTERNS), status: z.enum(['forming', 'broken']),
  note: z.string(), low: z.number(), level: z.number().positive().optional(), distPct: z.number().optional(),
  near: z.boolean().optional(), days: z.number().int().min(1).optional(),
}).refine(entry => entry.status === 'forming' || entry.days !== undefined);
export type PatternRow = z.infer<typeof row>;
const market = z.object({ asOf: z.iso.date(), rows: z.array(row) });
const report = z.object({ version: z.literal(1), markets: z.object({ TW: market.optional(), US: market.optional() }) });

export type ChartPatterns = Partial<Record<'TW' | 'US', { asOf: string; bySymbol: ReadonlyMap<string, readonly PatternRow[]> }>>;

export function parseChartPatterns(raw: unknown): ChartPatterns | null {
  const result = report.safeParse(raw);
  if (!result.success) return null;
  const parsed: ChartPatterns = {};
  for (const key of ['TW', 'US'] as const) {
    const source = result.data.markets[key];
    if (!source) continue;
    const bySymbol = new Map<string, PatternRow[]>();
    for (const entry of source.rows) bySymbol.set(entry.symbol, [...(bySymbol.get(entry.symbol) ?? []), entry]);
    parsed[key] = { asOf: source.asOf, bySymbol };
  }
  return parsed;
}

/** The stock's patterns that satisfy the condition, the ones about to break out first. */
export function matchingPatterns(file: ChartPatterns | null | undefined, marketKey: 'TW' | 'US', symbol: string, filter: PatternFilter): PatternRow[] {
  return (file?.[marketKey]?.bySymbol.get(symbol) ?? [])
    .filter(entry => (!filter.kinds.length || filter.kinds.includes(entry.pattern))
      && (filter.stage === null || (filter.stage === 'near' ? entry.near === true : entry.status === 'broken')))
    .sort((a, b) => Number(b.near ?? false) - Number(a.near ?? false));
}

export interface NearBreakout { symbol: string; pattern: ChartPattern; level: number; distPct: number }
/** Every stock about to break out, once each with its nearest breakout price, the closest first. */
export function nearBreakouts(file: ChartPatterns | null | undefined, marketKey: 'TW' | 'US'): NearBreakout[] {
  const found: NearBreakout[] = [];
  for (const [symbol, rows] of file?.[marketKey]?.bySymbol ?? []) {
    const nearest = rows.flatMap(({ near, pattern, level, distPct }) =>
      near && level !== undefined && distPct !== undefined ? [{ symbol, pattern, level, distPct }] : [])
      .sort((a, b) => a.distPct - b.distPct)[0];
    if (nearest) found.push(nearest);
  }
  return found.sort((a, b) => a.distPct - b.distPct || a.symbol.localeCompare(b.symbol));
}

/** 「W底／ABC 差1.3%」, 「箱型 突破第3天」 or just the name while there is no breakout price yet. */
export function patternText(entry: PatternRow): string {
  const label = CHART_PATTERN_LABELS[entry.pattern];
  if (entry.status === 'broken') return `${label} 突破第${entry.days}天`;
  return entry.distPct === undefined ? label : `${label} 差${Math.max(0, entry.distPct).toFixed(1)}%`;
}
export function patternDetail(entry: PatternRow): string {
  const level = entry.level === undefined ? '尚無突破價' : `突破價 ${Number(entry.level.toFixed(2))}`;
  return `${patternText(entry)}：${level}，型態低點 ${Number(entry.low.toFixed(2))}，${entry.note}`;
}

let pending: Promise<ChartPatterns | null> | null = null;
export function loadChartPatterns(refresh = false): Promise<ChartPatterns | null> {
  const url = new URL('chart-patterns.json', reportUrl()).href;
  if (!refresh && wasOptionalArtifactMissing(url)) return Promise.resolve(null);
  const label = 'K 線型態';
  return pending ??= fetch(url, { cache: 'no-cache' }).then(async response => {
    if (response.status === 404) { rememberOptionalArtifactMissing(url); return null; }
    if (!response.ok) { recordOptionalArtifactError(label, response.status); return null; }
    const file = parseChartPatterns(await response.json().catch(() => null));
    if (file) { forgetOptionalArtifactMissing(url); recordOptionalArtifactSuccess(label, file.TW?.asOf ?? file.US?.asOf ?? ''); }
    else recordOptionalArtifactError(label, 'invalid');
    return file;
  }).catch(() => { recordOptionalArtifactError(label, 'network'); return null; })
    .finally(() => { pending = null; });
}
