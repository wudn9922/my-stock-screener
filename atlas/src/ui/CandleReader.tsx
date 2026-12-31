import { useId, useState } from 'react';
import { calendarDate, type MarketProfile } from '../market-data/MarketProfile';
import type { Bar, Timeframe } from '../market-data/MarketDataProvider';
import { hasUnverifiedChartVolume } from '../chart/RutVolumePresentation';
import { formatMarketVolumeDetail, formatPrice, TURNOVER_UNIT } from './format';
import './candleReader.css';

interface Props {
  symbol: string;
  timeframe: Timeframe;
  market: MarketProfile;
  bars: readonly Bar[];
  precision?: number;
  /** The bars' volume is an index's market money (TWD), not a quantity. */
  money?: boolean;
}

const exchangeClocks = new Map<string, Intl.DateTimeFormat>();
function exchangeClock(zone: string) {
  let formatter = exchangeClocks.get(zone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat('sv-SE', {
      timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    });
    exchangeClocks.set(zone, formatter);
  }
  return formatter;
}

export function describeCandle(bar: Bar, { symbol, timeframe, market, precision = 2, money = false }: Omit<Props, 'bars'>): string {
  const time = ['1D', '1W', '1M'].includes(timeframe)
    ? calendarDate(bar.time, market)
    : exchangeClock(market.timezone).format(bar.time * 1000) + '（' + market.timezone + '）';
  const price = (n: number) => formatPrice(n, precision);
  const volume = hasUnverifiedChartVolume(symbol) ? '無法驗證'
    : bar.volumeUnknown ? '未知' : formatMarketVolumeDetail(bar.volume, money ? TURNOVER_UNIT : symbol);
  return `${time} 開 ${price(bar.open)} 高 ${price(bar.high)} 低 ${price(bar.low)} 收 ${price(bar.close)} ${money ? '成交金額' : '成交量'} ${volume}`;
}

/** Native range semantics announce aria-valuetext without a second live region or global hotkeys. */
export function CandleReader(props: Props) {
  const { bars } = props;
  const hintId = useId();
  const [selectedTime, setSelectedTime] = useState<number | null>(null);
  const last = bars.length - 1;
  if (last < 0) return null;
  // Pin a historical selection to its time even if history is prepended. End follows the latest bar.
  const found = selectedTime === null ? last : bars.findIndex(bar => bar.time === selectedTime);
  const index = found < 0 ? last : found;
  const text = describeCandle(bars[index]!, props);
  return <details className="candle-reader">
    <summary>逐根讀取 K 線</summary>
    <div className="candle-reader-body">
      <span id={hintId}>← 前一根、→ 後一根；Home 最早、End 最新。</span>
      <input type="range" aria-label="選擇 K 線" aria-describedby={hintId} aria-valuetext={text}
        min={0} max={last} step={1} value={index}
        onChange={e => { const i = e.currentTarget.valueAsNumber; setSelectedTime(i === last ? null : bars[i]!.time); }} />
      <span className="candle-reader-value">{text}</span>
    </div>
  </details>;
}
