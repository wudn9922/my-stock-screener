import { describe, expect, it, vi, afterEach } from 'vitest';
import { parseMexcCatalog } from '../src/holdings/mexcCatalog';
import { holdingChartTarget, mexcChartTarget, targetLabel } from '../src/holdings/chartTarget';

const now = Date.parse('2026-12-19T01:00:00Z');
const report = (rows: unknown[], asOf = '2026-12-19') => ({ version: 1, asOf, rows });
const alks = { market: 'futures', pair: 'ALKSSTOCK_USDT', symbol: 'ALKS' };

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('publication-backed MEXC equity routes', () => {
  it('uses only exact market/pair IDs, never guesses and preserves manual benchmark labels', () => {
    const catalog = parseMexcCatalog(report([alks, { market: 'spot', pair: 'NEWON/USDT', symbol: 'NEW' },
      { market: 'futures', pair: 'IWM_USDT', symbol: 'IWV' },
      { market: 'futures', pair: 'PCVXSTOCK_USDT', symbol: null }]), now);
    expect(catalog).not.toBeNull();
    expect(mexcChartTarget('futures', alks.pair)).toEqual({ kind: 'mexc', market: 'futures', pair: alks.pair });
    expect(mexcChartTarget('futures', alks.pair, catalog)).toEqual({ kind: 'chart', symbol: 'ALKS' });
    expect(mexcChartTarget('spot', 'ALKSSTOCK/USDT', catalog)?.kind).toBe('mexc');
    expect(mexcChartTarget('futures', 'BB_USDT', catalog)?.kind).toBe('mexc');
    expect(mexcChartTarget('futures', 'ARGXSTOCK_USDT', catalog)?.kind).toBe('mexc');
    expect(mexcChartTarget('futures', 'PCVXSTOCK_USDT', catalog)).toBeNull();
    expect(mexcChartTarget('futures', 'IWM_USDT', catalog)).toEqual({ kind: 'chart', symbol: '^RUT' });
    expect(holdingChartTarget({ market: 'CRYPTO', symbol: 'NEWON/USDT' }, 'mexc', catalog))
      .toEqual({ kind: 'chart', symbol: 'NEW' });
    expect(holdingChartTarget({ market: 'CRYPTO', symbol: 'NEWON/USDT' }, undefined, catalog)).toBeNull();
  });

  it('routes only the verified Anthropic futures ID; explains crypto vs unknown without claiming a listing', () => {
    expect(mexcChartTarget('futures', 'ANTHROPIC_USDT')).toEqual({ kind: 'chart', symbol: 'ANT' });
    expect(mexcChartTarget('futures', 'ANT_USDT')?.kind).toBe('mexc');
    expect(mexcChartTarget('spot', 'ANTHROPIC/USDT')?.kind).toBe('mexc');
    expect(targetLabel(mexcChartTarget('futures', 'ETH_USDT'))).toBe('開啟 MEXC 圖表（此合約沒有上市股票）');
    expect(targetLabel(mexcChartTarget('futures', 'ARGXSTOCK_USDT'))).toBe('開啟 MEXC 圖表（尚無可確認的上市股票對照）');
  });

  it('keeps only the exchange chart for an unchanged active contract that lost its verified underlying', () => {
    const pair = 'ANTHROPIC_USDT';
    const c = parseMexcCatalog(report([{market:'futures',pair,symbol:null,exchangeOnly:true}]),now);
    expect(mexcChartTarget('futures',pair,c)).toEqual({kind:'mexc',market:'futures',pair});
    const old = parseMexcCatalog(report([{market:'futures',pair,symbol:null}]),now);
    expect(mexcChartTarget('futures',pair,old)).toBeNull();
    expect(parseMexcCatalog(report([{market:'futures',pair,symbol:'ANT',exchangeOnly:true}]),now)).toBeNull();
  });

  it('rejects duplicate, noncanonical or externally controlled routes and a future date', () => {
    const cases = [
      report([alks, { ...alks, symbol: 'OTHER' }]),
      report([{ ...alks, symbol: 'https://example.com' }]),
      report([{ ...alks, symbol: 'ALKS\n' }]),
      report([{ ...alks, pair: 'ALKSSTOCK/USDT' }]),
      report([alks], '2026-12-20'), report([alks], '2026-11-31'),
    ];
    for (const invalid of cases) expect(parseMexcCatalog(invalid, now)).toBeNull();
  });

  it('debounces requests, retains the last valid mapping on outage and rejects older snapshots', async () => {
    vi.resetModules();
    vi.useFakeTimers();
    vi.setSystemTime(now);
    const offline = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(report([alks])), { status: 200 }))
      .mockResolvedValueOnce(new Response('', { status: 503 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(report([{ ...alks, symbol: null }], '2026-12-18')), { status: 200 }));
    vi.stubGlobal('fetch', offline);
    const { refreshMexcCatalog } = await import('../src/holdings/mexcCatalog');
    const [one, two] = await Promise.all([refreshMexcCatalog(), refreshMexcCatalog()]);
    expect(two).toBe(one);
    expect(one?.byPair.futures.get(alks.pair)).toBe('ALKS');
    expect(offline).toHaveBeenCalledTimes(1);
    expect(offline).toHaveBeenCalledWith(expect.any(URL), expect.objectContaining({ credentials: 'omit' }));
    expect(await refreshMexcCatalog()).toBe(one);
    vi.setSystemTime(now + 5 * 60_000);
    expect(await refreshMexcCatalog()).toBe(one);
    vi.setSystemTime(now + 10 * 60_000);
    expect(await refreshMexcCatalog()).toBe(one);
    expect(offline).toHaveBeenCalledTimes(3);
  });
});
