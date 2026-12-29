import { z } from 'zod';

/**
 * 突破後機率 (ma-selector core/odds.py, VERSION 5): what past breakouts of one MA did next, over about two years.
 * Display only; it changes neither the score nor the pick. Each value is [times it happened, breakouts with a known result].
 */
const countSchema = z.tuple([z.number().int().min(0), z.number().int().min(0)]).refine(([hits, total]) => hits <= total);
export const maOddsSchema = z.record(z.string(), countSchema);
export type MaOdds = z.infer<typeof maOddsSchema>;

export interface MaOddsRow { label: string; key: string; second?: string; help: string }
/** Labels and definitions follow ma-selector's page, so both sites read the same. */
export const MA_ODDS_MAIN: readonly MaOddsRow[] = [
  { label: '隔天二日成立', key: 'ok', help: '突破隔天的最高價和收盤價都比突破日高（跌破看最低價和收盤價）。' },
  { label: '3/5%·均線+1%', key: 'e3', second: 'e5', help: '前面是 3%、後面是 5%。盤中碰到均線＋1%（跌破 −1.5%）就進場，收回之前先漲（跌）到 3%／5%；包含收盤沒站上的雜訊進場。' },
  { label: '3/5%·突破收盤', key: 'c3', second: 'c5', help: '用突破日收盤價進場，收回之前先漲（跌）到 3%／5%。' },
  { label: '成立→過第二天高點', key: 'okHigh', help: '二日成立後，收回之前先超過第二天的最高價（跌破看最低價）。' },
  { label: '成立→3/5%·均線+1%', key: 'okE3', second: 'okE5', help: '只看二日成立的突破，進場價同上。二日成立時價格已經先走了一段，所以比較高。' },
  { label: '成立→3/5%·突破收盤', key: 'okC3', second: 'okC5', help: '只看二日成立的突破，從突破日收盤價算。' },
];
export const MA_ODDS_MORE: readonly MaOddsRow[] = [
  { label: '沒成立但還站著', key: 'stay', help: '二日沒成立，但隔天收盤還在突破那一側。' },
  { label: '隔天就收回', key: 'back', help: '隔天收盤就回到均線原來那側。' },
  { label: '站著→5天內補成立', key: 'stayOk', help: '突破後第 2～5 天，有一天最高價和收盤價都超過突破日，而且之前沒收回。' },
  { label: '站著→收回', key: 'stayBack', help: '還沒補成立，20 天內就收回。' },
  { label: '站著→3/5%·均線+1%', key: 'stayE3', second: 'stayE5', help: '進場價同上，只看「沒成立但還站著」的突破。' },
  { label: '站著→3/5%·突破收盤', key: 'stayC3', second: 'stayC5', help: '同上，從突破日收盤價算。' },
  { label: '收回→反轉', key: 'failRev', help: '突破後 5 天內收回；從收回日收盤起 10 天內，先往反方向走 2 倍 ATR（近 14 天平均每日波動）。' },
  { label: '收回→整理', key: 'failFlat', help: '10 天內兩個方向都沒走到 2 倍 ATR。' },
  { label: '收回→再突破', key: 'failGo', help: '10 天內先往突破方向走 2 倍 ATR。' },
  { label: '收回→又碰均線', key: 'retouch', help: '還沒離開就直接穿回，或離開均線後 20 天內再碰到（差 0.1 倍 ATR 以內）。' },
  { label: '回測→當天守住', key: 'hold0', help: '收回並離開均線後再碰到均線，當天收盤仍在原來那側。' },
  { label: '回測→連後3天守住', key: 'hold3', help: '碰到均線那天和之後 3 天，收盤都在原來那側。' },
  { label: '回測→守住並創新低', key: 'holdNew', help: '收盤穿回之前，20 天內先跌破收回以來的最低價（跌破失敗則看續創新高）。' },
];

const percentOf = ([hits, total]: readonly [number, number]) => (100 * hits / total).toFixed(0);
/** One cell: '45% (29)', or '53/41% (31)' for a 3%／5% pair (the count is the 3% one); '—' without a known result. */
export function maOddsCell(odds: MaOdds | null | undefined, row: Pick<MaOddsRow, 'key' | 'second'>): string {
  const first = odds?.[row.key];
  if (!first?.[1]) return '—';
  const second = row.second ? odds?.[row.second] : undefined;
  return `${percentOf(first)}${second?.[1] ? `/${percentOf(second)}` : ''}% (${first[1]})`;
}
