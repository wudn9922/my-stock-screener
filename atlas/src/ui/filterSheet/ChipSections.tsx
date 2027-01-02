import { FOREIGN_BUYING, foreignBuyingLabel } from '../../report/foreignRanking';
import { INSIDER_CONDITION_LABELS, type InsiderCondition } from '../../report/insiderBuys';
import { Section } from './Controls';
import type { FilterSectionProps, FilterSheetProps } from './types';

const OPTIONS: readonly (readonly [InsiderCondition | null, string])[] = [
  [null, '不限'], ['buy', INSIDER_CONDITION_LABELS.buy], ['small', INSIDER_CONDITION_LABELS.small], ['cluster', INSIDER_CONDITION_LABELS.cluster],
];

/** 籌碼: who is buying. Taiwan has foreign holdings; US filings give insider purchases. */
export function ChipSections({ market, availability, draft, update, insiderNotice, foreignNotice }: FilterSectionProps & Pick<FilterSheetProps, 'insiderNotice' | 'foreignNotice'>) {
  if (market === 'TW') return <Section title="外資買進" unavailable={availability.fbuy} notice={foreignNotice}
    hint="「13 週持續」：近 13 週外資持股比率增加至少 1.5 或 3 個百分點（3 點的名單較短），中間賣掉的不超過買進的四分之一，而且近 4 週還在買。「8 週穩定」：近 8 週增加至少 1.5 個百分點，而且持股幾乎沿一條直線往上（R² 至少 0.9），通常比 13 週的晚選到。增資、換股造成的跳動不算，日均成交額要有 2,000 萬元。這是用來找股票的，不代表外資會繼續買，也不是買進訊號。">
    <div className="fs-chips" role="group" aria-label="外資買進">
      {[[false, '不限'] as const, ...FOREIGN_BUYING.map(rule => [rule, foreignBuyingLabel(rule)] as const)].map(([value, label]) => <button type="button" key={label} className={`fs-chip ${(draft.fbuy || false) === value ? 'active' : ''}`}
        aria-pressed={(draft.fbuy || false) === value} onClick={() => update({ fbuy: value })}>{label}</button>)}
    </div>
  </Section>;
  return <Section title="內部人買進" unavailable={availability.insider} notice={insiderNotice}
    hint="公司董事、主管自己掏錢在市場上買進（SEC Form 4，不含照預定計畫的買進）。「董事或主管買進」看近 90 天，每人至少 2.5 萬美元；「集體買進」是 30 天內至少三組人各自買進。「上漲中的小公司」是市值 20 億美元以下、近半年漲 10% 以上：回測 2011 到 2026 年，這種股票有內部人買進時，之後 12 個月平均比同樣在漲的小公司多漲約 4 個百分點，但贏過的機率只有 53%。大公司不論漲跌、多少人買都沒有幫助。這是趨勢條件之外的加分項，不是買進訊號。">
    <div className="fs-chips" role="group" aria-label="內部人買進">
      {OPTIONS.map(([value, label]) => <button type="button" key={label} className={`fs-chip ${(draft.insider ?? null) === value ? 'active' : ''}`}
        aria-pressed={(draft.insider ?? null) === value} onClick={() => update({ insider: value })}>{label}</button>)}
    </div>
  </Section>;
}
