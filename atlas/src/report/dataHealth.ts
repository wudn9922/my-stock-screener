import type { FinancialHistory } from '../fundamentals/FinancialHistory';

export interface HealthEntry {
  id: string;
  label: string;
  status: 'ok' | 'missing' | 'invalid' | 'error' | 'loading';
  date?: string | null;
  source?: string | null;
  detail?: string;
  /** Periods as recorded in the statement file; its generation date is not a filing/freshness check. */
  statementPeriods?: { quarter: string | null; annual: string | null };
}
let entries: readonly HealthEntry[] = [];
const listeners = new Set<() => void>();
export const dataHealth = {
  subscribe: (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
  getSnapshot: () => entries,
  record(entry: HealthEntry) {
    entries = [...entries.filter((current) => current.id !== entry.id), entry];
    listeners.forEach((listener) => listener());
  },
};
export function healthAge(date: string | null | undefined, now = Date.now()): number | null {
  const time = date ? Date.parse(date) : NaN;
  return Number.isFinite(time) ? Math.max(0, Math.floor((now - time) / 86400000)) : null;
}

export function financialHistoryEntry(history: FinancialHistory, refreshError?: string): HealthEntry {
  return {
    id: 'financials', label: `${history.symbol} 財報`, status: refreshError ? 'error' : 'ok', date: history.generatedAt, source: history.source,
    statementPeriods: { quarter: history.quarterly.end.at(-1) ?? null, annual: history.annual.end.at(-1) ?? null },
    detail: refreshError ? `${refreshError}沿用上次成功讀取的舊資料。` : `${history.quarterly.end.length} 季、${history.annual.end.length} 年；品質 ${history.quality.level ?? '未評定'}；缺值仍以「—」呈現`,
  };
}
