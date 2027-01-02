import type { FinancialHistory, RawField } from './FinancialHistory';
import { FIELD_LABELS, daysBetween, yoy, type ChangeResult, type MetricUnit } from './financialMetrics';
import type { StatementId } from './financialStatements';

/** One half-year: fiscal year and half, never a quarter. */
export interface HalfPeriod {
  end: string;
  fy: number;
  half: 1 | 2;
  /** 「FY2025 上半年」 */
  long: string;
}

export interface HalfRow {
  id: string;
  label: string;
  unit: MetricUnit;
  /** One value and one change (against the same half a year earlier) per period, oldest first. */
  values: (number | null)[];
  changes: ChangeResult[];
  /** The value is the filed year minus its filed first half, not a figure the company printed. */
  derived: boolean[];
}

export interface HalfReport {
  periods: HalfPeriod[];
  rows: Record<StatementId, HalfRow[]>;
  /** The newest period with revenue, operating income or net income. */
  latest: number;
}

interface Column { values: (number | null)[]; derived: boolean[] }
type RowDef = { id: string; label: string; unit?: MetricUnit; fields: readonly RawField[]; of?: (values: (number | null)[]) => number | null };
const raw = (field: RawField, label = FIELD_LABELS[field]): RowDef => ({ id: field, label, fields: [field] });
const ROWS: Record<StatementId, readonly RowDef[]> = {
  income: [
    raw('revenue'), raw('costOfRevenue'), raw('grossProfit'), raw('operatingIncome', '營業利益'), raw('pretaxIncome'), raw('taxProvision'),
    raw('netIncome', '淨利'),
    { id: 'eps', label: '稀釋 EPS', unit: 'eps', fields: ['epsDiluted'] },
    { id: 'epsBasic', label: '基本 EPS', unit: 'eps', fields: ['epsBasic'] },
    raw('interestExpense'),
  ],
  balance: [raw('cash'), raw('totalAssets'), raw('totalDebt'), raw('equity')],
  cashflow: [
    raw('operatingCashFlow'), raw('capex'),
    { id: 'fcf', label: '自由現金流', fields: ['operatingCashFlow', 'capex'], of: ([cash, spent]) => (cash == null || spent == null ? null : cash - spent) },
    raw('dividendsPaid'), raw('buybacks'),
  ],
};
const PROFIT_FIELDS: readonly RawField[] = ['revenue', 'operatingIncome', 'netIncome'];
/** Lines whose two halves add up to the year. Per-share figures do not, and interest is defined differently too often. */
const INCOME_FLOWS: readonly RawField[] = ['revenue', 'costOfRevenue', 'grossProfit', 'operatingIncome', 'pretaxIncome', 'taxProvision', 'netIncome'];
const CASH_FLOWS: readonly RawField[] = ['operatingCashFlow', 'capex', 'dividendsPaid', 'buybacks'];
/** A second half this far from the first one in sales points to another definition or a restated year, not to business. */
const SALES_RANGE = [0.4, 2.5] as const;

/** Second-half amounts of the year that ends at `end`: the year as filed minus the first half as filed. */
function secondHalf(history: FinancialHistory, first: (field: RawField) => number | null, filed: (field: RawField) => number | null, end: string): Partial<Record<RawField, number>> {
  const { annual } = history;
  const year = annual.end.findIndex((date) => Math.abs(daysBetween(date, end)) <= 7);
  if (year < 0) return {};
  const differences = (fields: readonly RawField[]) => {
    const found: Partial<Record<RawField, number>> = {};
    for (const field of fields) {
      const whole = annual.values[field][year], half = first(field);
      if (whole != null && half !== null && (annual.fieldSrc?.[year]?.[field] ?? annual.src[year]) === 'sec') found[field] = whole - half;
    }
    // A line the company does print for the half has to agree, else the year and the halves do not share one definition.
    const agrees = fields.every((field) => {
      const own = filed(field), derived = found[field];
      return own === null || derived === undefined || Math.abs(own - derived) <= Math.abs(own) * 0.01;
    });
    return agrees ? found : {};
  };
  const income = differences(INCOME_FLOWS), cash = differences(CASH_FLOWS);
  const sales = income.revenue, before = first('revenue');
  const consistent = (income.costOfRevenue ?? 0) >= 0
    && (sales === undefined || !before || (sales / before >= SALES_RANGE[0] && sales / before <= SALES_RANGE[1]));
  for (const field of CASH_FLOWS) if (field !== 'operatingCashFlow' && (cash[field] ?? 0) < 0) delete cash[field];
  return { ...(consistent ? income : {}), ...cash };
}

/** The half-year statements of an issuer, or null when the file holds none with results. */
export function halfReport(history: FinancialHistory): HalfReport | null {
  const filed = history.halfYear;
  if (!filed) return null;
  const at = (index: number) => (field: RawField) => (index < 0 ? null : filed.values[field]?.[index] ?? null);
  type Entry = { end: string; fy: number; half: 1 | 2; filed: number; derived: Partial<Record<RawField, number>> };
  const entries: Entry[] = filed.end.map((end, index) => ({ end, fy: filed.fy[index]!, half: filed.half[index]!, filed: index, derived: {} }));
  for (const first of entries.filter((entry) => entry.half === 1)) {
    const end = history.annual.end.find((date) => { const days = daysBetween(first.end, date); return days >= 170 && days <= 195; });
    if (!end) continue;
    const second = entries.find((entry) => entry.half === 2 && Math.abs(daysBetween(entry.end, end)) <= 7);
    const derived = secondHalf(history, at(first.filed), at(second?.filed ?? -1), end);
    if (second) second.derived = derived;
    else if (Object.keys(derived).length) entries.push({ end, fy: first.fy, half: 2, filed: -1, derived });
  }
  entries.sort((a, b) => a.end.localeCompare(b.end));
  const column = (field: RawField): Column => {
    const own = entries.map((entry) => at(entry.filed)(field));
    return { values: own.map((value, index) => value ?? entries[index]!.derived[field] ?? null), derived: own.map((value, index) => value === null && entries[index]!.derived[field] !== undefined) };
  };
  const ends = entries.map(({ end }) => end);
  const results = PROFIT_FIELDS.map(column);
  const latest = Math.max(-1, ...ends.map((_, index) => (results.some(({ values }) => values[index] !== null) ? index : -1)));
  if (latest < 0) return null;
  const build = ({ id, label, unit = 'money', fields, of }: RowDef): HalfRow[] => {
    const inputs = fields.map(column);
    const values = ends.map((_, index) => (of ? of(inputs.map((input) => input.values[index]!)) : inputs[0]!.values[index]!));
    const derived = values.map((value, index) => value !== null && inputs.some((input) => input.derived[index]));
    return values.every((value) => value === null) ? [] : [{ id, label, unit, values, derived, changes: values.map((_, index) => yoy(values, ends, index, unit, id)) }];
  };
  return {
    periods: entries.map(({ end, fy, half }) => ({ end, fy, half, long: `FY${fy} ${half === 1 ? '上' : '下'}半年` })),
    rows: { income: ROWS.income.flatMap(build), balance: ROWS.balance.flatMap(build), cashflow: ROWS.cashflow.flatMap(build) },
    latest,
  };
}

/** True when the file holds single-quarter results, so the half-years are history beside them, not in their place. */
export const hasQuarterResults = (history: FinancialHistory): boolean =>
  PROFIT_FIELDS.some((field) => history.quarterly.values[field].some((value) => value !== null));
