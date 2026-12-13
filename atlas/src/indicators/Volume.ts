import { palette } from '../app/palette';
import type { Bar } from '../market-data/MarketDataProvider';

export function volume(bars: readonly Bar[]): { time: number; value: number }[] {
  return bars.filter(bar => !bar.volumeUnknown).map((bar) => ({ time: bar.time, value: bar.volume }));
}

export interface ColoredVolumeValue {
  time: number;
  value: number;
  color: string;
}

export const VOLUME_SMA_PERIOD = 20;

const volumePalette = { up: palette.red + 'b3', down: palette.green + 'b3' };

/** Up/down volume colors (`#rrggbb`), shared by the chart's legacy volume and Volume indicator. */
export function setVolumeColors(up: string, down: string) {
  volumePalette.up = `${up}b3`;
  volumePalette.down = `${down}b3`;
}

export function coloredVolume(bars: readonly Bar[]): ColoredVolumeValue[] {
  return bars.filter(bar => !bar.volumeUnknown).map((bar) => ({
    time: bar.time,
    value: bar.volume,
    color: bar.volumeSuspect ? palette.warn : bar.close >= bar.open ? volumePalette.up : volumePalette.down,
  }));
}

export function volumeSma(
  bars: readonly Bar[],
  period = VOLUME_SMA_PERIOD,
): { time: number; value: number }[] {
  if (!Number.isInteger(period) || period < 1)
    throw new Error('Volume SMA period must be a positive integer');
  let sum = 0;
  let unknown = 0;
  const trades = bars.filter(bar => !bar.noTrade);
  const result: { time: number; value: number }[] = [];
  for (let i = 0; i < trades.length; i++) {
    sum += trades[i].volume;
    unknown += Number(!!trades[i].volumeUnknown);
    if (i >= period) {
      sum -= trades[i - period].volume;
      unknown -= Number(!!trades[i - period].volumeUnknown);
    }
    if (i >= period - 1 && !unknown) result.push({ time: trades[i].time, value: sum / period });
  }
  return result;
}
