import { expect, it, vi, afterEach } from 'vitest';
import { marketCalendar } from '../src/market-data/MarketCalendar';
import { overseasIndexObservation as stamp } from '../src/pages/overseasIndexObservation';
import type { IndexObservation } from '../src/market-data/foreignIndex';
const unix = (iso: string) => Date.parse(iso) / 1000;
const friday = unix('2026-12-11T21:00:00Z');
const sunday = unix('2026-12-13T07:12:28Z');
const data = (symbol: string, asOf: number, retrievedAt: number, indexObservation?: IndexObservation) => ({
  symbol, retrievedAt, bars: [], quote: { symbol, asOf, price: 100, change: 1, changePercent: 1, indexObservation },
});
afterEach(() => { vi.restoreAllMocks(); });
it('shows Friday’s US close on Sunday; only attributes a regular-hours update to its actual print', () => {
  vi.spyOn(marketCalendar, 'session').mockReturnValue({ open: friday - 23400, close: friday, earlyClose: false });
  expect(stamp('^GSPC', null, data('^GSPC', friday, sunday), sunday)).toBe('收盤 12/11（來源：報價 12/12 05:00 台北）');
  expect(stamp('^GSPC', null, data('^GSPC', friday - 1800, friday - 900), friday - 900)).toBe('更新於 12/12 04:30 台北 · 報價落後約 15 分鐘');
  expect(stamp('^GSPC', null, data('^GSPC', sunday + 60, sunday), sunday)).toBe('報價時間未確認');
});
it('uses the foreign exchange date and never treats the opening bucket or report date as a print', () => {
  const print = unix('2026-12-11T05:30:00Z');
  const regular = { start: print - 4 * 3600, end: print + 3600 };
  expect(stamp('^N225', null, data('^N225', print, print + 20, { asOf: print, regular }), print + 20))
    .toBe('更新於 12/11 13:30 台北');
  expect(stamp('^KS11', null, data('^KS11', print, sunday, { asOf: print }), sunday)).toBe('報價 12/11 13:30 台北');
  expect(stamp('^AXJO', null, data('^AXJO', unix('2026-12-10T23:00:00Z'), sunday), sunday)).toBe('日 K 資料日 2026/12/11');
  expect(stamp('^FTSE', '2026-12-10')).toBe('收盤 12/10（來源：日報）');
});
