/** Corroborate independently filed Taiwan EPS using the already downloaded MOPS statements.
 * YTD EPS is weighted and non-additive: the bridge below is ONLY a rejection check. Never
 * publish a difference, an exchange-implied EPS, or net income / shares as a filed quarter. */
import type { FinancialHistory } from '../src/fundamentals/FinancialHistory';
import { restatedTtmEps } from '../src/fundamentals/restatedPe';
import { verifiedStockPeEps } from '../src/fundamentals/stockPeEvidence';
import type { ValuationRecord } from './valuation';

type Statement = { eps: number; netIncomeK: number };
type Statements = ReadonlyMap<string, Statement>;
export type MopsQuarters = ReadonlyMap<string, Statements>;

export function mopsQuarters(raw: unknown): MopsQuarters {
  const result = new Map<string, Map<string, Statement>>();
  if (!raw || typeof raw !== 'object') return result;
  const { version, fields, seasons, data } = raw as Record<string, unknown>;
  if (version !== 1 || !Array.isArray(fields) || !Array.isArray(seasons) ||
      !data || typeof data !== 'object' || Array.isArray(data)) return result;
  const e = fields.indexOf('eps'), n = fields.indexOf('ni');
  if (e < 0 || n < 0 || new Set(seasons).size !== seasons.length) return result;
  for (const [code, rows] of Object.entries(data)) {
    if (!Array.isArray(rows) || rows.length !== seasons.length) continue;
    const periods = new Map<string, Statement>();
    for (const [i, row] of rows.entries()) {
      const period: unknown = seasons[i];
      if (typeof period === 'string' && /^\d{4}Q[1-4]$/.test(period) &&
          Array.isArray(row) && Number.isFinite(row[e]) && Number.isFinite(row[n])) {
        periods.set(period, { eps: row[e] as number, netIncomeK: row[n] as number });
      }
    }
    if (periods.size) result.set(code, periods);
  }
  return result;
}

function matchesStatements(history: FinancialHistory, official: Statements, reported: number): boolean {
  const q = history.quarterly, count = q.end.length;
  if (count < 4 || history.fyEndMonth !== 12) return false;
  const lastYear = q.fy[count - 1], lastQ = q.fq[count - 1];
  if (lastYear == null || lastQ == null) return false;
  for (let i = count - 4; i < count; i++) {
    const yr = q.fy[i], quarter = q.fq[i], ni = q.values.netIncome[i];
    if (yr == null || quarter == null || ni == null || q.values.epsBasic[i] == null ||
        q.values.epsDiluted[i] != null || q.yearBasis?.[i]?.netIncome ||
        !['finmind', 'mops'].includes(q.fieldSrc?.[i]?.netIncome ?? q.src[i]!)) return false;
    const now = official.get(yr + 'Q' + quarter);
    const previous = quarter === 1 ? 0 : official.get(yr + 'Q' + (quarter - 1))?.netIncomeK;
    // The MOPS archive publishes parent income in NT$ thousands. The cents of EPS and
    // the reconciled parent-income series must belong to the same four quarters.
    if (!now || previous == null || Math.abs(ni / 1e3 - (now.netIncomeK - previous)) > 1) return false;
  }
  const current = official.get(lastYear + 'Q' + lastQ);
  if (!current) return false;
  if (lastQ === 4) return Math.abs(reported - current.eps) <= 5 * .005 + 1e-9;
  const year = official.get((lastYear - 1) + 'Q4'), previous = official.get((lastYear - 1) + 'Q' + lastQ);
  // Four rounded quarters versus three cent-rounded statements. Weighted share changes
  // can exceed this envelope: keep the exchange figure, do not try to correct by guess.
  return !!year && !!previous && Math.abs(reported - (year.eps + current.eps - previous.eps)) <= 7 * .005 + 1e-9;
}

export function publishVerifiedTtm(record: ValuationRecord, history: FinancialHistory, day: string,
  official?: Statements): ValuationRecord {
  if (record.epsTtm == null || !(record.exchangePeTtm != null && record.exchangePeTtm > 0) ||
      record.epsTtmCalculated !== undefined) return record;
  const verified = verifiedStockPeEps(history, day);
  if (!verified) return record;
  const adjustment = restatedTtmEps(history, day);
  const alreadyAgrees = Math.sign(verified.eps) === Math.sign(record.epsTtm) && Math.abs(verified.eps - record.epsTtm) <= .005;
  const filed = !!adjustment && !!official && verified.eps === adjustment.restated &&
    adjustment.periodEnd === history.quarterly.end.at(-1) &&
    Math.abs(adjustment.restated - adjustment.reported) >= .005 &&
    matchesStatements(history, official, adjustment.reported);
  if (!alreadyAgrees && !filed) return record;
  const ends = history.quarterly.end.slice(-4);
  const note = `近四季採用${ends[0]!.replaceAll('-', '/')} 至 ${ends[3]!.replaceAll('-', '/')} 的財報 EPS ${verified.eps.toFixed(2)}` +
    (filed ? '（已依配股或股數變動還原，並與公開資訊觀測站核對）' : '（與交易所推算值相符）');
  return { ...record, epsTtmCalculated: verified.eps, epsTtmCalculation: adjustment ? 'restated' : 'reported',
    epsNote: [record.epsNote, note].filter(Boolean).join('；') };
}
