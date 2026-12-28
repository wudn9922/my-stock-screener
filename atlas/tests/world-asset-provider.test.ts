import { describe, expect, it, vi } from 'vitest';
import { researchFixtureBody } from '../e2e-site/research-fixtures';
import * as integrity from '../src/market-data/KlineIntegrity';
import { WorldAssetProvider, worldQuoteStamp } from '../src/market-data/WorldAssetProvider';
import { createScreenerMarketProvider } from '../src/market-data/createScreenerMarketProvider';
import { WORLD_ASSETS } from '../src/market-data/worldAssets';
import { researchDrawingSymbol } from '../src/report/researchCandles';
import { isCanonicalSymbol } from '../src/market-data/MarketDataProvider';
import { displayTicker, formatMarketVolume } from '../src/ui/format';
import { cellLabelFit } from '../src/pages/treemap';
import { industryName, US_INDUSTRY_ZH } from '../src/pages/industryNames';
import { marketProxyAccess, staticTokenSource } from '../src/market-data/marketProxyAccess';

// These suites exercise a signed-in session; tests/market-proxy-access.test.ts covers the signed-out gate.
marketProxyAccess.useTokenSource(staticTokenSource('test-token'));

function fetcher(change?: (path: string, payload: Record<string, unknown>) => void) {
  return vi.fn<typeof fetch>(async input => {
    const path = String(input).split('/research/')[1];
    if (!path) throw new Error(`Unexpected provider request: ${input}`);
    const payload = JSON.parse(researchFixtureBody(path).toString());
    change?.(path, payload);
    return Response.json(payload);
  });
}
describe('read-only world asset workbench provider', () => {
  it('counts only known USD/CNY sessions through a long market holiday', () => {
    const yuan = { asOf: '2027-02-04', status: 'ok' as const, marketLateAt: '2027-02-17T08:00:00+00:00' };
    expect(worldQuoteStamp('FX-USDCNY', yuan, Date.parse('2027-02-15T12:00Z')))
      .toBe('資料日 2027-02-04 · 日線快照');
    expect(worldQuoteStamp('FX-USDCNY', yuan, Date.parse('2027-02-17T08:00Z')))
      .toBe('資料日 2027-02-04 · 日線資料落後');
  });

  it('never draws a close-only USD/CNY price as the market candle in an old bookmark', async () => {
    const yuan = WORLD_ASSETS.find(asset => asset.id === 'usdcny')!;
    // The real archived Yahoo 10/22 observation is flat with zero volume.
    const provider = new WorldAssetProvider('/report/', fetcher());
    await expect(provider.getBars(yuan.symbol, '1D')).rejects.toThrow('ECB 每日參考價折線');
  });

  it('preserves every old drawing identity, source identity and human label without collisions', () => {
    expect(new Set(WORLD_ASSETS.map(asset => asset.symbol)).size).toBe(12);
    for (const asset of WORLD_ASSETS) {
      expect(asset.symbol).toBe(researchDrawingSymbol(`world:${asset.sourceSymbol}`));
      expect(isCanonicalSymbol(asset.symbol)).toBe(true);
      expect(displayTicker(asset.symbol)).toBe(asset.ticker);
    }
    expect(formatMarketVolume(1234, WORLD_ASSETS[0]!.symbol)).toBe('1,234 口');
    expect(formatMarketVolume(0.125, WORLD_ASSETS[6]!.symbol)).toBe('0.125 BTC');
  });
  it('serves all real-shaped asset fixtures, matching daily quotes and aggregating weekly/monthly volume', async () => {
    // Use the last actual OHLC session for USD/CNY in this positive-path
    // fixture. The two newer single-price days are tested separately above.
    const yuanRows = JSON.parse(researchFixtureBody('candles/usdcny.json').toString()).bars as [string, number, number, number, number, number | null][];
    const lastRange = yuanRows.filter(row => row[2] > row[3]).at(-1)!;
    const provider = new WorldAssetProvider('/report/', fetcher((path, raw) => {
      if (path === 'world-assets.json') {
        const series = raw.series as Record<string, Record<string, unknown>>;
        Object.assign(series.usdcny!, { asOf: lastRange[0], latest: lastRange[4] });
      } else if (path === 'candles/usdcny.json') raw.bars = yuanRows.filter(row => row[0] <= lastRange[0]);
    }));
    for (const asset of WORLD_ASSETS) {
      const daily = await provider.getBars(asset.symbol, '1D');
      expect(daily.bars.length).toBeGreaterThan(2);
      expect(daily.quote!.symbol).toBe(asset.symbol);
      expect(daily.quote!.price).toBe(daily.bars.at(-1)!.close);
      for (const tf of ['1W', '1M'] as const) {
        const result = await provider.getBars(asset.symbol, tf);
        expect(result.bars.at(-1)!.close).toBe(daily.bars.at(-1)!.close);
        expect(result.bars.reduce((sum, bar) => sum + bar.volume, 0)).toBeCloseTo(daily.bars.reduce((sum, bar) => sum + bar.volume, 0), 4);
      }
    }
    await expect(provider.getBars(WORLD_ASSETS[0]!.symbol, '1H')).rejects.toThrow('只提供');
  });
  it.each(['2026-10-24T06:10:24Z', null, '2026-10-24'])('keeps carry-forward state and real retrieval time separate from its bar (%s)', async (fetchedAt) => {
    const provider = new WorldAssetProvider('/report/', fetcher((path, raw) => {
      if (path !== 'world-assets.json') return;
      const series = raw.series as Record<string, Record<string, unknown>>;
      Object.assign(series.usdjpy!, { status: 'stale', fetchedAt });
    }));
    const yen = WORLD_ASSETS.find(asset => asset.id === 'usdjpy')!;
    const result = await provider.getBars(yen.symbol, '1D');
    const expected = fetchedAt?.includes('T') ? Date.parse(fetchedAt) / 1000 : undefined;
    expect(result.quote?.researchSession).toEqual({ asOf: '2026-10-22', status: 'stale' });
    expect(worldQuoteStamp(yen.sourceSymbol, result.quote?.researchSession)).toBe('資料日 2026-10-22 · 沿用有效報價');
    expect(result.sourceStale).toBe(true);
    expect(result.source).toContain('沿用有效報價');
    expect(result.asOf).toBe(expected);
    expect(result.quote?.retrievedAt).toBe(expected);
    expect(result.latestBarAt).toBe(result.bars.at(-1)?.time);
    expect(result.quote?.asOf).toBe(result.latestBarAt);
    expect(result.asOf).not.toBe(result.latestBarAt);
  });
  it('keeps the pending-close reason after the due date, aging only past the allowed trading-day delay', async () => {
    const pendingClose = { date: '2026-10-23', dueAt: '2026-10-24T08:00:00Z', lateAt: '2026-10-27T08:00:00Z' };
    const provider = new WorldAssetProvider('/report/', fetcher((path, raw) => {
      if (path !== 'world-assets.json') return;
      const series = raw.series as Record<string, Record<string, unknown>>;
      Object.assign(series.usdjpy!, { status: 'ok', pendingClose });
    }));
    const yen = WORLD_ASSETS.find(asset => asset.id === 'usdjpy')!;
    const before = Date.parse('2026-10-24T07:59:59Z');
    const cutoff = Date.parse(pendingClose.dueAt);
    try {
      vi.setSystemTime(before);
      const pending = await provider.getBars(yen.symbol, '1D');
      expect(pending.sourceStale).toBe(false);
      expect(pending.quote?.researchSession).toEqual({ asOf: '2026-10-22', status: 'ok', pendingClose });
      expect(worldQuoteStamp(yen.sourceSymbol, pending.quote?.researchSession, before))
        .toBe('資料日 2026-10-22 · 來源尚未提供 2026-10-23 收盤價');
      vi.setSystemTime(cutoff);
      expect((await provider.getBars(yen.symbol, '1D')).sourceStale).toBe(false);
      expect(worldQuoteStamp(yen.sourceSymbol, pending.quote?.researchSession, cutoff))
        .toBe('資料日 2026-10-22 · 來源尚未提供 2026-10-23 收盤價');
      vi.setSystemTime(Date.parse(pendingClose.lateAt));
      expect((await provider.getBars(yen.symbol, '1D')).sourceStale).toBe(true);
      expect(worldQuoteStamp(yen.sourceSymbol, pending.quote?.researchSession))
        .toBe('資料日 2026-10-22 · 來源尚未提供 2026-10-23 收盤價 · 日線資料落後');
      // Legacy snapshots have dueAt only; the first due session was never a failure.
      const legacy = { asOf: '2026-10-22', status: 'ok' as const, pendingClose: { date: pendingClose.date, dueAt: pendingClose.dueAt } };
      expect(worldQuoteStamp(yen.sourceSymbol, legacy, cutoff)).toBe('資料日 2026-10-22 · 來源尚未提供 2026-10-23 收盤價');
    } finally {
      vi.useRealTimers();
    }
  });
  it('re-evaluates BTC freshness using completed UTC sessions, not a cached label or a fetched-at date', () => {
    const session = { asOf: '2026-12-09', status: 'ok' as const };
    expect(worldQuoteStamp('CRYPTO-BTCUSDT', session, Date.parse('2026-12-10T23:59Z'))).toBe('資料日 2026-12-09 UTC · 日線快照');
    expect(worldQuoteStamp('CRYPTO-BTCUSDT', session, Date.parse('2026-12-11T00:00Z'))).toBe('資料日 2026-12-09 UTC · 已落後 1 根 UTC 日 K，非即時報價');
    expect(worldQuoteStamp('FX-EURUSD', undefined)).toBe('資料日不詳');
  });
  it('routes recognized assets directly and never falls back to live stocks when published data is missing', async () => {
    const request = vi.fn<typeof fetch>(async () => new Response('', { status: 404 }));
    const provider = createScreenerMarketProvider({ cache: false, reportBase: '/report/', fetcher: request });
    await expect(provider.getBars(WORLD_ASSETS[0]!.symbol, '1D')).rejects.toThrow('清單');
    expect(request).toHaveBeenCalledTimes(1);
    expect(String(request.mock.calls[0]![0])).toBe('/report/research/world-assets.json');
  });
  it('does not load another edition of a supplied manifest when the requested entry was absent', async () => {
    const request = fetcher();
    const provider = new WorldAssetProvider('/report/', request);
    await expect(provider.load(WORLD_ASSETS[0]!.symbol, undefined, null)).rejects.toThrow('尚未取得');
    const btc = await provider.load(WORLD_ASSETS[6]!.symbol, undefined, null);
    expect(btc.asset.providerSymbol).toBe('BTCUSDT');
    expect(btc.bars.at(-1)?.close).toBe(btc.asset.latest);
    expect(request).not.toHaveBeenCalled();
  });
  it('requires the last usable candle, not just the raw file, to match the published day even when consecutive closes are equal', async () => {
    const fixture = JSON.parse(researchFixtureBody('world-assets.json').toString()).series.wti;
    const lastTime = Date.parse(fixture.asOf + 'T12:00:00Z') / 1000;
    const original = integrity.usableBars;
    const quarantine = vi.spyOn(integrity, 'usableBars').mockImplementation((...args) =>
      original(...args).filter(bar => bar.time !== lastTime));
    try {
      const request = fetcher((path, raw) => {
        if (path !== 'candles/wti.json') return;
        const bars = raw.bars as [string, number, number, number, number, number | null][];
        bars[bars.length - 2] = ['2026-10-21', fixture.latest, fixture.latest, fixture.latest, fixture.latest, null];
      });
      await expect(new WorldAssetProvider('/report/', request).load(WORLD_ASSETS[0]!.symbol))
        .rejects.toThrow('K線與報價快照');
    } finally { quarantine.mockRestore(); }
  });
  it('uses the same configured report root as the existing world page', async () => {
    vi.stubEnv('VITE_REPORT_URL', 'https://reports.example/v2/latest.json');
    try {
      const request = fetcher();
      const provider = createScreenerMarketProvider({ cache: false, fetcher: request });
      await provider.getBars(WORLD_ASSETS[0]!.symbol, '1D');
      expect(request.mock.calls.map(([url]) => String(url))).toEqual([
        'https://reports.example/v2/research/world-assets.json', 'https://reports.example/v2/research/candles/wti.json',
      ]);
    } finally { vi.unstubAllEnvs(); }
  });
  it('validates ranges, normalizes quote identity and refetches source files for explicit refresh', async () => {
    const request = fetcher();
    const provider = new WorldAssetProvider('/report/', request);
    const symbol = WORLD_ASSETS[0]!.symbol;
    await expect(provider.getBars(symbol, '1D', { from: NaN })).rejects.toThrow('finite');
    expect(request).not.toHaveBeenCalled();
    expect((await provider.getQuote(symbol.toLowerCase())).symbol).toBe(symbol);
    await provider.refreshBars(symbol, '1D');
    expect(request).toHaveBeenCalledTimes(4);
    expect(request.mock.calls.every(([, init]) => init?.cache === 'no-cache')).toBe(true);
  });
  it('can draw a single source bar without inventing the missing daily change', async () => {
    const provider = new WorldAssetProvider('/report/', fetcher((path, raw) => {
      if (path.startsWith('candles/')) raw.bars = (raw.bars as unknown[]).slice(-1);
    }));
    const result = await provider.getBars(WORLD_ASSETS[0]!.symbol, '1D');
    expect(result.bars).toHaveLength(1);
    expect(result.quote).toBeUndefined();
    await expect(provider.getQuote(WORLD_ASSETS[0]!.symbol)).rejects.toThrow('前一日');
  });
  it.each(['wrong-pair', 'wrong-symbol', 'mismatch'])('rejects %s rather than showing another instrument or an inconsistent snapshot', async mode => {
    const provider = new WorldAssetProvider('/report/', fetcher((path, raw) => {
      if (path !== 'world-assets.json') return;
      const series = raw.series as Record<string, Record<string, unknown>>;
      if (mode === 'wrong-pair') series.btcusdt!.quoteCurrency = 'USD';
      if (mode === 'wrong-symbol') series.btcusdt!.symbol = 'CMD-GOLD';
      if (mode === 'mismatch') series.btcusdt!.latest = 1;
    }));
    await expect(provider.getBars(WORLD_ASSETS[6]!.symbol, '1D')).rejects.toThrow();
  });
});
describe('Chinese heatmap labels', () => {
  it('covers the current 152 Nasdaq industry names without changing Taiwan or unknown source names', () => {
    expect(Object.keys(US_INDUSTRY_ZH)).toHaveLength(152);
    expect(Object.values(US_INDUSTRY_ZH).every(name => /[\u3400-\u9fff]/.test(name))).toBe(true);
    expect(industryName('Semiconductors', 'US')).toBe('半導體');
    expect(industryName('Semiconductors', 'TW')).toBe('Semiconductors');
    expect(industryName('New source industry', 'US')).toBe('New source industry');
  });
  it('uses a readable abbreviation in tight cells and leaves only physically unreadable cells unlabeled', () => {
    const fit = cellLabelFit('很長很長的生物科技產業分類', 42, 30, 14);
    expect(fit.fit).not.toBe('none');
    expect(fit.text).toMatch(/…$/);
    expect(fit.fontSize).toBeGreaterThanOrEqual(10);
    expect(cellLabelFit('半導體', 8, 8, 14).fit).toBe('none');
    expect(cellLabelFit('半導體', 100, 80, 14).text).toBe('半導體');
  });
});
