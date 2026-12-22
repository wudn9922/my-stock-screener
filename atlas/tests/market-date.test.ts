import { expect, it } from 'vitest';
import { marketHeadDate } from '../src/report/marketDate';
import type { Report } from '../src/report/schema';
import { archivedCloseLabel } from '../src/ui/financials/FinancialsHeader';

const report = (asOf: (string | undefined)[]) => ({ reportDate: '2026-12-22',
  markets: [{ key: 'us', indices: asOf.map(day => ({ asOf: day })) }] }) as unknown as Report;

it('dates a market by its own indices and otherwise names the report date as such', () => {
  expect(marketHeadDate(report(['2026-12-21', '2026-12-21']), 'us')).toBe('資料日 2026/12/21');
  for (const dates of [['2026-12-21', '2026-12-22'], ['2026-12-21', undefined], [undefined], []])
    expect(marketHeadDate(report(dates), 'us')).toBe('報告日 2026/12/22');
  expect(marketHeadDate(report(['2026-12-21']), 'eu')).toBe('報告日 2026/12/22');
});

it('labels an archived close with its date and keeps the year of an older one', () => {
  const today = new Date('2026-12-22T12:00:00Z');
  expect(archivedCloseLabel('2026-12-22', today)).toBe('收盤 12/22');
  expect(archivedCloseLabel('2025-12-31', today)).toBe('收盤 2025/12/31');
});
