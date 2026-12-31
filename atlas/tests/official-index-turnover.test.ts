import { describe, expect, it, vi } from 'vitest';
import { officialDayTurnover } from '../src/ui/useOfficialIndexTurnover';
import { loadOfficialIndexTurnover, parseOfficialIndexTurnover } from '../src/report/officialIndexTurnover';

const when = '2026-12-30T15:35:00Z', day = '2026-12-30';
const row = { date: day, source: 'twse', officialClose: '39075.91', fetchedAt: when, shares: 7072029402, turnoverTwd: 475018850192 };
const doc = {
  version: 1, unit: 'TWD', shareUnit: 'shares', symbol: '^TWII', firstCheckedSession: day, generatedAt: when, asOf: day,
  rows: [row], pending: {}, source: { provider: '臺灣證券交易所', publisher: '金融監督管理委員會證券期貨局', dataset: '每日市場成交資訊',
    datasetUrl: 'https://data.gov.tw/dataset/11672', license: '政府資料開放授權條款第1版', licenseUrl: 'https://data.gov.tw/license', notice: '政府開放資料' },
};
describe('licensed index turnover reader', () => {
  it('keeps TWD and shares separate, including the indexed data origin', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(doc)));
    expect((await loadOfficialIndexTurnover('^TWII', undefined, fetcher))?.rows).toEqual([row]);
    expect(fetcher.mock.calls[0][0]).toMatch(/index-turnover\/twse\.json$/);
    expect(parseOfficialIndexTurnover(doc, '^TWOII')).toBeNull();
  });
  it('rejects wrong units, duplicate days, bad dates, zero, unsafe integers and null rather than using bar volume', () => {
    for (const data of [{ ...doc, unit: 'shares' }, { ...doc, rows: [row, row] }, { ...doc, asOf: '2026-02-30' },
      { ...doc, rows: [{ ...row, shares: 0 }] }, { ...doc, rows: [{ ...row, turnoverTwd: Number.MAX_SAFE_INTEGER + 1 }] },
      { ...doc, rows: [{ ...row, turnoverTwd: null, volume: 5 }] }]) {
      expect(parseOfficialIndexTurnover(data, '^TWII')).toBeNull();
    }
    expect(parseOfficialIndexTurnover({ ...doc, asOf: null, rows: [], pending: { [day]: 'close-mismatch' } }, '^TWII')?.rows).toEqual([]);
  });
});

describe('the last official full day', () => {
  const sessions = ['2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-04', '2027-01-05', '2027-01-06', '2027-01-07'];
  const calendar = { recentSessions: (_market: string, day: string, count: number) => sessions.filter(d => d <= day).slice(-count) };
  const read = (rows: [string, number][], today: string, known = calendar) => officialDayTurnover(parseOfficialIndexTurnover({ ...doc,
    asOf: rows.at(-1)![0], generatedAt: '2027-01-07T15:41:00Z', rows: rows.map(([date, turnoverTwd]) => ({ ...row, date, turnoverTwd, fetchedAt: '2027-01-07T15:41:00Z' })) }, '^TWII'), today, known as never);
  it('stays after midnight and over a holiday, with the trading day right before it', () => {
    const rows: [string, number][] = [['2026-12-30', 475e9], ['2026-12-31', 550e9]];
    for (const today of ['2027-01-01', '2027-01-03', '2027-01-04'])
      expect(read(rows, today)).toMatchObject({ date: '2026-12-31', amount: 550e9, previous: { date: '2026-12-30', amount: 475e9 } });
    expect(read(rows, '2027-01-07')).toBeNull();
    expect(read(rows, '2026-12-30')).toBeNull();
  });
  it('gives no comparison when the day before is missing or the calendar is unknown', () => {
    expect(read([['2026-12-29', 475e9], ['2026-12-31', 550e9]], '2027-01-01')).toMatchObject({ amount: 550e9, previous: null });
    expect(read([['2026-12-30', 475e9], ['2026-12-31', 550e9]], '2027-01-01', { recentSessions: () => [] })).toMatchObject({ previous: null });
  });
});
