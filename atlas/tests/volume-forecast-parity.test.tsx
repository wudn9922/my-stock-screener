import { readFileSync, writeFileSync } from 'node:fs';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { MarketCalendarStore, type CalendarSession } from '../src/market-data/MarketCalendar';
import { STANDARD_SLOTS } from '../src/market-data/MarketSpecialDayCalendar';
import { forecastVolume, type VolumeEvidence } from '../src/market-data/VolumeEstimator';
import { StockVolumeForecastPanel } from '../src/ui/StockVolumeForecast';

// Shared with tests/test_volume_forecast.py: breakout alerts port this estimator to Python. After an intended
// change here, run this file once with UPDATE_VOLUME_PARITY=1 and bring breakout_alert/volume_forecast.py in line.
const path = new URL('../../tests/fixtures/volume-forecast/parity.json', import.meta.url);
type Market = 'US' | 'TW';
interface Case {
  name: string; market: Market; day: string; now: number; completedSlots: number;
  historyFrom?: string; missing?: [string, number][]; untrusted?: string[]; divide?: number; divideToday?: number;
  dailyTotals?: Record<string, number>; symbol?: string; expected?: unknown;
}
const text = readFileSync(path, 'utf8');
const fixture = JSON.parse(text) as {
  calendars: Record<Market, { validFrom: string; validTo: string; sessions: Record<string, CalendarSession> }>;
  volumes: Record<Market, Record<string, number[]>>; cases: Case[];
};
const symbols = { US: 'AAPL', TW: '2330.TW' };

async function evaluate(c: Case) {
  const { market, day, now } = c, symbol = c.symbol ?? symbols[market], { US, TW } = fixture.calendars;
  const calendar = new MarketCalendarStore({ url: 'https://fixture.test/calendar', fetcher: async () => Response.json({
    version: 1, generatedAt: '2026-12-24T00:00:00Z', validFrom: fixture.calendars[market].validFrom, validTo: fixture.calendars[market].validTo,
    markets: { US: { timezone: 'America/New_York', sessions: US.sessions }, TW: { timezone: 'Asia/Taipei', sessions: TW.sessions } },
  }) });
  await calendar.ensure(now * 1000);
  const missing = new Set((c.missing ?? []).map(([date, slot]) => date + '|' + slot));
  const open = fixture.calendars[market].sessions[day]!.open, completedThrough = open + c.completedSlots * 300;
  const bars = Object.entries(fixture.volumes[market]).filter(([date]) => date >= (c.historyFrom ?? '') && date <= day)
    .flatMap(([date, volumes]) => volumes.map((volume, slot) => ({
      time: fixture.calendars[market].sessions[date]!.open + slot * 300,
      volume: missing.has(date + '|' + slot) ? null : Math.floor(volume / (c.divide ?? (date === day ? c.divideToday : 1) ?? 1)),
    })));
  const evidence: VolumeEvidence = { symbol, market, source: market === 'TW' ? 'fugle-regular-lots' : 'yahoo-us-rth',
    asOf: now, completedThrough, bars, dailyTotals: c.dailyTotals, untrustedDates: c.untrusted };
  const f = forecastVolume({ symbol, day, now, evidence, calendar });
  const summary = /forecast-summary">([^<]*)</.exec(renderToStaticMarkup(<StockVolumeForecastPanel symbol={symbol} forecast={f} />))![1];
  return {
    status: f.status, ...(f.dailyCalibration && {dailyCalibration:f.dailyCalibration}), ...(f.closeVolumeBasis && {closeVolumeBasis: f.closeVolumeBasis}), specialReason: f.status === 'special_day_skipped' ? f.statusReason : null, timeKey: f.timeKey, delayMinutes: f.delayMinutes,
    currentCumVolume: f.currentCumVolume, estimatedFullDayVolume: f.estimatedFullDayVolume, refDate: f.refDate,
    refFullDayVolume: f.refFullDayVolume, isRefDateRolledBack: f.isRefDateRolledBack, vsRefChangePct: f.vsRefChangePct,
    rvol20SameTime: f.rvol20SameTime, historicalProgressF: f.historicalProgressF, validHistoryDays: f.validHistoryDays, headline: summary,
  };
}

describe('volume forecast parity with breakout alerts', () => {
  if (process.env.UPDATE_VOLUME_PARITY) {
    it('writes the expected values from this implementation', async () => {
      const lines = [];
      for (const input of fixture.cases) lines.push(JSON.stringify({ ...input, expected: await evaluate(input) }));
      const at = text.indexOf('"cases": [');
      expect(at).toBeGreaterThan(0);
      writeFileSync(path, text.slice(0, at) + '"cases": [\n' + lines.join(',\n') + '\n]\n}\n');
    });
    return;
  }
  it.each(fixture.cases.map(c => [c.name, c] as const))('%s', async (_name, c) => {
    expect(STANDARD_SLOTS[c.market]).toBe(c.market === 'US' ? 78 : 54);
    expect(await evaluate(c)).toEqual(c.expected);
  });
});
