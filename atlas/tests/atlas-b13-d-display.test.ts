import { describe, expect, it } from 'vitest';
import { watchlistSparkTone } from '../src/ui/WatchlistSessionSpark';
import { monitorSessionLabel } from '../src/ui/MonitorSignals';
import { formatSignalPercent, sharedZeroPending, signalSampleSufficient } from '../src/ui/signalOutcomesDisplay';

describe('Batch 13D presentation policies', () => {
  it('uses row colour only for a verified intraday line', () => {
    expect(watchlistSparkTone(-4.1, 40)).toBe('down');
    expect(watchlistSparkTone(1.46, -10)).toBe('up');
    expect(watchlistSparkTone(0, 10)).toBe('flat');
    expect(watchlistSparkTone(null, 10)).toBe('up');
  });
  it('uses the displayed six-month trend when an intraday line is unavailable', () => {
    expect(watchlistSparkTone(9.8, -30, false)).toBe('down');
    expect(watchlistSparkTone(-5, 10, false)).toBe('up');
    expect(watchlistSparkTone(9.8, null, false)).toBe('flat');
  });
  it('keeps signal dates separate from an update time', () => {
    expect(monitorSessionLabel({ TW: '2026-12-14', US: '2026-12-14' })).toBe('台股 12/14、美股 12/14');
    expect(monitorSessionLabel({})).toBe('');
  });
  it('uses the sample floor and established upstream exclusions, not a truthiness check', () => {
    expect(signalSampleSufficient({ mature: 11, insufficient: false }, 20)).toBe(false);
    expect(signalSampleSufficient({ mature: 20, insufficient: true }, 20)).toBe(false);
    expect(signalSampleSufficient({ mature: 20, insufficient: false }, 20)).toBe(true);
    expect(signalSampleSufficient(undefined, 20)).toBe(false);
    expect(formatSignalPercent(52.48)).toBe('52.5%');
    expect(formatSignalPercent(-14.47)).toBe('-14.5%');
    expect(formatSignalPercent(null)).toBe('—');
  });
  it('collapses multiple known zero notes but not unknown or pending samples', () => {
    expect(sharedZeroPending([0, 0, 0])).toBe(true);
    expect(sharedZeroPending([0, undefined, 6])).toBe(false);
  });
});
