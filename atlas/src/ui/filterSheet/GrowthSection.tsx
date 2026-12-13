import type { Dispatch, SetStateAction } from 'react';
import { Plus } from 'lucide-react';
import {
  SHARE_DEFAULT, YEAR_PRESETS, enoughPeriods, serializeFilters, type activeChips, type ChipId,
  type ExtraGrowthGate, type FilterState, type FundamentalKind, type GrowthGate, type YearGate,
} from '../../pages/screenerFilters';
import { formatDateTime } from '../format';
import { Choice, Disclosure, Hint, Section } from './Controls';
import {
  GrowthGateBlock, countsWith, coverageChoice, gateFor, termsOf, type GateKey, type GateTerms, type GateTermsMap,
} from './GrowthGateBlock';
import type { FilterSectionProps, FilterSheetProps } from './types';

/** Where each market's growth numbers come from (build_growth.py's source order). */
const GROWTH_SOURCE_TEXT: Record<'TW' | 'US', string> = {
  TW: '公開資訊觀測站／證交所・櫃買中心 OpenAPI 綜合損益表（官方）與 FinMind 歷史財報（源自公開資訊觀測站，約 10 年，全部上市櫃），缺的才用 Yahoo 財報',
  US: 'SEC 財報（companyfacts）與 SEC XBRL frames（全市場），其次為 Yahoo 財報／Yahoo 季資料（S&P 500）',
};

interface GrowthSectionProps extends FilterSectionProps, Pick<FilterSheetProps, 'growth' | 'growthLoading' | 'coverage'> {
  growthPending: boolean;
  fundamentalsBlocked: string | null;
  marketName: string;
  terms: GateTermsMap;
  setTerms: Dispatch<SetStateAction<GateTermsMap>>;
  removeDraftFilter: (id: ChipId) => FilterState;
  draftChips: ReturnType<typeof activeChips>;
}

export function GrowthSection(props: GrowthSectionProps) {
  const { market, marketName, availability, draft, draftChips, update, termEditor, removeDraftFilter,
    growth, growthLoading, growthPending, fundamentalsBlocked, terms, setTerms } = props;
  const setGateMin = (key: GateKey, min: number | null) => update({ [key]: min === null ? null : gateFor(key, terms[key], min) });
  /** Periods or 成長佔比 of a block: kept for later, and applied at once when the block already has a threshold. */
  const setGateTerms = (key: GateKey, patch: Partial<GateTerms>) => {
    const next = { ...terms[key], ...patch };
    setTerms((previous) => ({ ...previous, [key]: next }));
    const gate = draft[key];
    if (gate) update({ [key]: gateFor(key, next, gate.min) });
  };
  const growthDate = growth?.generatedAt ? formatDateTime(growth.generatedAt, false) : null;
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
  const revenueChips = draftChips.filter((chip) => chip.key === 'rev' || chip.key === 'revY');
  const revenueCount = revenueChips.length;
  const revenueSummary = revenueChips.map((chip) => chip.label).join('；');

  return (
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
  );
}
