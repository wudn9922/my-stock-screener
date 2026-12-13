import { Check, Trash2 } from 'lucide-react';
import {
  GROWTH_PRESETS, QUARTER_PRESETS, SHARE_DEFAULT, SHARE_PRESETS, YEAR_PRESETS,
  enoughPeriods, gateCountText, gateSentence, type FilterState, type GrowthGate, type YearGate,
} from '../../pages/screenerFilters';
import { Choice, Hint, TermInput, type ChoiceOption } from './Controls';
import type { TermEditor } from './types';

export type GateKey = 'eps' | 'rev' | 'epsY' | 'revY';
/** The terms of one growth block: how many periods, and the 成長佔比 P. Kept while its threshold is 「不限」. */
export interface GateTerms {
  periods: number;
  share: number;
}
export type GateTermsMap = Record<GateKey, GateTerms>;
const isAnnualGate = (key: GateKey) => key === 'epsY' || key === 'revY';
export const termsOf = (state: FilterState): GateTermsMap => ({
  eps: { periods: state.eps?.quarters ?? 1, share: state.eps?.share ?? SHARE_DEFAULT },
  rev: { periods: state.rev?.quarters ?? 1, share: state.rev?.share ?? SHARE_DEFAULT },
  epsY: { periods: state.epsY?.years ?? 1, share: state.epsY?.share ?? SHARE_DEFAULT },
  revY: { periods: state.revY?.years ?? 1, share: state.revY?.share ?? SHARE_DEFAULT },
});
/** The gate a block applies once it has a threshold. */
export const gateFor = (key: GateKey, terms: GateTerms, min: number): GrowthGate | YearGate =>
  isAnnualGate(key) ? { years: terms.periods, min, share: terms.share } : { quarters: terms.periods, min, share: terms.share };
/** Presets plus the applied count when a link carries another one (sorted, unique). */
export const countsWith = (presets: readonly number[], current: number | null): number[] =>
  [...new Set([...presets, ...(current !== null ? [current] : [])])].sort((a, b) => a - b);
/**
 * A choice no row can cover (e.g. 10 years of Taiwan annual data, which has three) is disabled with the reason,
 * unless it is the applied one. `covered` null = the growth data is still loading: nothing is disabled yet.
 */
export const coverageChoice = (value: number, current: number | null, label: string, covered: number | null, reason: string): ChoiceOption<number> => {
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
const GROWTH_OPTIONS: { value: number | null; label: string }[] = [
  { value: null, label: '不限' },
  ...GROWTH_PRESETS.map((preset) => ({ value: preset, label: `≥${preset}%` })),
];
const SHARE_OPTIONS: ChoiceOption<number>[] = SHARE_PRESETS.map((share) => ({
  value: share,
  label: `${share}%`,
  title: share === SHARE_DEFAULT ? '每一期都要成長（預設）' : `有資料的期數中至少 ${share}% 要成長`,
}));

/** One growth block (EPS or revenue, quarterly or annual): periods, threshold X, 成長佔比 P, and the rule in words. */
export function GrowthGateBlock({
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
