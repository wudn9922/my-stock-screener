import type { GrowthFile } from '../../fundamentals/GrowthProvider';
import type { ambushPreset, FilterAvailability, FilterState, FundamentalKind } from '../../pages/screenerFilters';

/**
 * Screener filter editor: a bottom sheet on phones (drag the handle down to close) and a right-hand
 * drawer on wider screens. Edits a draft; 「套用」 hands it back. Conditions the current rows cannot
 * use are replaced by a short explanation instead of controls.
 */
export interface FilterSheetProps {
  open: boolean;
  market: 'TW' | 'US';
  groupName: string;
  /** At least one row uses its saved smallest fixed SMA instead of EMA20. */
  hasFixedMAs?: boolean;
  value: FilterState;
  availability: FilterAvailability;
  /** Rows the draft would show (group rows, text search included). */
  countFor: (state: FilterState) => number | null;
  /** Unverified valuation draft: loading, source failure, or unavailable comparison data. */
  valuationStatusFor: (state: FilterState) => string | null;
  retryPe?: () => void;
  retryPeRiver?: () => void;
  growth: GrowthFile | null | undefined;
  growthLoading: boolean;
  monthlyRevenueNotice?: string | null;
  insiderNotice?: string | null;
  foreignNotice?: string | null;
  /** Close date of the chart-pattern list. */
  patternsAsOf?: string;
  /** How many of the group's rows have the data a growth condition needs (the rest are excluded, or kept with `nd:keep`). */
  coverage: (kind: FundamentalKind | 'accel' | 'accelY' | 'streak', periods: number, includeTurn: boolean) => { covered: number; total: number };
  /** The draft uses a fundamental condition: load the growth file. */
  onNeedGrowth: () => void;
  /** Shortest 52-week window among the rows when it is not a full year yet. */
  shortHighWindow: number | null;
  onApply: (state: FilterState) => void;
  /** One-tap 「潛伏」 preset: the page applies the conditions, sorts by RS 百分位 and closes the sheet. */
  onPreset: (preset: ReturnType<typeof ambushPreset>) => void;
  onClose: () => void;
}

type TermEdit = { text: string; invalid: boolean };
export type TermEdits = Record<string, Record<string, TermEdit>>;
export interface TermEditor {
  value: TermEdit | undefined;
  change: (edit: TermEdit) => void;
  clear: () => void;
}

export interface FilterSectionProps extends Pick<FilterSheetProps, 'market' | 'availability'> {
  draft: FilterState;
  update: (patch: Partial<FilterState>) => void;
  termEditor: (scope: string, field?: string) => TermEditor;
}
