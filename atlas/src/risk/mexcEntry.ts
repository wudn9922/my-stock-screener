import { useEffect, useMemo, useState } from 'react';
import { loadMexcCandles, mexcDailyCandleFinal, mexcPairParts, type MexcMarket } from '../market-data/MexcCandleProvider';
import type { Bar } from '../market-data/MarketDataProvider';
import type { EntrySource } from './EntryForm';
import { positive, type Side } from './entrySizing';
import { taipeiTime } from './stockEntry';

export interface MexcEntryInput {
  venue: MexcMarket; pair: string;
  /** The page's latest price for this pair; the exchange's daily candle is used when there is none. */
  price: { value: string; label: string; at?: string } | null;
  /** Contracts only. `contractSize` is null when the coins in one contract are unknown. */
  contract?: { contractSize: string | null; leverage: string; isolated: boolean };
}
const DAY_MS = 86_400_000, noDrawings: EntrySource['drawings'] = [], noChoices: EntrySource['maChoices'] = [];

/** What the calculator needs for a MEXC pair: the exchange's own daily candles (UTC days), never another market's price. */
export function useMexcEntry({ venue, pair, price, contract }: MexcEntryInput): EntrySource {
  // A new UTC day finishes one more candle.
  const [day, setDay] = useState(() => Math.floor(Date.now() / DAY_MS));
  useEffect(() => {
    const tick = () => setDay(Math.floor(Date.now() / DAY_MS));
    tick();
    const id = window.setInterval(tick, 60_000);
    return () => window.clearInterval(id);
  }, []);
  const [loaded, setLoaded] = useState<{ bars: Bar[]; at: number } | 'failed' | null>(null);
  useEffect(() => {
    const abort = new AbortController();
    loadMexcCandles(venue, pair, abort.signal)
      .then(bars => { if (!abort.signal.aborted) setLoaded({ bars, at: Date.now() }); })
      .catch(() => { if (!abort.signal.aborted) setLoaded(previous => previous ?? 'failed'); });
    return () => abort.abort();
  }, [venue, pair, day]);
  const data = loaded === 'failed' ? null : loaded;
  const history = useMemo(() => {
    const bars = data?.bars.filter(bar => mexcDailyCandleFinal(bar.time, data.at / 1000)) ?? [], last = bars.at(-1);
    return last ? { bars, day: new Date(last.time * 1000).toISOString().slice(0, 10) } : null;
  }, [data]);
  const latest = data?.bars.at(-1);
  const reference = price && positive(price.value) ? { price: price.value, note: price.label + (price.at && Number.isFinite(Date.parse(price.at)) ? `（${taipeiTime(Date.parse(price.at))} 台北）` : '') }
    : latest ? { price: String(latest.close), note: `MEXC 最近價格（${taipeiTime(data!.at)} 台北）` } : null;
  const coin = mexcPairParts(venue, pair)?.base.replace(/(?!^)STOCK$/, '') ?? pair;
  const touched = (stop: string | null, side: Side) => !stop || !reference ? null
    : (side === 'short' ? positive(reference.price)!.gte(stop) : positive(reference.price)!.lte(stop)) ? '目前價格已到停損價。' : null;
  return {
    symbol: pair, market: 'MEXC', currency: 'USDT', tickRule: 'unverified', reference, history, touched,
    unit: contract ? { kind: 'contract', coin, ...contract } : { kind: 'coin', coin },
    maChoices: noChoices, drawings: noDrawings, barsLoading: loaded === null, noBars: '沒有可用的 MEXC 日 K',
  };
}
