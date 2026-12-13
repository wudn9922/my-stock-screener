import { INSIDER_CLUSTER_LABEL } from '../report/insiderBuys';
import { useEffect, useId, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { BarChart3, Check, ChevronDown, Layers3, Plus, SlidersHorizontal, Trash2, X } from 'lucide-react';
import { createPortal } from 'react-dom';
import { useDialogFocus } from './useDialogFocus';
import { formatDateTime, formatMarketVolume, marketVolumeUnit, marketVolumeValue } from './format';
import type { GrowthFile } from '../fundamentals/GrowthProvider';
import {
  AMBUSH_MIN_VOLUME_TW,
  AMBUSH_MIN_TURNOVER_US,
  AMBUSH_PRESET_LABEL,
  EMPTY_FILTERS,
  GROWTH_PRESETS,
  QUARTER_PRESETS,
  SHARE_DEFAULT,
  SHARE_PRESETS,
  TREND_FLAGS,
  TREND_LABELS,
  VOLUME_PRESETS,
  VOLATILITY_FILTERS,
  VOLATILITY_EDITOR_BOUNDS,
  SHARE_VOLUME_PRESETS,
  AMOUNT_PRESETS,
  amountUnit,
  amountThresholdOf,
  formatAmount,
  YEAR_PRESETS,
  activeChips,
  ambushPreset,
  enoughPeriods,
  formatRange,
  peRangeOf,
  peRiverRangeOf,
  PE_RIVER_PRESETS,
  gateCountText,
  gateSentence,
  isCustomVolume,
  needsGrowth,
  removeFilter,
  serializeFilters,
  toggleVolume,
  volumeThresholdOf,
  trendFlagUnavailable,
  type ChipId,
  type FilterAvailability,
  type FilterRange,
  type FilterState,
  type FundamentalKind,
  type GrowthGate,
  type ExtraGrowthGate,
  type YearGate,
} from '../pages/screenerFilters';
import './filter-sheet.css';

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
  insiderAsOf?: string;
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

const DIALOG_ID = 'screener-filters';
const MA_SLIDER_LIMIT = 20;
function Hint({ children, title = '說明' }: { children: ReactNode; title?: string }) {
  return <details className="fs-details fs-help"><summary>{title}</summary><div className="fs-hint">{children}</div></details>;
}

function Section({ title, hint, unavailable, notice, children }: { title: string; hint?: ReactNode; unavailable?: string | null; notice?: string | null; children: ReactNode }) {
  return (
    <section className={`fs-section ${unavailable ? 'is-unavailable' : ''}`} aria-label={title}>
      <h3 className="fs-section-title">{title}</h3>
      {notice && <p className="fs-hint fs-coverage">{notice}</p>}
      {unavailable ? <p className="fs-unavailable">{unavailable}</p> : children}
      {hint && !unavailable && <Hint title={`${title}說明`}>{hint}</Hint>}
    </section>
  );
}

interface ChoiceOption<T extends number> {
  value: T | null;
  label: string;
  /** Not offered: no row of this group has the data (the applied option stays clickable). */
  disabled?: boolean;
  title?: string;
}

/** Single-choice toggle chips; `null` is the 「不限」 option. */
function Choice<T extends number>({
  label,
  options,
  value,
  onChange,
  compact = false,
}: {
  label: string;
  options: readonly ChoiceOption<T>[];
  value: T | null;
  onChange: (value: T | null) => void;
  /** Tighter chips so a row of six short options fits one line on a phone. */
  compact?: boolean;
}) {
  return (
    <div className={compact ? 'fs-chips compact' : 'fs-chips'} role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={String(option.value)}
          type="button"
          className={`fs-chip ${option.value === value ? 'active' : ''}`}
          aria-pressed={option.value === value}
          disabled={option.disabled}
          title={option.title}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

/** Two overlaid range inputs; an end at the slider limit means 「不限」. */
function RangeSlider({ label, value, onChange }: { label: string; value: FilterRange | undefined; onChange: (value: FilterRange | undefined) => void }) {
  const limit = MA_SLIDER_LIMIT;
  const low = Math.max(-limit, Math.min(limit, value?.min ?? -limit));
  const high = Math.max(-limit, Math.min(limit, value?.max ?? limit));
  const set = (min: number, max: number) => {
    const next = { min: min <= -limit ? null : min, max: max >= limit ? null : max };
    onChange(next.min === null && next.max === null ? undefined : next);
  };
  const percent = (n: number) => ((n + limit) / (2 * limit)) * 100;
  const text = value ? formatRange(value) : '不限';
  return (
    <div className="fs-range">
      <div className="fs-range-head">
        <span>{label}</span>
        <b className={value ? 'set' : ''}>{text}</b>
      </div>
      <div className="fs-range-track">
        <span className="fs-range-zero" style={{ left: `${percent(0)}%` }} aria-hidden="true" />
        <span
          className={`fs-range-fill ${value ? 'set' : ''}`}
          style={{ left: `${percent(low)}%`, right: `${100 - percent(high)}%` }}
          aria-hidden="true"
        />
        <input
          type="range"
          min={-limit}
          max={limit}
          step={1}
          value={low}
          // Overlapping thumbs on the right half: the lower bound must stay reachable.
          style={low >= high && low > 0 ? { zIndex: 2 } : undefined}
          aria-label={`${label} 下限`}
          aria-valuetext={low <= -limit ? '不限' : `${low}%`}
          onChange={(event) => set(Math.min(Number(event.target.value), high), high)}
        />
        <input
          type="range"
          min={-limit}
          max={limit}
          step={1}
          value={high}
          aria-label={`${label} 上限`}
          aria-valuetext={high >= limit ? '不限' : `${high}%`}
          onChange={(event) => set(low, Math.max(Number(event.target.value), low))}
        />
      </div>
      <div className="fs-range-scale" aria-hidden="true">
        <span>≤−{limit}%</span>
        <span>0</span>
        <span>≥+{limit}%</span>
      </div>
    </div>
  );
}

type GateKey = 'eps' | 'rev' | 'epsY' | 'revY';
/** The terms of one growth block: how many periods, and the 成長佔比 P. Kept while its threshold is 「不限」. */
interface GateTerms {
  periods: number;
  share: number;
}
type GateTermsMap = Record<GateKey, GateTerms>;
const isAnnualGate = (key: GateKey) => key === 'epsY' || key === 'revY';
const termsOf = (state: FilterState): GateTermsMap => ({
  eps: { periods: state.eps?.quarters ?? 1, share: state.eps?.share ?? SHARE_DEFAULT },
  rev: { periods: state.rev?.quarters ?? 1, share: state.rev?.share ?? SHARE_DEFAULT },
  epsY: { periods: state.epsY?.years ?? 1, share: state.epsY?.share ?? SHARE_DEFAULT },
  revY: { periods: state.revY?.years ?? 1, share: state.revY?.share ?? SHARE_DEFAULT },
});
/** The gate a block applies once it has a threshold. */
const gateFor = (key: GateKey, terms: GateTerms, min: number): GrowthGate | YearGate =>
  isAnnualGate(key) ? { years: terms.periods, min, share: terms.share } : { quarters: terms.periods, min, share: terms.share };
/** Presets plus the applied count when a link carries another one (sorted, unique). */
const countsWith = (presets: readonly number[], current: number | null): number[] =>
  [...new Set([...presets, ...(current !== null ? [current] : [])])].sort((a, b) => a - b);
/**
 * A choice no row can cover (e.g. 10 years of Taiwan annual data, which has three) is disabled with the reason,
 * unless it is the applied one. `covered` null = the growth data is still loading: nothing is disabled yet.
 */
const coverageChoice = (value: number, current: number | null, label: string, covered: number | null, reason: string): ChoiceOption<number> => {
  const none = covered === 0;
  return { value, label, disabled: none && value !== current, title: none ? reason : undefined };
};
/** Period choices of a growth block (quarters or years), with the rows that have enough of them. */
function periodChoices(unit: '季' | '年', current: number, covered: ((count: number) => number) | null): ChoiceOption<number>[] {
  const presets = unit === '季' ? QUARTER_PRESETS : YEAR_PRESETS;
  return countsWith(presets, current).map((count) =>
    coverageChoice(
      count,
      current,
      count === 1 ? `最近 1 ${unit}` : `近 ${count} ${unit}`,
      covered ? covered(count) : null,
      `本群組沒有足夠 ${enoughPeriods(count)} ${unit}財報資料的股票`,
    ),
  );
}
const upperBoundOptions = (presets: readonly number[]): ChoiceOption<number>[] => [
  { value: null, label: '不限' },
  ...presets.map((preset) => ({ value: preset, label: `≤${preset}%` })),
];
const GROWTH_OPTIONS: { value: number | null; label: string }[] = [
  { value: null, label: '不限' },
  ...GROWTH_PRESETS.map((preset) => ({ value: preset, label: `≥${preset}%` })),
];
const SHARE_OPTIONS: ChoiceOption<number>[] = SHARE_PRESETS.map((share) => ({
  value: share,
  label: `${share}%`,
  title: share === SHARE_DEFAULT ? '每一期都要成長（預設）' : `有資料的期數中至少 ${share}% 要成長`,
}));
/** Where each market's growth numbers come from (build_growth.py's source order). */
const GROWTH_SOURCE_TEXT: Record<'TW' | 'US', string> = {
  TW: '公開資訊觀測站／證交所・櫃買中心 OpenAPI 綜合損益表（官方）與 FinMind 歷史財報（源自公開資訊觀測站，約 10 年，全部上市櫃），缺的才用 Yahoo 財報',
  US: 'SEC 財報（companyfacts）與 SEC XBRL frames（全市場），其次為 Yahoo 財報／Yahoo 季資料（S&P 500）',
};

type TermEdit = { text: string; invalid: boolean };
type TermEdits = Record<string, Record<string, TermEdit>>;
interface TermEditor {
  value: TermEdit | undefined;
  change: (edit: TermEdit) => void;
  clear: () => void;
}

/**
 * A typed number of a growth term (periods, threshold or share). Only a valid value is committed; partial input such
 * as `-` stays on screen with the hint. An empty threshold is 「不限」 (`allowEmpty`).
 */
function TermInput({
  label,
  value,
  unit,
  min,
  max,
  integer = false,
  allowEmpty = false,
  hint,
  editor,
  onCommit,
}: {
  label: string;
  value: number | null;
  unit: string;
  min: number;
  max: number;
  integer?: boolean;
  allowEmpty?: boolean;
  hint: string;
  editor: TermEditor;
  onCommit: (value: number | null) => void;
}) {
  const errorId = useId();
  const text = editor.value?.text ?? (value === null ? '' : String(value));
  const invalid = editor.value?.invalid ?? false;
  const parse = (raw: string): { ok: true; value: number | null } | { ok: false } => {
    const trimmed = raw.trim();
    if (trimmed === '') return allowEmpty ? { ok: true, value: null } : { ok: false };
    const number = Number(trimmed);
    if (!Number.isFinite(number) || (integer && !Number.isInteger(number)) || number < min || number > max) return { ok: false };
    return { ok: true, value: number };
  };
  return (
    <label className={`fs-term-input ${invalid ? 'is-invalid' : ''}`}>
      <input
        type="text"
        inputMode="decimal"
        enterKeyHint="done"
        placeholder={allowEmpty ? '不限' : undefined}
        value={text}
        aria-label={label}
        aria-invalid={invalid}
        aria-describedby={invalid ? errorId : undefined}
        onChange={(event) => {
          const next = event.target.value.replace(/[^\d.+-]/g, '').slice(0, 7);
          const parsed = parse(next);
          editor.change({ text: next, invalid: !parsed.ok });
          if (parsed.ok && parsed.value !== value) onCommit(parsed.value);
        }}
      />
      <span className="fs-unit">{unit}</span>
      {invalid && <span id={errorId} className="fs-term-error">{hint}</span>}
    </label>
  );
}

/** One growth block (EPS or revenue, quarterly or annual): periods, threshold X, 成長佔比 P, and the rule in words. */
function GrowthGateBlock({
  title,
  unit,
  subject,
  terms,
  gate,
  blocked,
  note,
  coverageSummary,
  coveredOf,
  termEditor,
  onTerms,
  onMin,
  onRemove,
  allowUnlimited = true,
}: {
  title: string;
  unit: '季' | '年';
  /** The indicator in the sentence, e.g. 「EPS 年增」. */
  subject: string;
  terms: GateTerms;
  /** The applied gate (null while its threshold is 「不限」). */
  gate: GrowthGate | YearGate | null;
  blocked: string | null;
  note: string | null;
  coverageSummary: string | null;
  /** Rows with enough periods for a period count (null while loading). */
  coveredOf: ((count: number) => number) | null;
  termEditor: (field: 'periods' | 'min' | 'share') => TermEditor;
  onTerms: (patch: Partial<GateTerms>) => void;
  onMin: (min: number | null) => void;
  onRemove?: () => void;
  allowUnlimited?: boolean;
}) {
  if (blocked)
    return (
      <div className="fs-block" role="group" aria-label={title}>
        <div className="fs-sub">{title}</div>
        <p className="fs-unavailable">{blocked}</p>
      </div>
    );
  const maxPeriods = unit === '季' ? 12 : 10;
  const { periods, share } = terms;
  const min = gate?.min ?? null;
  const periodInput = termEditor('periods');
  const minInput = termEditor('min');
  const shareInput = termEditor('share');
  return (
    <div className={`fs-block fs-gate-card ${gate ? 'is-active' : ''}`} role="group" aria-label={title}>
      <div className="fs-gate-head">
        <div className="fs-sub">{title}{gate && <span className="fs-enabled"><Check size={12} />已啟用</span>}</div>
        {onRemove && <button type="button" className="icon-button fs-remove" aria-label={`移除${title}`} onClick={onRemove}><Trash2 size={16} /></button>}
      </div>
      <div className="fs-term">
        <span className="fs-term-name">期數</span>
        <Choice label={`${title} · 期數`} value={periods} onChange={(count) => { periodInput.clear(); onTerms({ periods: count ?? 1 }); }} options={periodChoices(unit, periods, coveredOf)} compact />
        <TermInput
          label={`${title} · 期數（${unit}）`}
          value={periods}
          unit={unit}
          min={1}
          max={maxPeriods}
          integer
          editor={periodInput}
          hint={`請輸入 1–${maxPeriods} 的整數`}
          onCommit={(count) => count !== null && onTerms({ periods: count })}
        />
      </div>
      <div className="fs-term">
        <span className="fs-term-name">成長幅度</span>
        <Choice label={`${title} · 幅度`} value={min} onChange={(next) => { minInput.clear(); onMin(next); }} options={allowUnlimited ? GROWTH_OPTIONS : GROWTH_OPTIONS.filter((option) => option.value !== null)} compact />
        <TermInput
          label={`${title} · 幅度 X（%）`}
          value={min}
          unit="%"
          min={-10000}
          max={10000}
          allowEmpty={allowUnlimited}
          editor={minInput}
          hint={allowUnlimited ? '請輸入數字（可負數、小數），留空即不限' : '請輸入數字（可負數、小數）'}
          onCommit={onMin}
        />
      </div>
      <div className="fs-term">
        <span className="fs-term-name">成長期數佔比</span>
        <Choice label={`${title} · 成長佔比`} value={share} onChange={(next) => { shareInput.clear(); onTerms({ share: next ?? SHARE_DEFAULT }); }} options={SHARE_OPTIONS} compact />
        <TermInput
          label={`${title} · 成長佔比 P（%）`}
          value={share}
          unit="%"
          min={1}
          max={SHARE_DEFAULT}
          editor={shareInput}
          hint="請輸入 1–100（預設 100＝每一期都要成長）"
          onCommit={(next) => next !== null && onTerms({ share: next })}
        />
      </div>
      {gate ? (
        <>
          <p className="fs-rule">{gateSentence(subject, unit, periods, gate.min, share)}</p>
          <details className="fs-details"><summary>計算方式與資料涵蓋</summary><p className="fs-hint">
            每一期 YoY ≥ {Number(gate.min.toFixed(2))}% 記為成長，低於則為衰退；{gateCountText(periods, share)}即通過（{periods} {unit}皆有資料時）。
            缺資料的期數不計入；有資料的期數不足 {enoughPeriods(periods)} 期時依「資料不足時排除」處理。
          </p>{note && <p className="fs-hint fs-coverage">{note}</p>}</details>
        </>
      ) : (
        <Hint title="啟用條件說明">選擇或輸入幅度 X 後才會套用，期數與成長佔比 P 會保留。</Hint>
      )}
      {!gate && note && <Hint title="資料涵蓋">{note}</Hint>}
      {gate && coverageSummary && <Hint title="資料涵蓋摘要">{coverageSummary}</Hint>}
    </div>
  );
}

/** A block that opens with a button (aria-expanded). Closed by default; its applied conditions stay visible in the head. */
function Disclosure({
  id,
  title,
  count,
  summary,
  children,
}: {
  id: string;
  title: string;
  /** Applied conditions in the block (shown as a count in the head). */
  count: number;
  summary: string | null;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="fs-disclosure">
      <button type="button" className="fs-disclosure-head" aria-expanded={open} aria-controls={id} onClick={() => setOpen((value) => !value)}>
        <span className="fs-disclosure-title">{title}</span>
        <span className="fs-disclosure-end">
          {count > 0 && <span className="fs-disclosure-count">已啟用 {count} 項</span>}
          <ChevronDown size={18} aria-hidden="true" className={`fs-chevron ${open ? 'open' : ''}`} />
        </span>
      </button>
      {!open && count > 0 && summary && <p className="fs-hint fs-disclosure-summary">{summary}</p>}
      <div id={id} className="fs-disclosure-body" hidden={!open}>
        {children}
      </div>
    </div>
  );
}

export function FilterSheet(props: FilterSheetProps) {
  const { open, market, value, availability, growth, growthLoading, onNeedGrowth, onClose } = props;
  const [draft, setDraft] = useState<FilterState>(value);
  const [volumeText, setVolumeText] = useState(value.vol === null ? '' : String(marketVolumeValue(value.vol, market)));
  const [amountText, setAmountText] = useState(value.amt == null ? '' : String(value.amt / 1_000_000));
  const [peLower, setPeLower] = useState(String(value.pe?.min ?? ''));
  const [peUpper, setPeUpper] = useState(String(value.pe?.max ?? ''));
  const [perLower, setPerLower] = useState(String(value.per?.min ?? ''));
  const [perUpper, setPerUpper] = useState(String(value.per?.max ?? ''));
  const [monthlyCount, setMonthlyCount] = useState(value.mrev?.months ?? 3);
  const [terms, setTerms] = useState<GateTermsMap>(() => termsOf(value));
  const [termEdits, setTermEdits] = useState<TermEdits>({});
  const [category, setCategory] = useState<'all' | 'technical' | 'fundamental'>('all');
  const sheetRef = useRef<HTMLDivElement>(null);
  const backdropRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; y: number; dy: number } | null>(null);
  // Each opening starts from the applied conditions.
  useEffect(() => {
    if (!open) return;
    setDraft(value);
    setVolumeText(value.vol === null ? '' : String(marketVolumeValue(value.vol, market)));
    setAmountText(value.amt == null ? '' : String(value.amt / 1_000_000));
    setPeLower(String(value.pe?.min ?? ''));
    setPeUpper(String(value.pe?.max ?? ''));
    setPerLower(String(value.per?.min ?? ''));
    setPerUpper(String(value.per?.max ?? ''));
    setTerms(termsOf(value));
    setTermEdits({});
    setMonthlyCount(value.mrev?.months ?? 3);
  }, [open]);
  useDialogFocus(open, DIALOG_ID);
  useEffect(() => {
    if (!open) return;
    const viewport = window.visualViewport;
    const resize = () => {
      const backdrop = backdropRef.current;
      if (!backdrop) return;
      const height = viewport?.height ?? window.innerHeight;
      backdrop.style.height = `${height}px`;
      backdrop.classList.toggle('fs-short', height <= 360);
      backdrop.style.top = `${viewport?.offsetTop ?? 0}px`;
      backdrop.style.bottom = 'auto';
    };
    resize();
    viewport?.addEventListener('resize', resize);
    viewport?.addEventListener('scroll', resize);
    window.addEventListener('resize', resize);
    return () => { viewport?.removeEventListener('resize', resize); viewport?.removeEventListener('scroll', resize); window.removeEventListener('resize', resize); };
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  }, [open, onClose]);
  const wantsGrowth = needsGrowth(draft);
  // The growth data is small; load it as soon as the sheet opens so the coverage notes can show real counts.
  useEffect(() => {
    if (open) onNeedGrowth();
  }, [open, onNeedGrowth]);
  const volumeUnit = marketVolumeUnit(market);
  const volumeInvalid = volumeThresholdOf(volumeText, market) === undefined;
  const amountInvalid = amountThresholdOf(amountText) === undefined;
  const amountCurrency = amountUnit(market);
  const peInvalid = peRangeOf(peLower, peUpper) === undefined;
  const perInvalid = peRiverRangeOf(perLower, perUpper) === undefined;
  // The last valid number stays in draft while typing, but must not stand in for an invalid edit.
  const invalidDraft = volumeInvalid || amountInvalid || peInvalid || perInvalid
    || Object.values(termEdits).some((group) => Object.values(group).some(({ invalid }) => invalid));
  const count = useMemo(() => (open && !invalidDraft ? props.countFor(draft) : null), [open, invalidDraft, draft, props.countFor]);
  if (!open) return null;

  const valuationDraftStatus = props.valuationStatusFor(draft);
  const update = (patch: Partial<FilterState>) => setDraft((previous) => ({ ...previous, ...patch }));
  const termEditor = (scope: string, field = 'min'): TermEditor => ({
    value: termEdits[scope]?.[field],
    change: (edit) => setTermEdits((previous) => ({ ...previous, [scope]: { ...previous[scope], [field]: edit } })),
    clear: () => setTermEdits((previous) => {
      const group = { ...previous[scope] };
      delete group[field];
      return { ...previous, [scope]: group };
    }),
  });
  const removeDraftFilter = (id: ChipId) => {
    const next = removeFilter(draft, id);
    const extras = draft.extraGates ?? [];
    setDraft(next);
    setTermEdits((previous) => {
      // Extra rules are renumbered after a removal. Move drafts with their rules, or to the primary
      // slot on promotion; otherwise removing a different rule could silently discard an invalid edit.
      const remaining = Object.fromEntries(Object.entries(previous).filter(([scope]) => scope !== id && !scope.startsWith('growth:')));
      (next.extraGates ?? []).forEach((entry, index) => {
        const edited = previous[`growth:${extras.indexOf(entry)}`];
        if (edited) remaining[`growth:${index}`] = edited;
      });
      if (id === 'eps' || id === 'rev' || id === 'epsY' || id === 'revY') {
        const promoted = previous[`growth:${extras.findIndex(({ kind }) => kind === id)}`];
        if (promoted) remaining[id] = promoted;
      }
      return remaining;
    });
    return next;
  };

  const setPeRange = (range: FilterRange | null) => {
    setPeLower(String(range?.min ?? ''));
    setPeUpper(String(range?.max ?? ''));
    update({ pe: range });
  };
  const editPeRange = (lower: string, upper: string) => {
    setPeLower(lower); setPeUpper(upper);
    const range = peRangeOf(lower, upper);
    if (range !== undefined) update({ pe: range });
  };
  const setPerRange = (range: FilterRange | null) => {
    setPerLower(String(range?.min ?? ''));
    setPerUpper(String(range?.max ?? ''));
    update({ per: range });
  };
  const editPerRange = (lower: string, upper: string) => {
    setPerLower(lower); setPerUpper(upper);
    const range = peRiverRangeOf(lower, upper);
    if (range !== undefined) update({ per: range });
  };
  const setShareVolume = (vol: number | null) => {
    setVolumeText(vol === null ? '' : String(marketVolumeValue(vol, market)));
    update({ vol });
  };
  const setGateMin = (key: GateKey, min: number | null) => update({ [key]: min === null ? null : gateFor(key, terms[key], min) });
  /** Periods or 成長佔比 of a block: kept for later, and applied at once when the block already has a threshold. */
  const setGateTerms = (key: GateKey, patch: Partial<GateTerms>) => {
    const next = { ...terms[key], ...patch };
    setTerms((previous) => ({ ...previous, [key]: next }));
    const gate = draft[key];
    if (gate) update({ [key]: gateFor(key, next, gate.min) });
  };
  const toggleTrend = (flag: (typeof TREND_FLAGS)[number]) =>
    setDraft((previous) => ({
      ...previous,
      tr: previous.tr.includes(flag) ? previous.tr.filter((f) => f !== flag) : TREND_FLAGS.filter((f) => f === flag || previous.tr.includes(f)),
    }));

  // Drag the handle down to dismiss; the pointer moves only touch the transform.
  const onHandleDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    drag.current = { id: event.pointerId, y: event.clientY, dy: 0 };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (sheetRef.current) sheetRef.current.style.transition = 'none';
  };
  const onHandleMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const state = drag.current;
    if (!state || state.id !== event.pointerId || !sheetRef.current) return;
    state.dy = Math.max(0, event.clientY - state.y);
    sheetRef.current.style.transform = `translateY(${state.dy}px)`;
  };
  const onHandleUp = () => {
    const state = drag.current;
    drag.current = null;
    if (!state || !sheetRef.current) return;
    sheetRef.current.style.transition = '';
    if (state.dy > 90) onClose();
    else sheetRef.current.style.transform = '';
  };

  const growthDate = growth?.generatedAt ? formatDateTime(growth.generatedAt, false) : null;
  const growthPending = growth === undefined || growthLoading;
  // Nothing at all to filter on (data missing, or none of the rows has any): one explanation for the whole block.
  const fundamentalsBlocked =
    !growthPending && availability.eps && availability.rev && availability.epsY && availability.revY && availability.accel && availability.accelY
      ? availability.eps
      : null;
  const benchmark = market === 'US' ? 'S&P 500（SPY）' : '加權指數（^TWII）';
  const marketName = market === 'US' ? '美股' : '台股';
  /**
   * Coverage of one condition among this group's rows: a short count while it is not applied, and the
   * full 「僅涵蓋…其餘會被排除」 warning once it is (so a short financial history is never hidden).
   */
  /** While no streak is applied: how many rows have each number of years (the rest of the block explains the rule). */
  const streakCoverageLine = (() => {
    const { total } = props.coverage('streak', 1, draft.turn);
    const counts = YEAR_PRESETS.map((years) => `≥${years} 年 ${props.coverage('streak', years, draft.turn).covered.toLocaleString('en-US')}`);
    return `各年數涵蓋檔數：${counts.join(' · ')} 檔（共 ${total.toLocaleString('en-US')} 檔）`;
  })();
  const coverageText = (kind: FundamentalKind | 'accel' | 'accelY' | 'streak', count: number, applied: boolean) => {
    if (growth === undefined) return growthLoading ? '基本面資料載入中…' : null;
    if (growthLoading) return '基本面資料載入中…';
    const { covered, total } = props.coverage(kind, count, draft.turn);
    if (!total) return null;
    const rest = total - covered;
    const percent = Math.round((covered / total) * 100);
    const unit = kind.endsWith('Y') || kind === 'streak' ? '年' : '季';
    const metric = kind.startsWith('eps') || kind === 'streak' ? 'EPS' : '營收';
    // A streak needs every one of its years (no gap); a growth block needs ceil(N / 2) of its N periods with data.
    const need =
      kind === 'accel' || kind === 'accelY'
        ? `最近 2 ${kind === 'accelY' ? '年' : '季'}的 EPS YoY`
        : kind === 'streak'
          ? `最近 ${count} 年每一年都有 ${metric} YoY`
          : `近 ${count} ${unit}中至少 ${enoughPeriods(count)} ${unit}的 ${metric} YoY`;
    const counts = `${covered.toLocaleString('en-US')} / ${total.toLocaleString('en-US')} 檔（${percent}%）`;
    if (!applied) return `${marketName}財報資料涵蓋 ${counts}，足以判斷：${need}。`;
    return `此條件僅涵蓋 ${counts} 有足夠財報歷史（${need}）；${
      rest
        ? `其餘 ${rest.toLocaleString('en-US')} 檔${draft.keepMissing ? '會保留（已關閉「資料不足時排除」）' : '會被排除（可到下方關閉「資料不足時排除」保留）'}。`
        : '沒有被排除的股票。'
    }`;
  };

  const gateBlock = (key: GateKey, title: string, unit: '季' | '年', subject: string) => {
    const blocked = growthPending ? null : availability[key];
    const coverageSummary = (periods: number) => {
      if (growthPending || blocked) return null;
      const { covered, total } = props.coverage(key, periods, draft.turn);
      return `${covered.toLocaleString('en-US')} / ${total.toLocaleString('en-US')} 檔有足夠財報資料${covered < total ? ` · 其餘${draft.keepMissing ? '保留' : '排除'}` : ''}`;
    };
    return (
      <div className="fs-gate-stack">
      <GrowthGateBlock
        title={title}
        unit={unit}
        subject={subject}
        terms={terms[key]}
        gate={draft[key]}
        blocked={blocked}
        note={blocked ? null : coverageText(key, terms[key].periods, draft[key] !== null)}
        coverageSummary={coverageSummary(terms[key].periods)}
        coveredOf={growthPending ? null : (periods) => props.coverage(key, periods, draft.turn).covered}
        termEditor={(field) => termEditor(key, field)}
        onTerms={(patch) => setGateTerms(key, patch)}
        onMin={(min) => setGateMin(key, min)}
        onRemove={draft[key] ? () => {
          const next = removeDraftFilter(key);
          setTerms((previous) => ({ ...previous, [key]: termsOf(next)[key] }));
        } : undefined}
      />
      {(draft.extraGates ?? []).map((entry, index) => {
        if (entry.kind !== key) return null;
        const { gate } = entry;
        const extraTerms = { periods: 'years' in gate ? gate.years : gate.quarters, share: gate.share };
        const extraTitle = `${title} · 條件 ${1 + (draft.extraGates ?? []).slice(0, index + 1).filter((item) => item.kind === key).length}`;
        const replace = (nextGate: GrowthGate | YearGate | null) => {
          if (!nextGate) removeDraftFilter(`growth:${index}`);
          else update({ extraGates: (draft.extraGates ?? []).map((item, i) => i === index ? { kind: key, gate: nextGate } as ExtraGrowthGate : item) });
        };
        return <GrowthGateBlock
          key={`${key}:${index}`}
          title={extraTitle}
          unit={unit}
          subject={subject}
          terms={extraTerms}
          gate={gate}
          blocked={null}
          note={coverageText(key, extraTerms.periods, true)}
          coverageSummary={coverageSummary(extraTerms.periods)}
          coveredOf={growthPending ? null : (periods) => props.coverage(key, periods, draft.turn).covered}
          termEditor={(field) => termEditor(`growth:${index}`, field)}
          onTerms={(patch) => replace(gateFor(key, { ...extraTerms, ...patch }, gate.min))}
          onMin={(min) => replace(min === null ? null : gateFor(key, extraTerms, min))}
          onRemove={() => replace(null)}
          allowUnlimited={false}
        />;
      })}
      {!blocked && <button
        type="button"
        className="fs-add-condition"
        disabled={!draft[key] || serializeFilters(draft).length > 1800}
        title={!draft[key] ? '先設定第一組成長幅度，再新增條件' : serializeFilters(draft).length > 1800 ? '條件已達可分享連結的長度上限' : undefined}
        onClick={() => update({ extraGates: [...(draft.extraGates ?? []), { kind: key, gate: gateFor(key, { periods: 1, share: SHARE_DEFAULT }, 0) } as ExtraGrowthGate] })}
      ><Plus size={15} />新增{title}條件<span>同時滿足</span></button>}
      </div>
    );
  };
  // The preset needs the MA20 distance and slope; a group without them cannot show its result.
  const presetBlocked = trendFlagUnavailable('near20', availability) ?? trendFlagUnavailable('slope', availability)
    ?? (market === 'US' ? availability.amt : null);
  const draftChips = activeChips(draft, availability, market, props.hasFixedMAs);
  const revenueChips = draftChips.filter((chip) => chip.key === 'rev' || chip.key === 'revY');
  const revenueCount = revenueChips.length;
  const revenueSummary = revenueChips.map((chip) => chip.label).join('；');
  const fundamentalCount = draftChips.filter((chip) => ['pe', 'per', 'eps', 'epsY', 'rev', 'revY', 'epss', 'accel', 'accelY', 'fq', 'fqeps', 'mrev', 'mrev3', 'insiderCluster'].includes(chip.key)).length;

  return createPortal(
    <div className="fs-backdrop" ref={backdropRef} onClick={onClose}>
      <div
        ref={sheetRef}
        className="fs-sheet"
        role="dialog"
        aria-modal="true"
        aria-labelledby="fs-title"
        data-dialog-focus={DIALOG_ID}
        onClick={(event) => event.stopPropagation()}
      >
        <div
          className="fs-handle"
          aria-hidden="true"
          onPointerDown={onHandleDown}
          onPointerMove={onHandleMove}
          onPointerUp={onHandleUp}
          onPointerCancel={onHandleUp}
        >
          <span />
        </div>
        <header className="fs-head">
          <div>
            <b id="fs-title"><SlidersHorizontal size={19} />篩選條件</b>
            <small>
              {market === 'TW' ? '台股' : '美股'} · {props.groupName}
            </small>
          </div>
          <button type="button" className="icon-button" aria-label="關閉篩選" onClick={onClose}>
            <X size={18} />
          </button>
        </header>
        <div className="fs-content">
        <nav className="fs-categories" aria-label="篩選分類">
          {([
            ['all', '全部條件', Layers3, draftChips.length],
            ['technical', '行情與技術', BarChart3, draftChips.length - fundamentalCount],
            ['fundamental', '基本面', SlidersHorizontal, fundamentalCount],
          ] as const).map(([key, label, Icon, selected]) => <button key={key} type="button" aria-pressed={category === key} onClick={() => setCategory(key)}><Icon size={16} />{label}{selected > 0 && <span>{selected}</span>}</button>)}
        </nav>
        {draftChips.length > 0 && <div className="fs-selection" aria-label="草稿條件">
          <span>{invalidDraft ? '上一次有效條件：' : '已選 '}{draftChips.length} 項<span className="fs-and">全部滿足</span></span>
          <div>{draftChips.map((chip) => <button key={chip.id} type="button" title={chip.unavailable ?? chip.detail} aria-description={chip.unavailable ? undefined : chip.detail} aria-label={`移除${chip.label}`} onClick={() => {
            const next = removeDraftFilter(chip.id);
            if (chip.id === 'vol') setVolumeText('');
            if (chip.id === 'amt') setAmountText('');
            if (chip.id === 'pe') { setPeLower(''); setPeUpper(''); }
            if (chip.id === 'per') { setPerLower(''); setPerUpper(''); }
            setTerms(termsOf(next));
          }}>{chip.label}{chip.unavailable && '（暫不套用）'}<X size={12} /></button>)}</div>
        </div>}
        <div className="fs-body">
          <div hidden={category === 'fundamental'}>
          <Section title="快速組合" unavailable={presetBlocked}>
            <div className="fs-chips" role="group" aria-label="快速組合">
              <button type="button" className="fs-chip" disabled={invalidDraft} onClick={() => { if (!invalidDraft) props.onPreset(ambushPreset(market)); }}>
                {AMBUSH_PRESET_LABEL}
              </button>
            </div>
            <p className="fs-hint">
              貼近MA20＋MA20上彎{market === 'TW' ? `＋20 日均量 ≥${formatMarketVolume(AMBUSH_MIN_VOLUME_TW, market)}` : `＋20 日均額 ≥${formatAmount(AMBUSH_MIN_TURNOVER_US, market)}`}，依 RS 百分位由強到弱；會取代目前條件，各項之後可個別移除。
            </p>
          </Section>
          <Section title={`20 日平均成交量（${volumeUnit}）`} unavailable={availability.vol} hint="以含資料日在內、最近完整 20 個交易日的平均成交量篩選。台股顯示整張（1 張＝1,000 股），不足一張顯示股數；自訂仍可輸入小數張數。美股以股顯示；未滿 20 日不提供均量。留白或輸入 0 可取消門檻。">
            <Choice
              label="平均成交量門檻"
              value={draft.vol}
              options={[{ value: null, label: '不限' }, ...SHARE_VOLUME_PRESETS.map((value) => ({ value, label: `≥${formatMarketVolume(value, market)}` }))]}
              onChange={(vol) => setShareVolume(toggleVolume(draft.vol, vol))}
            />
            <div className="fs-number-row">
              <label className="fs-number">
                <span>至少</span>
                <input
                  type="text"
                  inputMode="decimal"
                  enterKeyHint="done"
                  placeholder="不限"
                  aria-label={`自訂20日平均成交量下限（${volumeUnit}）`}
                  aria-invalid={volumeInvalid}
                  aria-describedby={volumeInvalid ? 'fs-volume-error' : undefined}
                  value={volumeText}
                  onChange={(event) => {
                    const text = event.target.value;
                    setVolumeText(text);
                    const shares = volumeThresholdOf(text, market);
                    if (shares !== undefined) update({ vol: shares });
                  }}
                />
                <span>{volumeUnit}</span>
              </label>
            </div>
            {volumeInvalid && <p id="fs-volume-error" className="fs-unavailable" role="alert">請輸入有效的非負{volumeUnit}數{market === 'TW' ? '（最小 0.001 張）' : '（整數）'}。</p>}
          </Section>
          <Section title={`20 日平均成交金額（${amountCurrency}）`} unavailable={availability.amt}
            hint="最近完整 20 個交易日，每日收盤價乘成交量後取平均；以原始市場幣別計算，不使用匯率。留白或 0 為不限。">
            <Choice label="平均成交金額門檻" value={draft.amt ?? null}
              options={[{ value: null, label: '不限' }, ...AMOUNT_PRESETS.map(value => ({ value, label: `≥${formatAmount(value, market)}` }))]}
              onChange={value => { const amt = toggleVolume(draft.amt ?? null, value); setAmountText(amt == null ? '' : String(amt / 1_000_000)); update({ amt }); }} />
            <div className="fs-number-row"><label className="fs-number"><span>至少</span>
              <input type="text" inputMode="decimal" placeholder="不限" aria-label={`自訂20日平均成交金額下限（${amountCurrency}）`}
                aria-invalid={amountInvalid} value={amountText} onChange={event => {
                  const text = event.target.value; setAmountText(text);
                  const amt = amountThresholdOf(text); if (amt !== undefined) update({ amt });
                }} /><span>{amountCurrency}</span>
            </label></div>
            {amountInvalid && <p className="fs-unavailable" role="alert">請輸入有效的非負金額（最多六位小數）。</p>}
          </Section>
          <Section
            title="波動收斂"
            unavailable={VOLATILITY_FILTERS.every(({ key }) => availability[key]) ? availability[VOLATILITY_FILTERS[0].key] : null}
            hint="ATR%＝Wilder ATR(14)÷收盤價×100，數字越小代表每日波動越小。20 日區間寬度＝近 20 根 K 線（最高價−最低價）÷最低價×100。兩者皆為上限（≤，含邊界）；缺少數值的股票會被排除。"
          >
            {VOLATILITY_FILTERS.map(({ key, title, choiceLabel, presets }) => availability[key] ? (
              <div key={key} className="fs-block" role="group" aria-label={title}>
                <div className="fs-sub">{title}</div>
                <p className="fs-unavailable">{availability[key]}</p>
              </div>
            ) : (
              <div key={key} className="fs-term" role="group" aria-label={title}>
                <span className="fs-term-name">{title} ≤</span>
                <Choice label={choiceLabel} value={draft[key] ?? null} onChange={(next) => { termEditor(key).clear(); update({ [key]: next === draft[key] ? null : next }); }} options={upperBoundOptions(presets)} compact />
                <TermInput
                  label={`${title} 上限（%）`}
                  value={draft[key] ?? null}
                  unit="%"
                  editor={termEditor(key)}
                  {...VOLATILITY_EDITOR_BOUNDS}
                  allowEmpty
                  hint="請輸入大於 0 的數字，留空即不限"
                  onCommit={(next) => update({ [key]: next })}
                />
              </div>
            ))}
          </Section>
          <Section
            title="均線乖離"
            hint="收盤價相對均線的百分比，高於為正、低於為負。預設 EMA20；有個股固定均線參數時，改用其中最小期數的 MA。各股票獨立判斷；滑到兩端代表不限。"
            unavailable={availability.ema20}
          >
            <RangeSlider label={props.hasFixedMAs ? '固定最小均線／EMA20' : 'EMA20'} value={draft.ema20 ?? undefined} onChange={(range) => update({ ema20: range ?? null })} />
          </Section>

          <Section
            title="趨勢（可複選）"
            unavailable={TREND_FLAGS.every((flag) => trendFlagUnavailable(flag, availability)) ? availability.tr : null}
            hint="多頭排列：股價 > MA20 > MA50 > MA200。排除空頭：排除報告趨勢標記為「空頭」的股票（股價 < MA20 < MA50 且 MA20 下彎；有 MA200 資料時，股價還須低於 MA200）。貼近MA20：收盤價在 MA20 的 −2%～+1% 以內（含邊界）。"
          >
            <div className="fs-chips" role="group" aria-label="趨勢條件">
              {TREND_FLAGS.map((flag) => {
                const reason = trendFlagUnavailable(flag, availability);
                // A selected flag stays clickable so it can be turned off.
                return (
                  <button
                    key={flag}
                    type="button"
                    className={`fs-chip ${draft.tr.includes(flag) ? 'active' : ''}`}
                    aria-pressed={draft.tr.includes(flag)}
                    disabled={!!reason && !draft.tr.includes(flag)}
                    title={reason ?? undefined}
                    onClick={() => toggleTrend(flag)}
                  >
                    {TREND_LABELS[flag]}
                  </button>
                );
              })}
            </div>
          </Section>

          <Section
            title="距 52 週高點"
            unavailable={availability.hi}
            hint={props.shortHighWindow ? `歷史資料累積中：目前以近 ${props.shortHighWindow} 日高點計算。` : '收盤價距離近一年最高價的跌幅。'}
          >
            <Choice
              label="距 52 週高點"
              value={draft.hi}
              onChange={(hi) => update({ hi })}
              options={[
                { value: null, label: '不限' },
                { value: 5, label: '≤5%' },
                { value: 10, label: '≤10%' },
                { value: 20, label: '≤20%' },
              ]}
            />
          </Section>

          <Section
            title="相對強弱（對大盤指數）"
            unavailable={availability.rs && availability.rs3 && availability.rs1 ? availability.rs : null}
            hint={`大盤基準：${benchmark}。相對報酬＝(1＋個股報酬)÷(1＋大盤報酬)−1，大於 0 代表跑贏大盤。RS 百分位＝個股 3／6／9／12 個月相對報酬加權（權重 40/20/20/20）後，在${marketName}「全市場篩選」名單中的市場排名（99 最強、1 最弱；名單範圍見全市場篩選頁的說明）。尚未改版的資料檔仍以 3 個月相對報酬排名。`}
          >
            {(!availability.rs1 || !availability.rs3) && (
              <div className="fs-chips" role="group" aria-label="相對大盤報酬">
                {!availability.rs1 && (
                  <button
                    type="button"
                    className={`fs-chip ${draft.rs1 === 0 ? 'active' : ''}`}
                    aria-pressed={draft.rs1 === 0}
                    onClick={() => update({ rs1: draft.rs1 === 0 ? null : 0 })}
                  >
                    1個月強於大盤
                  </button>
                )}
                {!availability.rs3 && (
                  <button
                    type="button"
                    className={`fs-chip ${draft.rs3 === 0 ? 'active' : ''}`}
                    aria-pressed={draft.rs3 === 0}
                    onClick={() => update({ rs3: draft.rs3 === 0 ? null : 0 })}
                  >
                    3個月強於大盤
                  </button>
                )}
              </div>
            )}
            {!availability.rs && (
              <Choice
                label="RS 百分位"
                value={draft.rs}
                onChange={(rs) => update({ rs })}
                options={[
                  { value: null, label: 'RS 不限' },
                  { value: 70, label: '≥70' },
                  { value: 80, label: '≥80' },
                  { value: 90, label: '≥90' },
                ]}
              />
            )}
          </Section>

          <Section title="量比" unavailable={availability.vr} hint="今日成交量 ÷ 前一交易日成交量。">
            <Choice
              label="量比"
              value={draft.vr}
              onChange={(vr) => update({ vr: toggleVolume(draft.vr, vr) })}
              options={[
                { value: null, label: '不限' },
                ...VOLUME_PRESETS.map((preset) => ({ value: preset, label: `≥${preset}` })),
              ]}
            />
            {isCustomVolume(draft.vr) && (
              <p className="fs-hint fs-current">目前條件：≥{Number(draft.vr.toFixed(2))}</p>
            )}
          </Section>

          </div>
          <div hidden={category === 'technical'}>
          <Section title="本益比" notice={availability.pe} hint="與清單本益比欄位相同，優先採用近四季 TTM；TTM 缺值且非虧損時，使用最近完整年度。虧損與缺少本益比的股票固定排除，不受成長條件的「資料不足時排除」開關影響。">
            {props.retryPe && <button type="button" className="text-button" onClick={props.retryPe}>重新載入</button>}
            <div className="fs-chips" role="group" aria-label="本益比上限">
              {[null, 10, 15, 20, 30].map(max => {
                const active = max === null ? !draft.pe : draft.pe?.min === null && draft.pe.max === max;
                return <button key={String(max)} type="button" className={`fs-chip ${active ? 'active' : ''}`} aria-pressed={active}
                  onClick={() => setPeRange(max === null || active ? null : { min: null, max })}>{max === null ? '不限' : `≤${max} 倍`}</button>;
              })}
            </div>
            <div className="fs-number-row">
              <label className="fs-number"><span>至少</span><input type="text" inputMode="decimal" enterKeyHint="done" placeholder="不限"
                aria-label="本益比下限（倍）" aria-invalid={peInvalid} aria-describedby={peInvalid ? 'fs-pe-error' : undefined}
                value={peLower} onChange={event => editPeRange(event.target.value, peUpper)} /><span>倍</span></label>
              <label className="fs-number"><span>至多</span><input type="text" inputMode="decimal" enterKeyHint="done" placeholder="不限"
                aria-label="本益比上限（倍）" aria-invalid={peInvalid} aria-describedby={peInvalid ? 'fs-pe-error' : undefined}
                value={peUpper} onChange={event => editPeRange(peLower, event.target.value)} /><span>倍</span></label>
            </div>
            {peInvalid && <p id="fs-pe-error" className="fs-unavailable" role="alert">請輸入非負數（最多兩位小數），下限不可大於上限。</p>}
            <p className="fs-hint">上下限皆包含；留白表示不限。虧損或缺少本益比資料的股票不會入選。</p>
          </Section>
          <Section title="本益比河流分位" notice={availability.per} hint="目前本益比在這檔股票自己歷史本益比中的百分位（0＝歷史最便宜，100＝最貴），與個股頁「本益比河流圖」的 P10／P30／P50／P70／P90 同一套算法。篩選資料以永久封存週線（2021 年起）每日計算；個股頁另併入較早的週線，分位可能略有差異。">
            {props.retryPeRiver && <button type="button" className="text-button" onClick={props.retryPeRiver}>重新載入</button>}
            <div className="fs-chips" role="group" aria-label="本益比河流分位">
              {[null, ...PE_RIVER_PRESETS].map(preset => {
                const range = preset?.range ?? null;
                const active = range === null ? !draft.per : draft.per?.min === range.min && draft.per?.max === range.max;
                return <button key={preset?.label ?? 'none'} type="button" className={`fs-chip ${active ? 'active' : ''}`} aria-pressed={active}
                  onClick={() => setPerRange(range === null || active ? null : range)}>{preset?.label ?? '不限'}</button>;
              })}
            </div>
            <div className="fs-number-row">
              <label className="fs-number"><span>至少 P</span><input type="text" inputMode="decimal" enterKeyHint="done" placeholder="0"
                aria-label="河流分位下限" aria-invalid={perInvalid} aria-describedby={perInvalid ? 'fs-per-error' : undefined}
                value={perLower} onChange={event => editPerRange(event.target.value, perUpper)} /></label>
              <label className="fs-number"><span>至多 P</span><input type="text" inputMode="decimal" enterKeyHint="done" placeholder="100"
                aria-label="河流分位上限" aria-invalid={perInvalid} aria-describedby={perInvalid ? 'fs-per-error' : undefined}
                value={perUpper} onChange={event => editPerRange(perLower, event.target.value)} /></label>
            </div>
            {perInvalid && <p id="fs-per-error" className="fs-unavailable" role="alert">請輸入 0～100（最多一位小數），下限不可大於上限。</p>}
            <p className="fs-hint">上下限皆包含；留白表示不限。歷史太短畫不出河流、虧損或目前沒有可用 EPS 的股票不會入選。</p>
          </Section>
          {market === 'US' && <Section title="內部人買進" notice={availability.insiderCluster ?? (props.insiderAsOf ? `SEC 資料截至 ${props.insiderAsOf}` : null)} hint="SEC Form 4：近 30 天至少三組獨立內部人申報買進。">
            <label className="fs-switch"><input type="checkbox" role="switch" aria-label={INSIDER_CLUSTER_LABEL}
              checked={!!draft.insiderCluster} onChange={event => update({ insiderCluster: event.target.checked })} />
              <span className="fs-switch-track" aria-hidden="true" /><span>{INSIDER_CLUSTER_LABEL}</span></label>
          </Section>}
          <Section title="財報品質" unavailable={availability.fq && availability.fqeps && !growthPending ? availability.fq : null}
            hint="良好／部分缺漏／有限取自 growth.json。非財報檔來源或沒有品質標籤的股票預設保留；低信心開關只排除近四個季度有 gQ 排除紀錄的股票。">
            {availability.fq && !growthPending ? <p className="fs-unavailable">{availability.fq}</p> :
              <div className="fs-chips" role="group" aria-label="財報品質門檻">
                {([{ value: null, label: '不限' }, { value: 'partial', label: '排除有限' }, { value: 'good', label: '良好或未知' }] as const).map(option =>
                  <button type="button" key={option.value ?? 'all'} className={`fs-chip ${(draft.fq ?? null) === option.value ? 'active' : ''}`}
                    aria-pressed={(draft.fq ?? null) === option.value} onClick={() => update({ fq: option.value })}>{option.label}</button>)}
              </div>}
            {availability.fqeps && !growthPending ? <p className="fs-unavailable">{availability.fqeps}</p> :
              <label className="fs-switch"><input type="checkbox" role="switch" aria-label="排除近4季低信心 EPS"
                checked={!!draft.fqeps} onChange={event => update({ fqeps: event.target.checked })} />
                <span className="fs-switch-track" aria-hidden="true" /><span>排除近4季低信心 EPS</span></label>}
          </Section>
          <Section title="台股月營收" notice={market === 'TW' ? props.monthlyRevenueNotice : null} unavailable={market === 'US' ? '美股不適用' : availability.mrev && availability.mrev3 ? availability.mrev : null} hint="最近 N 個月的已知年增率須全部達標；至少有一半月份有資料才判定，否則依資料不足設定。三月累計以三個連續月份的營收總額對去年同期總額。">
            {!availability.mrev && <div className="fs-block">
              <label>最近月份數 <select aria-label="月營收月份數" value={monthlyCount} onChange={event => {
                const months = Number(event.target.value);
                setMonthlyCount(months);
                if (draft.mrev) update({ mrev: { ...draft.mrev, months } });
              }}>{Array.from({ length: 12 }, (_, i) => <option key={i + 1} value={i + 1}>{i + 1}</option>)}</select></label>
              <TermInput label="月營收年增率門檻" editor={termEditor('mrev')} value={draft.mrev?.min ?? null} unit="%" min={-100} max={1000000} allowEmpty hint="留白為不限" onCommit={min => update({ mrev: min === null ? null : { months: monthlyCount, min } })} />
            </div>}
            {!availability.mrev3 && <TermInput label="三月累計營收年增率門檻" editor={termEditor('mrev3')} value={draft.mrev3 ?? null} unit="%" min={-100} max={1000000} allowEmpty hint="留白為不限" onCommit={mrev3 => update({ mrev3 })} />}
            {fundamentalsBlocked && <label className="fs-switch"><input type="checkbox" role="switch" checked={!draft.keepMissing} aria-label="資料不足時排除" onChange={event => update({ keepMissing: !event.target.checked })} /><span className="fs-switch-track" aria-hidden="true" /><span>資料不足時排除</span></label>}
          </Section>
          <Section title="基本面（EPS／營收成長）" unavailable={fundamentalsBlocked}>
            <Hint title="多重條件說明">同一指標可新增多個條件，全部同時滿足才入選。例如：近 5 年 EPS 年增皆 ≥ 10%，且最近 1 年 ≥ 20%。</Hint>
            <details className="fs-details fs-method"><summary>年增率與資料來源說明</summary>
            <p className="fs-hint fs-lead">
              年增率（YoY）一律和「去年同期」比：季度比去年同一季，年度比前一個會計年度。每一期 YoY ≥ 幅度 X% 記為成長，低於則為衰退；
              近 N 期中，成長期數 ÷ 有資料的期數 ≥ 成長佔比 P% 才通過（P 預設 100%，即每一期都要成長）。缺資料的期數不計入。
              {market === 'TW'
                ? ' 台股季度由官方綜合損益表的年度累計數相減而得（第 4 季＝全年－前三季）；FinMind 歷史資料同樣源自觀測站，單季或累計由其數字判定；股票股利（配股）不追溯調整，配股的公司 EPS 年增率會偏低。'
                : ' 美股第 4 季多由「全年－前三季」推算；外國發行人（20-F）多只有年度資料，以申報幣別計算。'}
            </p>
            </details>
            {gateBlock('eps', '季度 EPS 成長', '季', 'EPS 年增')}
            {gateBlock('epsY', '年度 EPS 成長', '年', 'EPS 年增')}
            <Disclosure id="screener-streak" title="進階：嚴格連續成長" count={draft.epss === null ? 0 : 1} summary={draft.epss === null ? null : `EPS 連續成長 ≥${draft.epss} 年`}>
            <Hint title="嚴格連續成長說明">年度成長條件可設定幅度與成長佔比，並略過部分缺資料的年度；此條件要求每一年 EPS 年增率嚴格 ＞ 0，持平或資料缺口都會中斷。一般盈餘成長篩選可使用上方「年度 EPS 成長」。</Hint>
            <div className="fs-block" role="group" aria-label="EPS 連續成長年數">
              <div className="fs-sub">EPS 連續成長年數</div>
              {availability.epss && !growthPending ? (
                <p className="fs-unavailable">{availability.epss}</p>
              ) : (
                <>
                  <Choice
                    label="連續成長年數"
                    value={draft.epss}
                    onChange={(years) => update({ epss: years })}
                    options={[
                      { value: null, label: '不限' },
                      ...countsWith(YEAR_PRESETS, draft.epss).map((years) =>
                        coverageChoice(
                          years,
                          draft.epss,
                          `≥${years} 年`,
                          growthPending ? null : props.coverage('streak', years, draft.turn).covered,
                          `本群組沒有足夠 ${years} 年 EPS 年增率的股票`,
                        ),
                      ),
                    ]}
                    compact
                  />
                  {draft.epss !== null ? (
                    <p className="fs-hint fs-coverage">{coverageText('streak', draft.epss, true)}</p>
                  ) : (
                    !growthPending && <p className="fs-hint fs-coverage">{streakCoverageLine}</p>
                  )}
                  <p className="fs-hint">
                    從最新年度往回數，年度 EPS 年增率 ＞ 0 的連續年數（上限 10 年）；「含虧轉盈」開啟時，虧轉盈計為成長。
                    年增率 ≤ 0 會中斷計數；缺資料（去年同期虧損、缺年度）也會中斷，此時依「資料不足時排除」處理。
                  </p>
                </>
              )}
            </div>
            </Disclosure>

            <div className="fs-block" role="group" aria-label="成長進階選項">
              <div className="fs-sub">進階</div>
              {availability.accel && availability.accelY && !growthPending ? (
                <p className="fs-unavailable">EPS 成長加速：{availability.accel}</p>
              ) : (
                <div className="fs-acceleration" role="group" aria-label="EPS 成長加速週期">
                <label className="fs-switch">
                  <input
                    type="checkbox"
                    role="switch"
                    checked={draft.accel || !!draft.accelY}
                    aria-label="EPS 成長加速"
                    onChange={(event) => update({ accel: event.target.checked && (growthPending || !availability.accel), accelY: event.target.checked && !growthPending && !!availability.accel })}
                  />
                  <span className="fs-switch-track" aria-hidden="true" />
                  <span>
                    EPS 成長加速

                  </span>
                </label>
                {(draft.accel || draft.accelY) && <>
                  <Choice label="EPS 成長加速 · 週期" value={draft.accelY ? (draft.accel ? 3 : 2) : 1} onChange={(period) => update({ accel: period === 1 || period === 3, accelY: period === 2 || period === 3 })} options={[
                    { value: 1, label: '季度年增', disabled: !!availability.accel && !growthPending && !draft.accel },
                    { value: 2, label: '年度年增', disabled: !!availability.accelY && !growthPending && !draft.accelY },
                    { value: 3, label: '兩者皆符合', disabled: !!(availability.accel || availability.accelY) && !growthPending && !(draft.accel && draft.accelY) },
                  ]} />
                  <Hint title="EPS 成長加速說明">季度年增：最新一季 EPS 相對去年同季的年增率，大於前一季的年增率。年度年增：最新完整會計年度 EPS 相對前一年的年增率，大於前一年度的年增率。例如前期 +10%、最新一期 +25%；選兩者時必須同時符合。</Hint>
                  <details className="fs-details"><summary>加速條件的資料涵蓋</summary>
                    {draft.accel && <p className="fs-hint fs-coverage">{availability.accel || coverageText('accel', 2, true)}</p>}
                    {draft.accelY && <p className="fs-hint fs-coverage">{availability.accelY || coverageText('accelY', 2, true)}</p>}
                  </details>
                </>}
                </div>
              )}
              <label className="fs-switch">
                <input
                  type="checkbox"
                  role="switch"
                  checked={draft.turn}
                  aria-label="含虧轉盈"
                  onChange={(event) => update({ turn: event.target.checked })}
                />
                <span className="fs-switch-track" aria-hidden="true" />
                <span>
                  含虧轉盈

                </span>
              </label>
              <Hint title="虧轉盈說明">去年同期 EPS ≤ 0、本期轉為獲利時 YoY 無法計算；開啟時計為成長，關閉時在成長期數中計為衰退（連續成長年數與加速則視為缺資料）。</Hint>
            </div>
            <Disclosure id="screener-revenue-growth" title="營收" count={revenueCount} summary={revenueSummary}>
              {gateBlock('rev', '季度營收成長', '季', '營收 年增')}
              {gateBlock('revY', '年度營收成長', '年', '營收 年增')}
            </Disclosure>
            <div className="fs-block" role="group" aria-label="資料不足的處理">
              <div className="fs-sub">資料不足</div>
              <label className="fs-switch">
                <input
                  type="checkbox"
                  role="switch"
                  checked={!draft.keepMissing}
                  aria-label="資料不足時排除"
                  onChange={(event) => update({ keepMissing: !event.target.checked })}
                />
                <span className="fs-switch-track" aria-hidden="true" />
                <span>
                  資料不足時排除
                </span>
              </label>
            </div>
            <Hint title="缺資料的處理說明">有財報資料的期數少於 ⌈N÷2⌉ 期、財報歷史不夠長，或去年同期虧損而無法計算 YoY 時，依「資料不足時排除」處理；關閉則保留這些股票。</Hint>
            <Hint title="基本面資料來源與更新">
              {growthLoading
                ? '基本面資料載入中…'
                : growth
                  ? `資料：${GROWTH_SOURCE_TEXT[market]}${growthDate ? ` · 更新 ${growthDate}` : ''} · 財報公布後數日更新`
                  : '開啟面板後載入基本面資料。'}
            </Hint>
          </Section>
          </div>
        </div>
        </div>
        <footer className="fs-foot">
          <button type="button" className="ghost-button" onClick={() => { setDraft({ ...EMPTY_FILTERS, tr: [] }); setTerms(termsOf(EMPTY_FILTERS)); setTermEdits({}); setMonthlyCount(3); setVolumeText(''); setAmountText(''); setPeLower(''); setPeUpper(''); setPerLower(''); setPerUpper(''); }}>
            重設
          </button>
          <button type="button" className="primary-button fs-apply" disabled={invalidDraft || valuationDraftStatus !== null} onClick={() => {
            if (!invalidDraft && !valuationDraftStatus) props.onApply(draft);
          }}>
            {invalidDraft ? '套用（請修正條件）' : valuationDraftStatus ? `套用（${valuationDraftStatus}）` : (wantsGrowth && (growth === undefined || growthLoading)) || count === null ? '套用' : `套用（${count.toLocaleString('en-US')} 檔）`}
          </button>
        </footer>
      </div>
    </div>,
    document.fullscreenElement ?? document.body,
  );
}
