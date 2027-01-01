import type { Dispatch, SetStateAction } from 'react';
import {
  AMBUSH_PRESET_LABEL, AMOUNT_PRESETS, SHARE_VOLUME_PRESETS,
  TREND_FLAGS, TREND_LABELS, VOLATILITY_FILTERS, VOLATILITY_EDITOR_BOUNDS, VOLUME_PRESETS,
  CAP_PRESETS, amountThresholdOf, amountUnit, dailyLatentPreset, formatAmount, formatCap, isCustomVolume, toggleVolume,
  trendFlagUnavailable, volumeThresholdOf, type FilterState,
} from '../../pages/screenerFilters';
import { CHART_PATTERN_LABELS, PATTERN_STAGES, PATTERN_STAGE_LABELS, patternsOf, type ChartPattern, type PatternStage } from '../../report/chartPatterns';
import { latentCriteria } from '../../pages/screenerLabels';
import { formatMarketVolume, marketVolumeUnit, marketVolumeValue } from '../format';
import { Choice, RangeSlider, Section, TermInput, type ChoiceOption } from './Controls';
import type { FilterSectionProps, FilterSheetProps } from './types';

const upperBoundOptions = (presets: readonly number[]): ChoiceOption<number>[] => [
  { value: null, label: '不限' },
  ...presets.map((preset) => ({ value: preset, label: `≤${preset}%` })),
];

interface TechnicalSectionsProps extends FilterSectionProps, Pick<FilterSheetProps, 'onPreset' | 'hasFixedMAs' | 'shortHighWindow' | 'patternsAsOf'> {
  setDraft: Dispatch<SetStateAction<FilterState>>;
  invalidDraft: boolean;
  volumeText: string;
  setVolumeText: (text: string) => void;
  volumeInvalid: boolean;
  amountText: string;
  setAmountText: (text: string) => void;
  amountInvalid: boolean;
  marketName: string;
}

export function TechnicalSections(props: TechnicalSectionsProps) {
  const { market, marketName, availability, draft, setDraft, update, termEditor, invalidDraft,
    volumeText, setVolumeText, volumeInvalid, amountText, setAmountText, amountInvalid } = props;
  const volumeUnit = marketVolumeUnit(market);
  const amountCurrency = amountUnit(market);
  const setShareVolume = (vol: number | null) => {
    setVolumeText(vol === null ? '' : String(marketVolumeValue(vol, market)));
    update({ vol });
  };
  const toggleTrend = (flag: (typeof TREND_FLAGS)[number]) =>
    setDraft((previous) => ({
      ...previous,
      tr: previous.tr.includes(flag) ? previous.tr.filter((f) => f !== flag) : TREND_FLAGS.filter((f) => f === flag || previous.tr.includes(f)),
    }));

  const kp = draft.kp ?? null;
  const togglePattern = (kind: ChartPattern) => {
    const kinds = kp?.kinds.includes(kind) ? kp.kinds.filter(value => value !== kind) : [...(kp?.kinds ?? []), kind];
    update({ kp: kinds.length || kp?.stage ? { kinds, stage: kp?.stage ?? null } : null });
  };
  const toggleStage = (stage: PatternStage) => {
    const next = kp?.stage === stage ? null : stage;
    update({ kp: next || kp?.kinds.length ? { kinds: kp?.kinds ?? [], stage: next } : null });
  };

  const benchmark = market === 'US' ? 'S&P 500（SPY）' : '加權指數（^TWII）';
  // The preset needs the MA20 distance and slope; a group without them cannot show its result.
  const presetBlocked = trendFlagUnavailable('near20', availability) ?? trendFlagUnavailable('slope', availability)
    ?? availability.dayVol;

  return (
    <>
      <Section title="快速組合" unavailable={presetBlocked}>
        <div className="fs-chips" role="group" aria-label="快速組合">
          <button type="button" className="fs-chip" disabled={invalidDraft || !!presetBlocked} onClick={() => { if (!invalidDraft && !presetBlocked) props.onPreset(dailyLatentPreset(market)); }}>
            {AMBUSH_PRESET_LABEL}
          </button>
        </div>
        <p className="fs-hint">
          {latentCriteria(market)}會取代目前條件，各項可個別移除。
        </p>
      </Section>
      <Section title="K 線型態" unavailable={availability.kp} notice={props.patternsAsOf ? `${props.patternsAsOf} 收盤` : null}
        hint={`收盤後計算。可複選，符合任一型態即列出。快突破＝收盤距突破價不到半個 ATR；已突破會保留 10 個交易日，收盤跌進型態下半部就提早移除。V轉整理的小箱還沒成形，沒有突破價。${market === 'TW' ? '準一字型＝以前大漲過，現價不到高點的一半、在近三年低檔，最近 6 週走平，也沒有突破價。' : ''}`}>
        <div className="fs-chips" role="group" aria-label="K 線型態">
          {patternsOf(market).map(kind => <button key={kind} type="button" className={`fs-chip ${kp?.kinds.includes(kind) ? 'active' : ''}`}
            aria-pressed={!!kp?.kinds.includes(kind)} onClick={() => togglePattern(kind)}>{CHART_PATTERN_LABELS[kind]}</button>)}
        </div>
        <div className="fs-chips" role="group" aria-label="型態階段">
          {PATTERN_STAGES.map(stage => <button key={stage} type="button" className={`fs-chip ${kp?.stage === stage ? 'active' : ''}`}
            aria-pressed={kp?.stage === stage} onClick={() => toggleStage(stage)}>只看{PATTERN_STAGE_LABELS[stage]}</button>)}
        </div>
      </Section>
      {draft.dayVol != null && <p className="fs-hint">最新日 K 成交量 ≥{formatMarketVolume(draft.dayVol, market)} <button type="button" className="fs-chip" onClick={() => update({ dayVol: null })}>移除日成交量門檻</button></p>}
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
      <Section title="市值" unavailable={availability.cap} hint="公司總市值，以原始市場幣別計算；沒有市值資料的股票（例如 ETF）會被排除。">
        <Choice label="市值下限" value={draft.cap ?? null}
          options={[{ value: null, label: '不限' }, ...CAP_PRESETS[market].map(value => ({ value, label: `≥${formatCap(value, market)}` }))]}
          onChange={value => update({ cap: toggleVolume(draft.cap ?? null, value) })} />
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
        hint="收盤距 EMA20 的百分比，與表格的簡單 MA20（SMA20）不同。有個股固定均線參數時，這項篩選會用最小期數的固定 MA；EMA20 排序仍按 EMA20。滑到兩端代表不限。"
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
    </>
  );
}
