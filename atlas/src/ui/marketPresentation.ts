import type { Time } from 'lightweight-charts';

export function chartDay(time: Time | number): string {
  if (typeof time === 'string') return time.slice(0, 10);
  if (typeof time === 'number') {
    // Lightweight Charts' numeric daily bars use a UTC calendar anchor, not a quote timestamp.
    return new Date(time * 1000).toISOString().slice(0, 10);
  }
  return [time.year, String(time.month).padStart(2, '0'), String(time.day).padStart(2, '0')].join('-');
}

export function chartDayLabel(time: Time | number): string {
  return chartDay(time).replaceAll('-', '/');
}

/** Use only year/month labels on compact relative charts; hover has the full date. */
export function chartMonthLabel(time: Time | number): string {
  return chartDayLabel(time).slice(0, 7);
}

export const MARGIN_COLD_RANGE = [-100, 0] as const;

export function expiredWarningSummary(date: string | null | undefined, day: number | null | undefined, low: boolean, rank: number | null) {
  const start = date ? date.slice(5).replace('-', '/') + ' 開始' : '開始日不詳';
  const elapsed = day == null ? '' : `，至資料日已過 ${day} 個交易日`;
  const percentile = rank == null ? '' : `（P${Number(rank.toFixed(1))}）`;
  return `上次提醒 ${start}${elapsed}，提醒期已結束${rank == null ? '' : `；目前達成率${low ? '仍偏低' : '已回升'}${percentile}`}`;
}

export const TREND_TEXT: Record<string, string> = {
  bull: '多頭',
  bear: '空頭',
  neutral: '盤整',
  unknown: '未判定',
};

export function trendPresentation(trend: string, supplied: string | undefined, fallback = TREND_TEXT[trend] ?? '未判定') {
  const text = supplied?.trim().replace(/^[^\p{Letter}\p{Number}]+/u, '').trim() || fallback;
  const direction = text.endsWith('空頭走勢') || trend === 'bear' ? '▼'
    : text.endsWith('多頭走勢') || trend === 'bull' ? '▲' : '●';
  // When present, the short swing in the original wording is the visual direction.
  return { text, direction: text.endsWith('多頭走勢') ? '▲' : direction };
}

export function indexSeriesHue(symbol: string | undefined, fallback: string) {
  if (symbol === '^TWOII') return '#FFAA78';
  if (symbol === '^KS11') return '#72D9EF';
  return fallback;
}

export function rateMoveLabel(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—';
  const rounded = Math.round(Math.abs(value));
  return `${rounded === 0 ? '' : value < 0 ? '▼ ' : '▲ '}${rounded} bp`;
}

export function durationSourceLabel(value: string, basis: string | null | undefined, donor?: string): string {
  return basis === 'published' && donor ? `參考 ${donor} ${value} 年`
    : value === '—' ? 'D —' : `D ${value} 年（${basis === 'published' ? '公布' : basis === 'model' ? '模型' : '—'}）`;
}

/** Binance daily candle dates are the UTC opening date, not the last trade or the fetch time. */
export function completedCryptoDayAt(asOf: string | null | undefined) {
  if (!asOf || !/^\d{4}-\d{2}-\d{2}$/.test(asOf)) return null;
  const stamp = Date.parse(asOf + 'T00:00:00Z');
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === asOf ? (stamp + 86_400_000) / 1000 : null;
}

const fxDirectionNames: Record<string, string> = {
  usdtwd: '1 美元兌台幣', usdjpy: '1 美元兌日圓', eurusd: '1 歐元兌美元', usdcny: '1 美元兌人民幣', usdkrw: '1 美元兌韓元',
};
export const fxDirectionLabel = (id: string) => fxDirectionNames[id];
