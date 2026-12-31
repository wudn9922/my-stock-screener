import { isPublishedIndex } from '../market-data/MarketProfile';
import { formatMarketVolume, indexAxisCount, marketVolumeUnit, marketVolumeValue, TURNOVER_UNIT } from '../ui/format';

/** Use the original candle's calendar day. Never run a date-only string through Date. */
export function inspectionDate(label: string, currentYear: string): string {
  return label.replace(/^(\d{4})[-/](\d{2})[-/](\d{2})/, (_, year, month, day) =>
    (year === currentYear ? '' : year + '/') + month + '/' + day);
}

const compactCount = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 2 });
const wholeCount = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 0 });
export function inspectionVolume(raw: number, symbol: string, average: boolean): string {
  const unit = marketVolumeUnit(symbol);
  // Don't relabel a source-specific index or exchange contract as shares.
  // Index aggregates retain their documented native readout, including TPEx lots.
  if (symbol.startsWith('^') || (unit !== '股' && unit !== '張')) return formatMarketVolume(raw, symbol);
  const amount = unit === '張' ? raw / 1_000 : raw;
  if (Math.abs(amount) < 10_000) return formatMarketVolume(raw, symbol, average && unit === '股' ? 0 : 3);
  const yi = Math.abs(amount) >= 100_000_000;
  const scaled = amount / (yi ? 100_000_000 : 10_000);
  const counts = Math.abs(scaled) >= 100 ? wholeCount : compactCount;
  return counts.format(scaled) + (yi ? '億' : '萬') + unit;
}

/** An index's volume as a phone prints it: 472萬, 99.2萬張, 45.1億股. The Taiwan
 * Weighted source quantity has no known unit, so none is printed;
 * an average drops the unit its volume just stated. */
export function indexVolumeShort(raw: number, symbol: string, average = false): string | null {
  if (symbol === TURNOVER_UNIT) return formatMarketVolume(raw, symbol).slice(0, -1); // 億 already reads as money
  if (!isPublishedIndex(symbol)) return null;
  const amount = marketVolumeValue(raw, symbol);
  if (amount === null) return null;
  const unit = marketVolumeUnit(symbol);
  return indexAxisCount(amount) + (average || unit === '單位' ? '' : unit);
}

/** Phones print `short` (CSS) while the element's own text and title stay exact. */
export function setPhoneText(target: Element, short: string | null) {
  if (short === null || short === target.textContent) target.removeAttribute('data-short');
  else if (target.getAttribute('data-short') !== short) target.setAttribute('data-short', short);
}

export interface InspectionWick { x: number; top: number; bottom: number; halfBar: number }
/** All inputs are CSS pixels relative to pane 0's price plot (excluding its axes
 * and any overlaid volume band). Prefer the top left unless it covers the wick.
 * `previous` is where the box already sits during the same press: stay in that
 * corner while it is clear, so dragging along candles doesn't bounce the text. */
export function inspectionCorner(width: number, safeHeight: number, boxWidth: number, boxHeight: number, wick: InspectionWick,
  previous?: { x: number; y: number } | null) {
  const pad = 3, left = pad, right = Math.max(left, width - boxWidth - pad);
  const top = pad, bottom = Math.max(top, safeHeight - boxHeight - pad);
  const choices = [{ x: left, y: top }, { x: left, y: bottom }, { x: right, y: top }, { x: right, y: bottom }];
  const area = ({ x,y }: typeof choices[number]) =>
    Math.max(0, Math.min(x + boxWidth, wick.x + wick.halfBar + pad) - Math.max(x, wick.x - wick.halfBar - pad)) *
    Math.max(0, Math.min(y + boxHeight, wick.bottom + pad) - Math.max(y, wick.top - pad));
  const kept = previous && choices.find(pos => (pos.x > pad) === (previous.x > pad) && (pos.y > pad) === (previous.y > pad));
  return choices.reduce((best, pos) => area(pos) < area(best) ? pos : best, kept || choices[0]!);
}

/** What each price row last printed, its phone wording included. */
const printed = new WeakMap<HTMLElement, string>();

/** Reuse the stable price/change rows; all provider text stays textContent.
 * Every "O 1,465.00" style pair is its own no-wrap token, so a narrow phone
 * wraps between values, never inside a number and never with an ellipsis. */
export function renderInspectionHeader(header: HTMLElement, date: string, prices: readonly string[], change: string, note: string, full: string,
  phone?: { date: string; prices: readonly string[]; change: string }) {
  let line = header.querySelector<HTMLSpanElement>('.inspection-prices');
  if (!line) {
    line = document.createElement('span'); line.className = 'inspection-prices';
    const move = document.createElement('span'); move.className = 'inspection-change';
    const warning = document.createElement('span'); warning.className = 'inspection-candle-note';
    header.replaceChildren(line, document.createTextNode(' '), move, warning);
  }
  const move = header.querySelector<HTMLElement>('.inspection-change')!;
  const warning = header.querySelector<HTMLElement>('.inspection-candle-note')!;
  const text = (el: HTMLElement, s: string) => { if (el.textContent !== s) el.textContent = s; };
  const tokens = date ? [date + ' ·', ...prices] : [...prices];
  const joined = tokens.map((token, i) => (i === 0 ? '' : i === 1 && date ? ' ' : '   ') + token).join('');
  // Four whole prices: phones hide the ".00" that says nothing (CSS), so the
  // readout stays in two rows for a four-digit stock. The text keeps it.
  const whole = prices.length > 0 && prices.every(price => /\d\.0+$/.test(price));
  const short = phone && [...(date ? [phone.date + ' ·'] : []), ...phone.prices];
  const shown = joined + (short ? '|' + short.join('|') : '');
  if (line.textContent !== joined || printed.get(line) !== shown) {
    const nodes: Node[] = [];
    tokens.forEach((token, i) => {
      if (i) nodes.push(document.createTextNode(i === 1 && date ? ' ' : '   '));
      const part = document.createElement('span');
      part.className = 'inspection-token';
      const cents = whole && !(date && i === 0) ? token.indexOf('.') : -1;
      if (cents < 0) part.textContent = token;
      else {
        const zeros = document.createElement('span');
        zeros.className = 'inspection-cents';
        zeros.textContent = token.slice(cents);
        part.replaceChildren(document.createTextNode(token.slice(0, cents)), zeros);
      }
      if (short) setPhoneText(part, short[i] ?? null);
      nodes.push(part);
    });
    line.replaceChildren(...nodes);
    printed.set(line, shown);
  }
  text(move, change);
  if (phone) setPhoneText(move, phone.change); else move.removeAttribute('data-short');
  text(warning, note ? ' · ' + note : '');
  warning.hidden = !note;
  if (note) warning.title = note; else warning.removeAttribute('title');
  if (header.title !== full) header.title = full;
}
