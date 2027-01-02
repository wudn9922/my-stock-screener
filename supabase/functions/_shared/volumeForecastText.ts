import { formatPercent } from './displayNumber.ts';
import { getMarketProfile } from './marketProfile.ts';
import { ESTIMATOR_CONFIG_BY_MARKET, type VolumeForecast } from './volumeEstimator.ts';

export const multiple = (v: number | null) => v !== null && Number.isFinite(v) ? `${v.toFixed(2)}×` : '—';
export const sampleSize = (f: VolumeForecast) => f.rvol20SameTime !== null && f.validHistoryDays < 20
  ? `（有效 ${f.validHistoryDays} 日）` : '';
const shortDay = (iso: string) => iso.slice(5).replace('-', '/');

/** The stock page's headline while it can compare today's volume; null when it cannot. */
export function volumeComparison(f: VolumeForecast): string | null {
  if (f.status === 'special_day_skipped') return '特殊日略過估量';
  const ref = f.isRefDateRolledBack && f.refDate ? `較 ${shortDay(f.refDate)}` : '較昨';
  if (f.status === 'post_close') return f.vsRefChangePct !== null ? `收盤量${ref} ${formatPercent(f.vsRefChangePct, 1)}${f.closeVolumeBasis === 'estimated' ? '（估計）' : ''}` : null;
  if ((f.status === 'ok' || f.status === 'early_noise') && f.vsRefChangePct !== null)
    return `估量${ref} ${formatPercent(f.vsRefChangePct, 1)}`;
  return f.rvol20SameTime !== null ? `20日同期 ${multiple(f.rvol20SameTime)}${sampleSize(f)}` : null;
}

/** The small print beside the headline: an unsettled early session, and data at least five minutes old. */
export function volumeNotes(f: VolumeForecast, symbol: string): string[] {
  const { market } = getMarketProfile(symbol), notes: string[] = [];
  if (f.status === 'early_noise') notes.push(f.timeKey && f.timeKey >= ESTIMATOR_CONFIG_BY_MARKET[market].earlyNoiseBefore
    ? '量能進度偏低' : '早盤 15 分波動大');
  else if (f.status === 'ok' && f.lowDensityWarning && market === 'TW') notes.push('量少僅供參考');
  if (f.closeVolumeBasis !== 'daily' && f.timeKey && f.delayMinutes !== null && f.delayMinutes >= 5 && f.status !== 'special_day_skipped')
    notes.push(`至 ${f.timeKey} ${market === 'TW' ? '台北' : 'ET'}`);
  return notes;
}

/** One line for a notification, in the stock page's own words. */
export function volumeAlertText(f: VolumeForecast, symbol: string): string | null {
  const text = volumeComparison(f), notes = volumeNotes(f, symbol).join('，');
  if (!text || !notes) return text;
  return text.endsWith('）') ? `${text.slice(0, -1)}，${notes}）` : `${text}（${notes}）`;
}
