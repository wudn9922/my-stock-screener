import { checkedAnnualSecEps } from './annualSecEpsEvidence';
import type { FinancialHistory, FinancialSeries } from './FinancialHistory';
import { reportedTtmEps, restatedTtmEps } from './restatedPe';

interface Quarter { end: string; fiscalYear: number; quarter: number; eps: number; label: string }
const day = /^\d{4}-\d{2}-\d{2}$/;
const inTime = (date: string | undefined | null, priceDay: string) => !date || day.test(date) && date <= priceDay;
const periodDay = (series: FinancialSeries, i: number) =>
  series.epsQuality?.[i]?.epsDilutedEnd ?? series.secEnd?.[i] ?? series.end[i]!;

export function verifiedStockPeEps(history: FinancialHistory, priceDay: string, annualPeriodEnd?: string | null) {
  if (!day.test(priceDay)) return null;
  const series = history.quarterly;
  const receipts = (checkedAnnualSecEps[history.symbol] ?? []).filter(receipt => receipt.filed <= priceDay);
  const verifiedYearEnd = receipts.map(receipt => receipt.end).sort().at(-1);
  const posted = series.end.flatMap((_, i) => {
    const quality = series.epsQuality?.[i];
    const filed = quality?.epsDilutedFiled ?? quality?.epsBasicFiled;
    const end = periodDay(series, i);
    // Future quarters cannot supersede verified annual evidence until actually published.
    if (verifiedYearEnd && end > verifiedYearEnd && (!filed || !day.test(filed) || filed <= end)) return [];
    return end <= priceDay && inTime(filed, priceDay) ? [i] : [];
  });
  const indices = posted.slice(-4);
  if (indices.length !== 4 || indices.some(i => series.yearBasis?.[i]?.epsDiluted)) return null;
  const positions = indices.map(i => ({ i, year: series.fy[i], q: series.fq[i], end: periodDay(series, i) }));
  if (positions.some((p, j) => p.year == null || p.q == null || p.q < 1 || p.q > 4 || (j > 0 &&
      p.year * 4 + p.q !== positions[j - 1]!.year! * 4 + positions[j - 1]!.q! + 1))) return null;
  const first = positions[0]!, last = positions[3]!;
  const elapsed = (Date.parse(priceDay) - Date.parse(last.end)) / 86400000;
  const range = `${first.year} Q${first.q}–${last.year} Q${last.q}（各季期末 ${positions.map(p => p.end).join('、')}）`;
  if (elapsed < 0 || history.quality.issues.includes('quarterly-ytd-suspected')) return null;
  if (history.market === 'TW') {
    if (elapsed > 125) return null;
    const fields = indices.map(i => series.values.epsDiluted[i] == null ? 'epsBasic' : 'epsDiluted');
    if (!indices.every((i, j) => ['finmind','mops'].includes(series.fieldSrc?.[i]?.[fields[j]!] ?? series.src[i]!)) ||
        indices.some((value, i) => i > 0 && value !== indices[i - 1]! + 1)) return null;
    const restated = restatedTtmEps(history, priceDay);
    const priorActions = history.split.events.length || history.twSplits?.length || history.capitalReductions?.length || history.stockDividends?.length;
    const reportedOnly = !priorActions ? reportedTtmEps(history, priceDay) : null;
    const eps = restated?.periodEnd === last.end ? restated.restated : reportedOnly;
    if (eps == null) return null;
    const shareBasis = fields.every(field => field === 'epsBasic') ? '基本 EPS' : fields.every(field => field === 'epsDiluted')
      ? '稀釋 EPS' : '以稀釋 EPS 為主，缺時用基本 EPS';
    return { eps, range, basis: `財報近四季（${shareBasis}${restated && Math.abs(restated.restated - restated.reported) >= .005 ? '，已還原股數' : ''}）` };
  }
  if (history.currency !== 'USD' || history.foreignReporter) return null;
  const quarters = positions.map(({i,year,q,end}): Quarter | null => {
    const eps = series.values.epsDiluted[i];
    const grade = series.epsQuality?.[i];
    const sec = (series.fieldSrc?.[i]?.epsDiluted ?? series.src[i]) === 'sec';
    return eps == null || !Number.isFinite(eps) || grade?.epsDiluted === 'Y' || grade?.epsDiluted === 'D' ||
      (!sec && grade?.epsDilutedSource !== 'SEC 8-K EX-99.1') ? null
      : { end, eps, fiscalYear: year!, quarter: q!, label: sec ? 'SEC' : 'SEC 8-K' };
  });
  if (!quarters.every(p => p !== null) || history.split.events.some(event =>
    event.date > first.end && event.date <= priceDay && event.date > (history.split.carried ?? ''))) return null;
  const sum = Math.round(quarters.reduce((n, p) => n + p.eps, 0) * 1e4) / 1e4;
  const details = quarters.map(p => `${p.end} $${p.eps.toFixed(2)}`).join('、');
  // Verified SEC year-end anchors can differ from the vendor's month-end key.
  const receipt = last.q === 4 && receipts.find(candidate => candidate.end === last.end && candidate.fiscalYear === last.year &&
    (!annualPeriodEnd || annualPeriodEnd === candidate.end || annualPeriodEnd === candidate.vendorEnd) &&
    quarters.every((quarter, i) => quarter.end === candidate.quarters[i]?.[0] && quarter.eps === candidate.quarters[i]?.[1]));
  if (receipt) return { eps: receipt.diluted, range, basis: 'SEC 10-K 同一財年稀釋 EPS', annualEps: receipt.diluted, annualPeriodEnd: receipt.end,
    annualNote: `SEC 10-K（${receipt.end}）：稀釋 EPS $${receipt.diluted.toFixed(2)}，基本 $${receipt.basic.toFixed(2)}。四季各自加權與四捨五入後加總 $${sum.toFixed(2)}（${details}）；同期間統一用年度稀釋 $${receipt.diluted.toFixed(2)}。` };
  if (elapsed > 125) return null;
  const annual = history.annual;
  const aligned = last.q === 4 && annual.end.findIndex((end, i) => periodDay(annual, i) === last.end && annual.fy[i] === last.year &&
    (annual.fieldSrc?.[i]?.epsDiluted ?? annual.src[i]) === 'sec' && inTime(annual.epsQuality?.[i]?.epsDilutedFiled ?? end, priceDay));
  const fiscal = aligned !== false && aligned >= 0 ? annual.values.epsDiluted[aligned] : null;
  const safeAnnual = fiscal != null && Math.abs(fiscal - sum) <= .03 && (!annualPeriodEnd || annualPeriodEnd === last.end);
  if (safeAnnual) return { eps: fiscal!, range, basis: 'SEC 年報同一財年稀釋 EPS', annualEps: fiscal!, annualPeriodEnd: last.end,
    annualNote: `四季稀釋 EPS 加總 ${sum.toFixed(2)}（${details}）；同財年統一採 SEC 年報稀釋 EPS ${fiscal!.toFixed(2)}。` };
  return { eps: sum, range, basis: 'SEC 四季公告的稀釋 EPS',
    annualNote: `近四季按披露逐季加總（${details}）；年度 EPS 另取年度口徑，若不同不推定為相同期間。` };
}
