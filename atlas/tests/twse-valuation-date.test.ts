import { describe, expect, it, vi } from 'vitest';
import { chooseTwsePe, parseTwseDatedReport, twseDatedReportDay, twseDatedReportUrl } from '../scripts/twse-valuation-date';
import { buildTaiwanRecords, type TaiwanPeRow, type ValuationRecord } from '../scripts/valuation';

const day = '2026-12-04', previousDay = '2026-12-03';
const morning = Date.parse('2026-12-04T04:00:00Z'); // noon Taipei
const afternoon = Date.parse('2026-12-04T09:00:00Z');
const open: TaiwanPeRow[] = [{ code: '1101', pe: 71.43, date: previousDay }, { code: '2330', pe: 28, date: previousDay }];
const data = [['1101', '24.70', '70.57'], ['2330', '1,420.0', '28.4']];
const dated = { date: '20261204', stat: 'OK', fields: ['證券代號', '收盤價', '本益比'], data, total: data.length };

function record(asOf: string): ValuationRecord {
  return { exchangePeTtm: 71.43, epsTtm: 0.35, epsAnnual: null, fiscalYear: null, asOf, source: 'TWSE' };
}

describe('dated TWSE valuation', () => {
  it('uses a Taipei weekday and no probe before regular market close', () => {
    expect(twseDatedReportDay(morning)).toBeNull();
    expect(twseDatedReportDay(Date.parse('2026-12-04T05:30:00Z'))).toBe(day);
    expect(twseDatedReportDay(Date.parse('2026-12-04T17:00:00Z'))).toBeNull(); // Saturday in Taipei
    expect(twseDatedReportUrl(day)).toContain('date=20261204');
  });

  it('accepts only the exact official dated response and rejects incomplete/duplicate tables', () => {
    expect(parseTwseDatedReport(dated, day)?.close.get('2330')).toEqual({ close: 1420, date: day });
    expect(parseTwseDatedReport({ ...dated, date: '20261203' }, day)).toBeNull();
    expect(parseTwseDatedReport({ ...dated, date: undefined }, day)).toBeNull();
    expect(parseTwseDatedReport({ ...dated, data: data.slice(1) }, day)).toBeNull();
    expect(parseTwseDatedReport({ ...dated, data: [data[0], data[0]] }, day)).toBeNull();
    expect(parseTwseDatedReport({ ...dated, stat: '查無資料', data: [] }, day)).toBeNull();
  });

  it('selects the official same-day P/E and matching close when the OpenAPI publication lags', async () => {
    const fetch = vi.fn(async () => dated);
    const chosen = await chooseTwsePe(open, {}, afternoon, 2, fetch);
    expect(fetch).toHaveBeenCalledExactlyOnceWith(day);
    expect(chosen).toMatchObject({ date: day, source: 'TWSE dated' });
    if (chosen.source !== 'TWSE dated') throw new Error('dated report was not selected');
    const items = buildTaiwanRecords({ exchange: 'TWSE', pe: chosen.pe, close: chosen.close,
      annual: new Map(), previous: {}, fallbackDate: day });
    expect(items['1101.TW']).toMatchObject({ asOf: day, exchangePeTtm: 70.57, epsTtm: 0.35 });
    expect(items['2330.TW']).toMatchObject({ asOf: day, exchangePeTtm: 28.4, epsTtm: 50 });
  });

  it('keeps the real prior day before publication, on insufficient tables, or if a later fetch regresses', async () => {
    const fetch = vi.fn(async () => ({ ...dated, data: data.slice(0, 1), total: 1 }));
    expect(await chooseTwsePe(open, {}, morning, 2, fetch)).toMatchObject({ date: previousDay, source: 'TWSE OpenAPI' });
    expect(fetch).not.toHaveBeenCalled();
    expect(await chooseTwsePe(open, {}, afternoon, 2, fetch)).toMatchObject({ date: previousDay, source: 'TWSE OpenAPI' });
    expect(fetch).toHaveBeenCalledExactlyOnceWith(day);
    fetch.mockClear();
    expect(await chooseTwsePe(open, { '1101.TW': record(day), '2330.TW': record(day) }, afternoon, 2, fetch))
      .toMatchObject({ date: day, source: 'retained' });
    expect(fetch).not.toHaveBeenCalled();
    expect(await chooseTwsePe(open.map(row => ({ ...row, date: null })), {}, afternoon, 2, fetch))
      .toMatchObject({ date: null, pe: [] }); // no request date substituted as asOf
  });

  it('ignores a stray newer prior record and keeps listed rows dated before the session', async () => {
    const fetch = vi.fn(async () => { throw new Error('not published'); });
    const suspended = { code: '9999', pe: 12, date: '2026-11-20' };
    const stray = { '1101.TW': record(previousDay), '2330.TW': record(previousDay), '9999.TW': record(day) };
    const chosen = await chooseTwsePe([...open, suspended], stray, morning, 2, fetch);
    expect(chosen).toMatchObject({ date: previousDay, source: 'TWSE OpenAPI' });
    expect(chosen.pe.map(row => row.code)).toEqual(['1101', '2330', '9999']);
  });

  it('makes no secondary request if the ordinary exchange feed is already complete and current', async () => {
    const fetch = vi.fn(async () => dated);
    const current = open.map(row => ({ ...row, date: day }));
    expect(await chooseTwsePe(current, {}, afternoon, 2, fetch)).toMatchObject({ date: day, source: 'TWSE OpenAPI', pe: current });
    expect(fetch).not.toHaveBeenCalled();
  });
});
