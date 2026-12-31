import { z } from 'zod';
import type { PeriodKind } from '../fundamentals/FinancialHistory';
import { FIELD_LABELS } from '../fundamentals/financialMetrics';
import { reportUrl } from './loadReport';
import { forgetOptionalArtifactMissing, rememberOptionalArtifactMissing, wasOptionalArtifactMissing } from './optionalArtifact';

/** Why a US or foreign statement has a blank. Written by scripts/build_statement_gaps.py, which also words every reason. */
const company = z.object({
  freq: z.string().optional(),
  missingFile: z.string().optional(),
  gaps: z.record(z.string(), z.array(z.string())).optional(),
});
const schema = z.object({
  version: z.literal(1),
  texts: z.record(z.string(), z.string().min(1).max(60)),
  companies: z.record(z.string(), company),
});
export type StatementGapsFile = z.infer<typeof schema>;
export const parseStatementGaps = (raw: unknown): StatementGapsFile | null => schema.safeParse(raw).data ?? null;

/** Periods a "*" target covers (sec_history_heal.py AUDITED). */
const RECENT: Record<PeriodKind, number> = { quarterly: 12, annual: 10 };
/** The metrics' own words for a blank field → the field name of the file. */
const FIELD_OF_REASON: Record<string, string> = {
  ...Object.fromEntries((['revenue', 'netIncome', 'totalAssets', 'equity', 'operatingCashFlow'] as const).map(field => [`缺${FIELD_LABELS[field]}`, field])),
  缺淨利: 'netIncome', '缺 EPS': 'eps',
};

export interface StatementGaps {
  missingFile?: string | null;
  /** 「SEC 只有這家公司的半年報數字，沒有單季」; null for a quarterly reporter. */
  frequency: string | null;
  /** Reason of a metric that is blank at `ends[index]`, or null when nobody knows one. */
  why(kind: PeriodKind, reason: string | undefined, ends: readonly string[], index: number): string | null;
  /** Periods missing between two neighbouring stored ones; neighbouring holes with one reason are one. */
  holes(kind: PeriodKind, ends: readonly string[]): { from: string; to: string; text: string }[];
}

export function statementGapsFor(file: StatementGapsFile | null, key: string): StatementGaps | null {
  const entry = file && Object.hasOwn(file.companies, key) ? file.companies[key]! : null;
  if (!file || !entry) return null;
  const textOf = (code: string) => (Object.hasOwn(file.texts, code) ? file.texts[code]! : null);
  const reasons = new Map<string, string>();
  const runs: { column: string; from: string; to: string; text: string }[] = [];
  for (const [code, targets] of Object.entries(entry.gaps ?? {})) {
    const text = textOf(code);
    if (!text) continue;
    for (const target of targets) {
      const [kind, ends = '', fields = ''] = target.split(':');
      for (const end of ends.split(',')) for (const field of fields.split(',')) {
        const [from = '', to] = end.split('~');
        if (to) runs.push({ column: `${kind}:${field}`, from, to, text });
        else reasons.set(`${kind}:${end}:${field}`, text);
      }
    }
  }
  const frequency = entry.freq ? textOf(entry.freq) : null;
  return {
    frequency,
    missingFile: entry.missingFile ? textOf(entry.missingFile) : null,
    why(kind, reason, ends, index) {
      const field = reason && FIELD_OF_REASON[reason];
      if (!field) return null;
      const recent = index >= ends.length - RECENT[kind] ? reasons.get(`${kind[0]}:*:${field}`) : undefined;
      const run = runs.find(({ column, from, to }) => column === `${kind[0]}:${field}` && from <= ends[index]! && ends[index]! <= to);
      return reasons.get(`${kind[0]}:${ends[index]}:${field}`) ?? run?.text ?? recent ?? (kind === 'quarterly' ? frequency : null);
    },
    holes(kind, ends) {
      const found: { from: string; to: string; text: string }[] = [];
      for (let i = 1; i < ends.length; i++) {
        const text = reasons.get(`${kind[0]}:${ends[i - 1]}/${ends[i]}:`);
        const last = found.at(-1);
        if (text && last?.to === ends[i - 1] && last.text === text) last.to = ends[i]!;
        else if (text) found.push({ from: ends[i - 1]!, to: ends[i]!, text });
      }
      return found;
    },
  };
}

let loaded: Promise<StatementGapsFile | null> | null = null;
/** Null whenever the file is absent, unreadable or unreachable: the page then shows its blanks without a reason. */
export function loadStatementGaps(): Promise<StatementGapsFile | null> {
  const url = new URL('statement-gaps.json', reportUrl()).href;
  if (!loaded && wasOptionalArtifactMissing(url)) return Promise.resolve(null);
  return loaded ??= fetch(url, { cache: 'no-cache' }).then(async response => {
    if (response.status === 404) rememberOptionalArtifactMissing(url);
    const file = response.ok ? parseStatementGaps(await response.json()) : null;
    if (file) forgetOptionalArtifactMissing(url);
    else loaded = null;
    return file;
  }).catch(() => { loaded = null; return null; });
}
