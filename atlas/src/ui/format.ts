import { isPublishedIndex } from '../market-data/MarketProfile';
import { worldAssetFor } from '../market-data/worldAssets';
import { displayRounded, formatPercent } from '../../../supabase/functions/_shared/displayNumber';

export { formatPercent };
/** Display formatting shared by the site pages (zh-TW conventions, tabular numbers). */
const priceFormats = new Map<number, Intl.NumberFormat>();
function priceFormat(digits: number) {
  let format = priceFormats.get(digits);
  if (!format) {
    format = new Intl.NumberFormat('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
    priceFormats.set(digits, format);
  }
  return format;
}

export function formatPrice(value: number | null | undefined, precision?: number): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  if (precision !== undefined) return priceFormat(precision).format(value);
  const abs = Math.abs(value);
  return priceFormat(abs >= 1 ? 2 : 4).format(value);
}

const taiwanHeaderChange = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });

/** Taiwan trades use at most a cent; omit padding without hiding changes across a tick tier. */
export function formatHeaderChange(value: number, market: string): string {
  if (market !== 'TW') return formatPrice(value);
  if (!Number.isFinite(value)) return '—';
  return taiwanHeaderChange.format(Math.abs(value) < .005 ? 0 : value);
}

export type StockPriceMarket = 'TW' | 'US';

function taiwanStockDigits(price: number) {
  const digits = price < 50 ? 2 : price < 500 ? 1 : 0;
  // Historical adjusted prices may not lie on today's price grid. Do not
  // round off cents that used to be visible in the chart's readout.
  return Math.abs(price - displayRounded(price, digits)) > 1e-8 ? 2 : digits;
}

/** Non-stock series keep their own unit and precision. Use the same close
 * regime for a US candle's OHLC and move (including a move smaller than $1). */
export function formatStockPrice(value: number | null, market: StockPriceMarket, close: number): string {
  return formatPrice(value, market === 'US' ? close < 1 ? 4 : 2 : taiwanStockDigits(value ?? close));
}

export function formatStockMove(value: number, market: StockPriceMarket, close: number, previous: number): string {
  // Across Taiwan tick tiers, e.g. 49.95 → 50, keep the finer of the two
  // precisions or a valid cent move can turn into zero on screen.
  return formatPrice(value, market === 'US' ? close < 1 ? 4 : 2
    : Math.max(taiwanStockDigits(close), taiwanStockDigits(previous)));
}

export function percentOfPriceChange(change: number, previous: number): number | null {
  return Number.isFinite(change) && Number.isFinite(previous) && previous !== 0 ? change / previous * 100 : null;
}

export function formatSignedPriceChange(change: number, price: (value: number) => string, arrows = false): string {
  return arrows ? `${change > 0 ? '▲ ' : change < 0 ? '▼ ' : ''}${price(Math.abs(change))}`
    : `${change > 0 ? '+' : ''}${price(change)}`;
}

export function formatCandleChange(change: number, previous: number, price: (value: number) => string): string {
  return `${formatSignedPriceChange(change, price)} (${formatPercent(percentOfPriceChange(change, previous))})`;
}

export function formatRatio(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value >= 1000 ? '>999' : displayRounded(value, 1).toFixed(1);
}

/** P/E cell text: 「虧損」 when earnings are not positive, otherwise the ratio (or an em dash when unknown). */
export function formatPe(value: number | null | undefined, loss: boolean): string {
  return loss ? '虧損' : formatRatio(value);
}

/** CSS tone class for a signed change; colors follow the 紅漲綠跌 / 綠漲紅跌 preference.
 * For a rounded percent label, pass the same precision as formatPercent so
 * displayed zero is neutral without rounding a value used in calculations. */
export function toneClass(value: number | null | undefined, displayDigits?: number): 'up' | 'down' | 'flat' {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'flat';
  const shown = displayDigits === undefined ? value : displayRounded(value, displayDigits);
  if (Math.abs(shown) < 1e-9) return 'flat';
  return shown > 0 ? 'up' : 'down';
}

const taipeiTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit',
  hourCycle: 'h23', hour: '2-digit', minute: '2-digit',
});
/** Render calendar date labels in copy without changing the meaning or clock of a timestamp. */
export function formatCalendarDates(text: string): string {
  return text.replace(/(?<![\d-])(\d{4})-(\d{2})(?:-(\d{2}))?(?![\d-])/g, (_, year, month, day) =>
    day ? `${year}/${month}/${day}` : `${year}/${month}`);
}

/** Keep date-only/month-only values as calendar labels; display instants in Taiwan time. */
export function formatDateTime(value: string | number | null | undefined, withTime = true): string {
  if (value === null || value === undefined || value === '') return '—';
  const date = typeof value === 'number' ? new Date(value * 1000) : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  if (typeof value === 'string' && /^\d{4}-\d{2}(?:-\d{2})?$/.test(value)) return formatCalendarDates(value);
  const parts = Object.fromEntries(taipeiTime.formatToParts(date).map(({ type, value }) => [type, value]));
  const day = `${parts.year}/${parts.month}/${parts.day}`;
  return withTime ? `${day} ${parts.hour}:${parts.minute}` : day;
}

/** Strips the exchange suffix for compact display: `2330.TW` → `2330`. */
export function displayTicker(symbol: string): string {
  const asset = worldAssetFor(symbol);
  if (asset) return asset.ticker;
  return symbol.replace(/\.(TW|TWO)$/i, '');
}

/** Pass this instead of a symbol when the bars hold money (an index's market turnover), not a quantity. */
export const TURNOVER_UNIT = 'TWD';

/** Quantity display only: report/provider values stay in shares for calculations. */
export function marketVolumeUnit(symbolOrMarket: string): '張' | '股' | '口' | 'BTC' | '單位' | '元' {
  if (symbolOrMarket === TURNOVER_UNIT) return '元';
  const asset = worldAssetFor(symbolOrMarket);
  if (asset) return asset.id === 'btcusdt' ? 'BTC' : asset.kind === 'commodities' ? '口' : '單位';
  // Yahoo's archived Taiwan Weighted index volume is a source-specific
  // quantity, not certified exchange shares or lots. TPEx is normalized to shares.
  if (symbolOrMarket.toUpperCase() === '^TWII') return '單位';
  return /^(?:TW|TWO|TWSE|TPEX|\^TWOII)$|\.(?:TW|TWO)$/i.test(symbolOrMarket) ? '張' : '股';
}

/** Exact conversion for numeric inputs; never use a rounded display value for filters. */
export function marketVolumeValue(shares: number | null | undefined, symbolOrMarket: string): number | null {
  if (shares == null || !Number.isFinite(shares)) return null;
  return shares / (marketVolumeUnit(symbolOrMarket) === '張' ? 1000 : 1);
}

const volumeFormats = new Map<number, Intl.NumberFormat>();
function volumeNumber(value: number, digits: number) {
  let format = volumeFormats.get(digits);
  if (!format) {
    format = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: digits });
    volumeFormats.set(digits, format);
  }
  return format.format(value);
}

export function formatMarketVolume(shares: number | null | undefined, symbolOrMarket: string, digits = 3): string {
  if (shares == null || !Number.isFinite(shares)) return '—';
  const unit = marketVolumeUnit(symbolOrMarket);
  if (unit === '元') return turnoverText(shares, 1e13) + unit;
  if (unit === '張' && Math.abs(shares) >= 1000) {
    return `${volumeNumber(shares / 1000, 0)} 張`;
  }
  // Shares and lots are whole units: averages such as MA20 drop their fraction.
  if (unit === '張' || unit === '股') return `${volumeNumber(shares, 0)} 股`;
  return `${volumeNumber(shares, symbolOrMarket.toUpperCase() === '^TWII' ? 0 : digits)} ${unit}`;
}

