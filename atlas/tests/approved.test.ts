import { stockDisplayName } from '../src/ui/format';
import { matchTaiwanEnglishNames } from '../src/market-data/taiwanAdrs';
import { backupAvailability } from '../src/watchlists/backupDomains';
import { matchIpos } from "../src/ipo/ipoWatch";
import { INITIAL_IPOS } from "../src/ipo/initial";
import { it, expect } from 'vitest';
import { REL_HEAT_CAP, heat } from '../src/pages/themesView';
import { taiwanAdrs } from '../src/market-data/taiwanAdrs';
import { parseBackup } from '../src/watchlists/backup';
import { sitePreferences } from '../src/app/sitePreferences';
import { orderRows } from '../src/ui/MarketColumns';

it('uses a separate relative cap per period', () => {
  expect(REL_HEAT_CAP).toEqual({ d1: 2, w1: 4, m1: 8, m3: 14, m6: 20, ytd: 28 });
  expect(heat(2, 'd1', 'rel').mix).toBeGreaterThan(heat(2, 'd1').mix);
});
it('links four Taiwan issuers to their US ADR', () => {
  expect(taiwanAdrs.map((a) => [a.symbol, a.name, a.ticker])).toEqual([
    ['TSM', '台積電', '2330'],
    ['UMC', '聯電', '2303'],
    ['ASX', '日月光投控', '3711'],
    ['CHT', '中華電', '2412'],
  ]);
});
it('remembers ten unique opens in most recent order and clears them', () => {
  for (let i = 0; i < 12; i++) sitePreferences.addRecent({ symbol: 'A' + i, name: 'Stock' });
  sitePreferences.addRecent({ symbol: 'A5', name: 'Stock' });
  expect(sitePreferences.get().recent).toHaveLength(10);
  expect(sitePreferences.get().recent[0].symbol).toBe('A5');
  sitePreferences.clearRecent();
  expect(sitePreferences.get().recent).toEqual([]);
});
it('accepts list-only v1 and validates v2 before restore', () => {
  const v1 = { version: 1, lists: [] };
  expect(parseBackup(JSON.stringify(v1))).toEqual(v1);
  const v2 = {
    ...v1,
    version: 2,
    groups: [],
    favorites: ['TSM'],
    stocks: [
      { id: 1, ticker: 'TSM', group_id: 'ungrouped', ma1: 20, ma2: 0, ma3: 0, ma4: 0, timeframe_mas: { '1W': [5] } },
    ],
  };
  expect(parseBackup(JSON.stringify(v2))).toEqual(v2);
  expect(() => parseBackup(JSON.stringify({ ...v2, stocks: [{ ...v2.stocks[0], group_id: 'custom_4' }] }))).toThrow();
});
it('sorts full results with missing observations last', () => {
  const rows = [
    { symbol: 'A', x: null },
    { symbol: 'B', x: 1 },
    { symbol: 'C', x: 5 },
  ];
  expect(orderRows(rows, { key: 'ratio', asc: false }, (r) => r.x).map((r) => r.symbol)).toEqual(['C', 'B', 'A']);
});

it('orders blank search by latest IPO evidence with acquisition units last',()=>{
 const entries=['Late','Early','Unit'].map((id,index)=>({...INITIAL_IPOS[0],id,name:id==='Unit'?'Acme Acquisition':id,symbol:id==='Unit'?'ACMEU':id,listingDate:index===0?'2026-12-12':null,filedDate:['2026-10-01','2026-11-10','2026-12-13'][index]}));
 expect(matchIpos(entries,'').map(row=>row.id)).toEqual(['Late','Early','Unit']);
});

it('discovers only verified English alias rows and strips stock-directory suffixes in display', () => {
  expect(matchTaiwanEnglishNames('tsm')).toEqual([]);
  expect(matchTaiwanEnglishNames('tsmc').map(row => row.ticker)).toEqual(['2330']);
  expect(matchTaiwanEnglishNames('Hon Hai').map(row => row.ticker)).toEqual(['2317']);
  expect(matchTaiwanEnglishNames('MediaTek').map(row => row.ticker)).toEqual(['2454']);
  expect(matchTaiwanEnglishNames('UMC').map(row => row.ticker)).toEqual(['2303']);
  expect(matchTaiwanEnglishNames('ASE').map(row => row.ticker)).toEqual(['3711']);
  expect(matchTaiwanEnglishNames('ASE999')).toEqual([]);
  expect(stockDisplayName('SCHW','Charles Schwab Corporation (The)')).toBe('Charles Schwab Corporation');
  expect(stockDisplayName('MRK','Merck & Company, Inc. Common Stock (new)')).toBe('Merck & Company, Inc.');
  expect(stockDisplayName('BRK-B','Berkshire Hathaway Class B')).toBe('Berkshire Hathaway Class B');
  expect(stockDisplayName('2330.TW','台積電 (The)')).toBe('台積電 (The)');
});
it('enables export from any actual backup domain and never mistakes unknown for empty', () => {
  expect(backupAvailability([0,8,0,0])).toBe('available');
  expect(backupAvailability([0,0,1,0])).toBe('available');
  expect(backupAvailability([0,0,0,1])).toBe('available');
  expect(backupAvailability([0,0,0,0])).toBe('empty');
  expect(backupAvailability([0,undefined,0,0])).toBe('unknown');
});
