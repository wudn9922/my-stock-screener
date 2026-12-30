import { INSIDER_CONDITION_LABELS, type InsiderCondition } from '../../report/insiderBuys';
import { Section } from './Controls';
import type { FilterSectionProps, FilterSheetProps } from './types';

const OPTIONS: readonly (readonly [InsiderCondition | null, string])[] = [
  [null, '不限'], ['buy', INSIDER_CONDITION_LABELS.buy], ['cluster', INSIDER_CONDITION_LABELS.cluster],
];

/** 籌碼: who is buying. */
export function ChipSections({ availability, draft, update, insiderNotice }: FilterSectionProps & Pick<FilterSheetProps, 'insiderNotice'>) {
  return <Section title="內部人買進" unavailable={availability.insider} notice={insiderNotice}
    hint="公司董事、主管自己掏錢在市場上買進（SEC Form 4，不含照預定計畫的買進）。「董事或主管買進」每人至少 2.5 萬美元；「集體買進」是 30 天內至少三組人各自買進。">
    <div className="fs-chips" role="group" aria-label="內部人買進">
      {OPTIONS.map(([value, label]) => <button type="button" key={label} className={`fs-chip ${(draft.insider ?? null) === value ? 'active' : ''}`}
        aria-pressed={(draft.insider ?? null) === value} onClick={() => update({ insider: value })}>{label}</button>)}
    </div>
  </Section>;
}
