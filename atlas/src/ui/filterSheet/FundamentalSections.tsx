import { INSIDER_CLUSTER_LABEL } from '../../report/insiderBuys';
import { PE_RIVER_PRESETS, peRangeOf, peRiverRangeOf, type FilterRange } from '../../pages/screenerFilters';
import { Section, TermInput } from './Controls';
import type { FilterSectionProps, FilterSheetProps } from './types';

interface FundamentalSectionsProps extends FilterSectionProps,
  Pick<FilterSheetProps, 'retryPe' | 'retryPeRiver' | 'insiderAsOf' | 'monthlyRevenueNotice'> {
  growthPending: boolean;
  fundamentalsBlocked: string | null;
  peLower: string;
  peUpper: string;
  setPeLower: (text: string) => void;
  setPeUpper: (text: string) => void;
  peInvalid: boolean;
  perLower: string;
  perUpper: string;
  setPerLower: (text: string) => void;
  setPerUpper: (text: string) => void;
  perInvalid: boolean;
  monthlyCount: number;
  setMonthlyCount: (months: number) => void;
}

export function FundamentalSections(props: FundamentalSectionsProps) {
  const { market, availability, draft, update, termEditor, growthPending, fundamentalsBlocked,
    peLower, peUpper, setPeLower, setPeUpper, peInvalid, perLower, perUpper, setPerLower, setPerUpper, perInvalid,
    monthlyCount, setMonthlyCount } = props;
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

  return (
    <>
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
    </>
  );
}
