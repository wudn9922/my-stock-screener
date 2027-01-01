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

it('只顯示當前市場已核實的日報沿用狀態，不把沿用名單當成沿用日報', async () => {
  const { reportSchema } = await import('../src/report/schema');
  const { retainedMarketNotice } = await import('../src/report/marketDate');
  const retained = { status: 'retained', asOf: '2026-12-30', reason: '台股掃描覆蓋不足，沿用 2026-12-30 日報' };
  const parsed = reportSchema.parse({ marketUpdates: { TW: retained, US: { status: 'updated' } } });
  expect(retainedMarketNotice(parsed, 'tw')).toBe('台股這次沿用 12/30 報告（台股掃描覆蓋不足）');
  expect(retainedMarketNotice(parsed, 'US')).toBeNull();
  expect(retainedMarketNotice(parsed, 'jp')).toBeNull();
  for (const raw of [{}, { marketUpdates: { TW: { ...retained, status: 'updated', rosterNote: '上櫃名單沿用' } } },
    { marketUpdates: { TW: { ...retained, asOf: 'invalid' } } }])
    expect(retainedMarketNotice(reportSchema.parse(raw), 'TW')).toBeNull();
});
