import type { GroupItem, ReportGroup } from "../report/schema";
import {
  getMarketProfile,
  sessionDate,
  type Bar,
} from "../market-data/MarketDataProvider";
import type { ScreenerSnapshot } from "../report/screenerHistory";
import { universeMarketOf } from "../report/universe";
import {
  activeChips,
  applyFilters,
  EMPTY_FILTERS,
  filterAvailability,
  growthQualityAvailability,
  type FilterContext,
  type FilterState,
  type FilterChip,
} from "./screenerFilters";
import { itemsForView, type StatusView } from "./screenerItems";

export type ChangeKind = "entered" | "retained" | "left" | "unavailable";
export const CHANGE_LABELS: Record<ChangeKind, string> = {
  entered: "新進入",
  retained: "持續符合",
  left: "已離開",
  unavailable: "觀測不足",
};
/** A newly split/adjusted series must not be compared with a frozen pre-split close. */
export function snapshotReferenceBars(
  item: GroupItem | undefined,
  bars: Bar[],
): Bar[] {
  if (!item?.asOf || item.close === null || item.close <= 0) return [];
  const profile = getMarketProfile(item.symbol);
  const aligned = bars.filter(
    (bar) => sessionDate(bar.time, profile) <= item.asOf!,
  );
  const last = aligned.at(-1);
  if (
    !last ||
    sessionDate(last.time, profile) !== item.asOf ||
    !Number.isFinite(last.close) ||
    Math.abs(last.close - item.close) > Math.max(0.0001, item.close * 0.000001)
  )
    return [];
  return aligned;
}
export function snapshotItems(
  snapshot: ScreenerSnapshot | undefined,
  group: string,
  view: StatusView,
  query: string,
): GroupItem[] {
  if (!snapshot) return [];
  const items = universeMarketOf(group)
    ? snapshot.market.items
    : (snapshot.groups.find((entry) => entry.key === group)?.items ?? []);
  const text = query.trim().toLocaleLowerCase();
  return itemsForView(items, view).filter(
    (item) =>
      !text || `${item.symbol} ${item.name}`.toLocaleLowerCase().includes(text),
  );
}
function onlyCondition(filters: FilterState, chip: FilterChip): FilterState {
  const one = {
    ...EMPTY_FILTERS,
    tr: [],
    turn: filters.turn,
    keepMissing: filters.keepMissing,
  } as FilterState;
  if (chip.id.startsWith("tr:"))
    one.tr = filters.tr.filter((flag) => chip.id === `tr:${flag}`);
  else if (chip.id.startsWith("growth:"))
    one.extraGates = [filters.extraGates![Number(chip.id.split(":")[1])]];
  else Object.assign(one, { [chip.key]: filters[chip.key] });
  return one;
}
interface ComparisonSide {
  items: GroupItem[];
  context: FilterContext;
  // undefined = full universe; null = report snapshot did not include this group.
  group?: ReportGroup | null;
  // A valid universe row reveals a filter change, not the scan's internal decision.
  referenceItems?: readonly GroupItem[];
}

export function groupObservationDate(group: ReportGroup | null) {
  return group?.asOf ?? group?.items.reduce<string | null>(
    (last, item) => item.asOf && (!last || item.asOf > last) ? item.asOf : last, null,
  ) ?? null;
}

export function snapshotDateQualifier(date: string, group: string, asOf: string | null | undefined, known: boolean) {
  if (universeMarketOf(group) || asOf === date || !known) return '';
  return asOf
    ? '（所選群組仍為 ' + asOf.slice(5).replace('-', '/') + '；有當日行情快照）'
    : '（有所選日期行情，未收錄所選群組名單）';
}

