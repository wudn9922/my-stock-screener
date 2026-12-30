import type { CandlestickData, IChartApi, ISeriesApi, MouseEventParams, Time } from 'lightweight-charts';
import { compactAxisPrice } from '../chart/AxisAppearance';
import { indexVolumeShort, inspectionDate, inspectionVolume } from '../chart/InspectionReadout';
import { TWII_VOLUME_LABEL } from '../market-data/IntradayVolume';
import { calendarDate, getMarketProfile, isIndexSymbol } from '../market-data/MarketProfile';
import { barDateText } from './barDateText';
import { formatCandleChange, formatPrice } from './format';

export interface ReadoutItem { text: string; color?: string }
export interface ReadoutCandle { time: number; open: number; high: number; low: number; close: number }

/** The held or hovered candle of a small chart: date, prices and change, then averages and volume. */
export function miniChartReadout(symbol: string, candle: ReadoutCandle, previousClose: number | null,
  averages: readonly { name: string; value: number; color: string }[], volume: number | null,
  latestClose: number, colors: { up: string; down: string }, today = calendarDate(Date.now() / 1000, getMarketProfile(symbol))): ReadoutItem[] {
  // The same rule as the axis: an index in the thousands reads in whole points.
  const whole = isIndexSymbol(symbol) && latestClose >= 1000;
  // One precision for prices and the change between them, or a -0.68 move would print four decimals.
  const exact = (value: number) => formatPrice(value, latestClose >= 1 ? 2 : 4);
  const price = (value: number) => whole ? formatPrice(value, 0) : latestClose >= 1000 ? compactAxisPrice(exact(value)) : exact(value);
  const previous = previousClose ?? candle.open, change = candle.close - previous;
  const color = change >= 0 ? colors.up : colors.down;
  const date = inspectionDate(barDateText(candle.time, symbol, '1D'), today.slice(0, 4));
  return [
    { text: date, color },
    ...([['O', candle.open], ['H', candle.high], ['L', candle.low], ['C', candle.close]] as const)
      .map(([name, value]) => ({ text: `${name} ${price(value)}`, color })),
    { text: formatCandleChange(change, previous, whole && Math.abs(change) < 10 ? exact : price), color },
    ...averages.map(({ name, value, color }) => ({ text: `${name} ${price(value)}`, color })),
    ...(volume === null ? [] : [{ text: `${symbol === '^TWII' ? TWII_VOLUME_LABEL : '量'} ${indexVolumeShort(volume, symbol) ?? inspectionVolume(volume, symbol, false)}` }]),
  ];
}

/** Writes straight to the DOM: moving a finger or pointer never re-renders React. */
export function attachMiniChartReadout({ chart, candles, averages, volume, symbol, output, colors, latestClose }: {
  chart: IChartApi;
  candles: ISeriesApi<'Candlestick'>;
  averages: readonly { name: string; color: string; series: ISeriesApi<'Line'> }[];
  volume: ISeriesApi<'Histogram'> | null;
  symbol: string;
  output: HTMLElement;
  colors: { up: string; down: string };
  latestClose: () => number;
}) {
  let shown: unknown = null;
  const clear = () => { shown = null; output.replaceChildren(); };
  const move = ({ point, logical, seriesData }: MouseEventParams<Time>) => {
    const candle = seriesData.get(candles) as CandlestickData<Time> | undefined;
    if (!point || !candle || candle.close === undefined || logical === undefined) { if (shown) clear(); return; }
    if (candle === shown) return;
    shown = candle;
    const previous = candles.dataByIndex(logical - 1) as CandlestickData<Time> | null;
    const value = (series: ISeriesApi<'Line'> | ISeriesApi<'Histogram'>) => (seriesData.get(series) as { value?: number } | undefined)?.value;
    const items = miniChartReadout(symbol, { ...candle, time: Number(candle.time) }, previous?.close ?? null,
      averages.flatMap(({ name, color, series }) => { const v = value(series); return v === undefined ? [] : [{ name, color, value: v }]; }),
      volume ? value(volume) ?? null : null, latestClose(), colors);
    output.replaceChildren(...items.flatMap(({ text, color }) => {
      const item = document.createElement('span');
      item.textContent = text;
      if (color) item.style.color = color;
      return [item, document.createTextNode(' ')]; // the space is where a line may break
    }));
  };
  chart.subscribeCrosshairMove(move);
  return () => { chart.unsubscribeCrosshairMove(move); clear(); };
}
