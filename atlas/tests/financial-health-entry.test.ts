import { readFileSync } from 'node:fs';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { financialHistoryEntry, type HealthEntry } from '../src/report/dataHealth';
import { HealthEntryRow } from '../src/ui/DataHealthPanel';

const source = JSON.parse(readFileSync(new URL('./fixtures/financials/us-full.json', import.meta.url), 'utf8'));
const render = (entry: HealthEntry) => renderToStaticMarkup(createElement(HealthEntryRow, { entry }));

describe('financial health distinguishes file age from reporting period', () => {
  it.each(['2026-11-09T09:54:36Z', '2026-12-10T18:00:00Z'])('shows actual stored periods for a file generated at %s without claiming filing freshness', generatedAt => {
    const result = parseFinancials({ ...source, generatedAt });
    if (result.status !== 'ok') throw Error('invalid financial fixture');
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-12-11T08:00:00Z'));
    try {
      const entry = financialHistoryEntry(result.data);
      expect(entry.date).toBe(generatedAt);
      expect(entry.statementPeriods).toEqual({ quarter: '2025-06-28', annual: '2024-09-28' });
      const text = render(entry);
      expect(text).toContain('財報檔可讀');
      expect(text).toContain('檔案產生時間：');
      expect(text).toContain('檔內最新季報期末：2025-06-28；年報期末：2024-09-28');
      expect(text).not.toMatch(/天未更新|最新申報|上次檢查/);
      expect(render({ id: 'daily', label: '每日報告', status: 'ok', date: '2026-11-09T09:54:36Z' })).toContain('已 31 天未更新');
    } finally { vi.restoreAllMocks(); }
  });
  it('reports a failed refresh with the retained file date and periods, then clears the warning on success', () => {
    const result = parseFinancials(source);
    if (result.status !== 'ok') throw Error('invalid financial fixture');
    const failed = financialHistoryEntry(result.data, 'HTTP 503');
    expect(failed).toMatchObject({ status: 'error', date: source.generatedAt, statementPeriods: { quarter: '2025-06-28' } });
    expect(render(failed)).toContain('讀取失敗');
    expect(render(failed)).toContain('沿用');
    expect(render(failed)).not.toContain('財報檔可讀');
    expect(render(financialHistoryEntry(result.data))).toContain('財報檔可讀');
  });
  it('explicitly identifies a missing series without inventing a date', () => {
    const result = parseFinancials({ ...source, quarterly: {} });
    if (result.status !== 'ok') throw Error('invalid financial fixture');
    expect(render(financialHistoryEntry(result.data))).toContain('檔內最新季報期末：未收錄；年報期末：2024-09-28');
    expect(render({ id: 'financials', label: 'AAPL 財報', status: 'error' })).toContain('讀取失敗');
  });
});