export function compareScreenerResults(
  previous: ComparisonSide,
  next: ComparisonSide,
  filters: FilterState,
) {
  const errors: string[] = [];
  for (const [side, label] of [[previous, "基準日"], [next, "比較日"]] as const) {
    if (side.group === undefined) continue;
    const date = groupObservationDate(side.group);
    const market = side.context.market === "US" ? "美股" : "台股";
    if (!date) errors.push(`${label}沒有${market}當日名單，無法比較`);
    else if (date !== side.context.asOf)
      errors.push(`${label}的${market}名單仍是 ${date} 的資料，無法比較`);
  }
  if (errors.length) return { error: errors.join("；"), rows: [], nearMisses: [] };
  const chips = activeChips(filters, undefined, next.context.market).filter((chip) => chip.id !== "turn");
  const sides = [previous, next].map((side) => ({
    ...side,
    observed: side.items.filter(
      (item) => item.status !== "failed" && item.asOf === side.context.asOf,
    ),
  }));
  const unavailable = sides.flatMap((side) => {
    if (side.group?.kind === "scan" && !side.items.length) return [];
    const availability = filterAvailability(side.observed, side.context);
    // Keep the existing conservative check for numeric historical comparisons;
    // quality exclusions use the same source/unknown policy as the core evaluator.
    if (filters.fq || filters.fqeps)
      Object.assign(availability, growthQualityAvailability(side.observed, side.context));
    return activeChips(filters, availability, side.context.market)
      .filter((chip) => chip.id !== "turn" && chip.unavailable)
      .map((chip) => `${chip.label}：${chip.unavailable}`);
  });
  if (unavailable.length)
    return { error: [...new Set(unavailable)].join("；"), rows: [], nearMisses: [] };
  const sets = sides.map((side) => {
    const observed = side.observed;
    return {
      // Absence is meaningful only in a dated list of scan hits. Don't infer an
      // exit from a failed row or one hidden by a search/status filter.
      hits: side.group?.kind === "scan"
        ? new Set(side.group.items.map((item) => item.symbol)) : null,
      items: new Map(side.items.map((item) => [item.symbol, item])),
      observed: new Set(observed.map((item) => item.symbol)),
      passed: new Set(
        applyFilters(observed, filters, side.context).map(
          (item) => item.symbol,
        ),
      ),
      referenced: new Map(side.referenceItems?.filter(item => item.status !== 'failed' && item.asOf === side.context.asOf)
        .map(item => [item.symbol, item])),
      context: side.context,
      conditions: chips.map((chip) => ({
        label: chip.label,
        symbols: new Set(
          applyFilters(
            observed,
            onlyCondition(filters, chip),
            side.context,
          ).map((item) => item.symbol),
        ),
      })),
    };
  });
  const [before, after] = sets;
  const shortDate = (day: string | null | undefined) => day && /^\d{4}-\d{2}-\d{2}$/.test(day)
    ? `${Number(day.slice(5, 7))}/${Number(day.slice(8, 10))}` : day ?? '日期不明';
  const beforeDay = shortDate(before.context.asOf);
  const afterDay = shortDate(after.context.asOf);
  const symbols = new Set([...before.passed, ...after.passed]);
  const rows = [...symbols].sort().map((symbol) => {
    const was = before.passed.has(symbol),
      is = after.passed.has(symbol);
    const missingBefore = before.hits?.has(symbol) === false;
    const missingAfter = after.hits?.has(symbol) === false;
    const gap = (!before.observed.has(symbol) && !missingBefore)
      || (!after.observed.has(symbol) && !missingAfter);
    const kind: ChangeKind = gap
      ? "unavailable"
      : was && is
        ? "retained"
        : is
          ? "entered"
          : "left";
    const failedBefore = before.conditions
      .filter((test) => !test.symbols.has(symbol))
      .map((test) => test.label);
    const failedAfter = after.conditions
      .filter((test) => !test.symbols.has(symbol))
      .map((test) => test.label);
    const referenceFailures = (oldSide: typeof before, passesNow: typeof after) => {
      const row = oldSide.referenced.get(symbol);
      if (!row) return [];
      const available = filterAvailability([row], oldSide.context);
      if (filters.fq || filters.fqeps) Object.assign(available, growthQualityAvailability([row], oldSide.context));
      const observed = new Set(activeChips(filters, available, oldSide.context.market).filter(chip => !chip.unavailable).map(chip => chip.id));
      return chips.filter((chip, i) => observed.has(chip.id) && passesNow.conditions[i]?.symbols.has(symbol)
        && !applyFilters([row], { ...onlyCondition(filters, chip), keepMissing: false }, oldSide.context).length).map(chip => chip.label);
    };
    const changedBefore = missingBefore ? referenceFailures(before, after) : [];
    const changedAfter = missingAfter ? referenceFailures(after, before) : [];
    return {
      symbol,
      name: (after.items.get(symbol) ?? before.items.get(symbol))!.name,
      kind,
      reason: gap
        ? "其中一天沒有此股的有效觀測或未收錄，不判定為條件進出。"
        : kind === "retained"
          ? "兩日皆符合相同條件。"
          : kind === "entered"
            ? `${beforeDay} ${missingBefore ? "未入選掃描名單" + (changedBefore.length ? "（全市場快照確認本次篩選變為通過：" + changedBefore.join("、") + "）" : "（來源未提供落選條件）") : "未通過：" + failedBefore.join("、")}；${afterDay} ${after.hits ? "入選" : "通過"}。`
            : `${beforeDay} ${before.hits ? "入選" : "通過"}；${afterDay} ${missingAfter ? "未入選掃描名單" + (changedAfter.length ? "（全市場快照確認本次篩選變為未通過：" + changedAfter.join("、") + "）" : "（來源未提供落選條件）") : "未通過：" + failedAfter.join("、")}。`,
    };
  });
  // The union of hits omits stocks that fell short on both days. Only judge
  // observed comparison-day rows; absence from a scan is not a failed filter.
  const nearMisses = chips.length ? [...after.observed].flatMap((symbol) => {
    if (after.passed.has(symbol)) return [];
    const missed = after.conditions.filter(test => !test.symbols.has(symbol));
    if (missed.length !== 1) return [];
    return [{ symbol, name: after.items.get(symbol)!.name, condition: missed[0].label }];
  }) : [];
  return { error: null, rows, nearMisses };
}