/** A count short enough for a phone's price axis: 1.25萬, 1749萬, 3.4億. The unit is in the legend. */
export function compactAxisCount(value: number): string {
  return compactCount(value, false);
}

/** Table/closing-volume labels have space for grouped thousands; raw shares stay sortable. */
export function compactShareCount(shares: number): string {
  return compactCount(Math.trunc(shares), true);
}

function compactCount(value: number, grouped: boolean): string {
  if (!Number.isFinite(value)) return '';
  const size = Math.abs(value), yi = size >= 99_995_000;
  if (size < 10_000) return volumeNumber(value, size < 10 ? 2 : 0);
  const scaled = value / (yi ? 100_000_000 : 10_000), whole = Math.abs(scaled);
  const digits = whole >= 1000 ? 0 : whole >= 100 ? 1 : 2;
  return (grouped ? volumeNumber(scaled, digits) : Number(scaled.toFixed(digits))) + (yi ? '億' : '萬');
}

/** Three digits (435萬, 45.1億): an index's volume pane must not be wider than its price labels. */
export function indexAxisCount(value: number): string {
  return compactAxisCount(Math.abs(value) < 10_000 ? value : Number(value.toPrecision(3)));
}

/** 5,501億 as the market is quoted; 兆 from `trillionsFrom` up, where 億 would need six digits. */
function turnoverText(amount: number, trillionsFrom: number): string {
  const trillions = Math.abs(amount) >= trillionsFrom, scaled = amount / (trillions ? 1e12 : 1e8);
  return volumeNumber(scaled, trillions || Math.abs(scaled) < 100 ? 2 : 0) + (trillions ? '兆' : '億');
}

/** Volume axis ticks. Phones drop the unit and use 萬/億 so volume never widens the shared price axis. */
export function formatVolumeAxis(shares: number, symbolOrMarket: string, compact: boolean): string {
  if (symbolOrMarket === TURNOVER_UNIT) return shares === 0 ? '0' : turnoverText(shares, 1e12);
  const value = compact ? marketVolumeValue(shares, symbolOrMarket) : null;
  if (value === null) return formatMarketVolume(shares, symbolOrMarket);
  if (!isPublishedIndex(symbolOrMarket)) return compactAxisCount(value);
  // 0.94億 is narrower than 9430萬, which the foot of an index's volume pane reaches.
  return Math.abs(value) >= 10_000_000 && Math.abs(value) < 99_995_000 ? Number((value / 100_000_000).toFixed(2)) + '億' : indexAxisCount(value);
}

/** Preserve the original share count in detailed readouts when the overview rounds lots. */
export function formatMarketVolumeDetail(shares: number | null | undefined, symbolOrMarket: string): string {
  return shares != null && Number.isFinite(shares) && marketVolumeUnit(symbolOrMarket) === '張'
    ? `${volumeNumber(shares, 0)} 股` : formatMarketVolume(shares, symbolOrMarket);
}

/** Moving-average value from a report record keyed `20`, `MA20`, `ma20` or `sma20`. */
export function maValue(values: Record<string, number>, period: number): number | null {
  for (const key of [String(period), `MA${period}`, `ma${period}`, `SMA${period}`, `sma${period}`]) {
    const value = values[key];
    if (typeof value === 'number' && Number.isFinite(value)) return value;
  }
  return null;
}

/** Percent distance of the close above (+) or below (−) a moving average. */
export function maDistance(close: number | null, ma: number | null): number | null {
  if (close === null || ma === null || !Number.isFinite(close) || !Number.isFinite(ma) || ma <= 0) return null;
  return (close / ma - 1) * 100;
}

/** Present NASDAQ directory company names consistently without changing the source record. */
export function stockDisplayName(symbol: string, value: string): string {
  if (/\.TWO?$/.test(symbol)) return value;
  const name = value.trim();
  // Strip only tail annotations, never legal issuer names, classes, or ADR units.
  return name.replace(/(?:\s+\((?:The|new)\)|\s+Common Stock)+$/gi, '').trim() || name;
}
