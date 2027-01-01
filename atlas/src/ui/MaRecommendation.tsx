import { HelpDisclosure } from './HelpDisclosure';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { restoresDividends, sitePreferences } from '../app/sitePreferences';
import { getMarketProfile, isIndexSymbol } from '../market-data/MarketProfile';
import type { AppStore } from '../app/AppStore';
import { indicatorColors, type IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Timeframe } from '../market-data/MarketDataProvider';
import {
  MA_RANGE_KEYS,
  MA_RANGE_LABELS,
  fetchMaRecommendation,
  maInstrumentKind,
  maMetaParts,
  hasComparableMaWindow,
  maReferenceDescription,
  maSelectorLink,
  recommendedPeriods,
  v2Periods,
  type MaRecommendation as MaRecommendationData,
  type MaRecommendationLoadResult,
  type MaRecommendationRange,
  type MaRecommendationV2,
} from '../report/maRecommendation';
import { parameterMAs, type ParameterStock } from '../cloud/settingsApi';
import { useStockMaSyncState } from '../app/useStockMaSync';
import { parameterChartPeriods } from '../app/stockMaSync';
import { useIndexMaReadOnly } from '../app/useIndexMaSync';
import { INDEX_READ_ONLY_MESSAGE, MAX_PARAMETER_MAS, parameterLimitMessage } from '../cloud/stockTimeframeParameters';
import { MaBreakoutOdds } from './MaBreakoutOdds';
import './research.css';
import './maRecommendation.css';
import { IndicatorPanel } from './IndicatorPanel';

/** Recommended periods that are not yet a daily SMA on this symbol. */
export function missingRecommended(indicators: readonly IndicatorInstance[], periods: readonly number[]): number[] {
  const present = new Set(indicators.filter((i) => i.type === 'SMA' && i.scope.timeframe === '1D').map((i) => i.period));
  return periods.filter((period) => !present.has(period));
}

/** The daily SMA periods currently applied on the chart (the daily stock MA parameters when synced). */
export function appliedDailySmaPeriods(indicators: readonly IndicatorInstance[]): number[] {
  return [...new Set(indicators.filter((indicator) => indicator.type === 'SMA' && indicator.scope.timeframe === '1D')
    .map((indicator) => indicator.period))].sort((a, b) => a - b);
}

/** A final pick can be outside the scored candidates; it remains selectable as well. */
export function selectableCandidates(range: MaRecommendationRange) {
  return range.candidates.some((candidate) => candidate.period === range.final)
    ? range.candidates
    : [...range.candidates, { period: range.final, score: null, sarReturn: null, sarDrawdown: null, sarWinRate: null, sarTrades: null, odds: null }];
}

/** Adds the missing recommended SMAs to the daily chart and switches to it (the selector works on daily bars). */
export function applyRecommended(store: AppStore, symbol: string, periods: readonly number[]): number[] {
  const state = store.symbol(symbol);
  const missing = missingRecommended(state.indicators, periods);
  const used = state.indicators.filter((i) => i.scope.timeframe === '1D' && i.type !== 'Volume').length;
  missing.forEach((period, index) =>
    store.addIndicator({
      id: crypto.randomUUID(),
      symbol,
      type: 'SMA',
      period,
      source: 'close',
      visible: true,
      locked: false,
      lineWidth: 2,
      widthMode: 'pixels',
      color: indicatorColors[(used + index) % indicatorColors.length]!,
      scope: { timeframe: '1D' },
    }),
  );
  if (store.symbol(symbol).preferences.timeframe !== '1D')
    store.updateSymbol(symbol, (s) => ({ ...s, preferences: { ...s.preferences, timeframe: '1D' } }));
  return missing;
}

/** Toggle only this period's daily SMAs, preserving locked instances and all other scopes. */
export function toggleRecommended(store: AppStore, symbol: string, period: number) {
  const matches = store.symbol(symbol).indicators.filter((indicator) =>
    indicator.type === 'SMA' && indicator.scope.timeframe === '1D' && indicator.period === period);
  if (!matches.length) {
    applyRecommended(store, symbol, [period]);
    return { added: true, removed: 0, locked: 0 };
  }
  const removable = matches.filter((indicator) => !indicator.locked);
  if (removable.length) {
    // The selector owns daily SMAs; the store removes only the active timeframe.
    applyRecommended(store, symbol, [period]);
    removable.forEach((indicator) => store.removeIndicator(symbol, indicator.id));
  }
  return { added: false, removed: removable.length, locked: matches.length - removable.length };
}

const scoreText = (score: number | null) => (score === null ? '' : `（${Math.round(score)}）`);
/** The pick's own structural score (candidates carry it; a pick outside the list has none). */
const scoreOf = (range: MaRecommendationRange) => range.candidates.find((c) => c.period === range.final)?.score ?? null;
const percent = (value: number | null) => (value === null ? '—' : `${value > 0 ? '+' : ''}${(value * 100).toFixed(1)}%`);
const beats = (rank: { pct: number } | null | undefined) => (rank ? `贏過 ${Math.round(rank.pct)}%` : '');

/** VERSION 3 range notes: a caution when no MA in the range worked as a boundary, and why a held pick differs from the new best. */
export function MaRangeNotes({ range }: { range: MaRecommendationRange }) {
  const heldNote = range.held && range.computedFinal !== range.final;
  if (!range.unsuitable && !heldNote) return null;
  return <>
    {range.unsuitable && <p className="ws-ma-reco-note ws-ma-reco-caution" role="note">反手回測為負，此區間均線僅供參考</p>}
    {heldNote && <p className="ws-ma-reco-note ws-ma-reco-held">沿用舊線（本次試算 MA{range.computedFinal}，差距未達換線門檻）</p>}
  </>;
}

/** VERSION 3 backtest settings (cost, reference pool, adjusted prices); renders nothing when none is present. */
export function MaMetaLine({ data }: { data: MaRecommendationData }) {
  const parts = maMetaParts(data);
  return parts.length ? <p className="ws-ma-reco-status ws-ma-reco-meta">{parts.join(' · ')}</p> : null;
}

/** Keep the price basis visible when users apply selector periods to the chart. */
export function MaPriceBasisNote({ adjusted, restored = false, kind = null }: { adjusted: boolean; restored?: boolean; kind?: ReturnType<typeof maInstrumentKind> }) {
  if (kind) return <p className="ws-ma-reco-note ws-ma-reco-caution" role="note">選線規則與分數是用股票訂的，用在{kind}還沒有驗證，請搭配自己的判斷。</p>;
  return <p className="ws-ma-reco-status ws-ma-price-basis" role="note">
    {adjusted ? '選線使用已還原股利價格；' : '選線資料未標示已還原股利；'}{restored ? adjusted ? '圖表均線也已還原股利。' : '圖表均線已還原股利，除息附近可能不同。' : '圖表均線使用拆股調整、未還原股利的價格，除息附近可能不同。'}套用的是 SMA 週期。
  </p>;
}

/** A legacy return stays available; its drawdown/trades must not be mixed with corrected windows. */
export function MaBacktestMetrics({ range, comparable }: { range: MaRecommendationRange; comparable: boolean }) {
  const final = range.candidates.find((candidate) => candidate.period === range.final);
  const trades = final?.sarTrades;
  return <>
    {percent(final?.sarReturn ?? null)}
    {range.windowYears ? <small>近 {range.windowYears} 年</small> : null}
    {comparable && <>
      <small>最大回撤 {percent(final?.sarDrawdown ?? null)}</small>
      <small>交易 {trades !== null && trades !== undefined && Number.isInteger(trades) && trades >= 0 ? trades : '—'} 次</small>
    </>}
  </>;
}

/** One toggle button per candidate period (shared by the current and the experimental v2 tables). */
function CandidateButton({ period, star, score, extra, applied, disabled = false, onToggle }: {
  period: number;
  star: boolean;
  score: number | null;
  /** Secondary score shown under the period, e.g. 「2年 63」. */
  extra?: string;
  applied: readonly number[];
  disabled?: boolean;
  onToggle: (period: number) => void;
}) {
  const present = applied.includes(period);
  return <button type="button" className="ghost-button ws-ma-candidate"
    aria-label={present ? `取消套用 SMA ${period}` : `套用 SMA ${period}`}
    aria-pressed={present}
    disabled={disabled}
    onClick={() => onToggle(period)}>
    {star ? '★' : ''}{period}{scoreText(score)}{present ? ' ✓' : ''}
    {extra && <small className="ws-ma-candidate-extra">{extra}</small>}
  </button>;
}

/** Experimental selector v2 (not validated): shown for comparison, never replaces the current picks. */
function MaRecommendationV2({ v2, applied, disabled, onToggle, onApply }: {
  v2: MaRecommendationV2;
  disabled: boolean;
  applied: readonly number[];
  onToggle: (period: number) => void;
  onApply: (periods: readonly number[]) => void;
}) {
  const { short, medium, long, suitability, rank } = v2;
  const shortCandidates = [...short.candidates, ...short.relaxed.filter((c) => !short.candidates.some((d) => d.period === c.period))];
  const shortShown = shortCandidates.filter((c) => c.period === short.final1 || c.period === short.final2 || short.candidates.includes(c));
  const second = short.final2 === null ? '無第二條' : short.secondSource === 'relaxed' ? '第二條放寬' : null;
  const periods = v2Periods(v2);
  const missing = periods.filter((p) => !applied.includes(p));
  const suit = (label: string, value: number | null, r?: { pct: number } | null) =>
    value === null ? null : <li key={label}>{label} {Math.round(value)}{r ? `（${beats(r)}）` : ''}</li>;
  return (
    <details className="help-disclosure ws-ma-v2" data-testid="ma-recommendation-v2">
      <summary>實驗選線 v2（尚未驗證）：短 {short.final1}{short.final2 === null ? '' : `／${short.final2}`} · 中 {medium.final} · 長 {long.final}</summary>
      <div className="help-disclosure-body">
        <p className="ws-ma-reco-status">
          短期 {short.min}–{short.max} 看近 2 年選 2 條、中期 {medium.min}–{medium.max} 看近 3 年選 1 條，長期同現行。只供比較，不取代上面的建議；規則只在舊區間驗證過。
        </p>
        <table className="ws-ma-reco-table">
          <thead>
            <tr>
              <th scope="col">區間</th>
              <th scope="col">候選（2 年分數，★＝v2 選線）</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">短期<small>{short.min}–{short.max}</small>{second && <small>{second}</small>}</th>
              <td>
                <div className="ws-ma-candidates">
                  {shortShown.map((c) => <CandidateButton key={c.period} period={c.period} star={c.period === short.final1 || c.period === short.final2}
                    score={c.score2y} extra={c.score1y === null ? undefined : `1年 ${Math.round(c.score1y)}`} applied={applied} disabled={disabled} onToggle={onToggle} />)}
                </div>
              </td>
            </tr>
            <tr>
              <th scope="row">中期<small>{medium.min}–{medium.max}</small></th>
              <td>
                <div className="ws-ma-candidates">
                  {(medium.candidates.some((c) => c.period === medium.final) ? medium.candidates : [...medium.candidates, { period: medium.final, score3y: null }])
                    .map((c) => <CandidateButton key={c.period} period={c.period} star={c.period === medium.final}
                      score={c.score3y} extra="3年" applied={applied} disabled={disabled} onToggle={onToggle} />)}
                </div>
              </td>
            </tr>
            <tr>
              <th scope="row">長期</th>
              <td>
                <div className="ws-ma-candidates">
                  <CandidateButton period={long.final} star score={null} extra="同現行" applied={applied} disabled={disabled} onToggle={onToggle} />
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <ul className="ws-ma-v2-suitability">
          {suit('短期 2 年最高分', suitability.short2y, rank?.short2y)}
          {suit('短期 1 年最高分', suitability.short1y, rank?.short1y)}
          {suit('中期 3 年最高分', suitability.mid3y, rank?.mid3y)}
        </ul>
        <button type="button" className="ghost-button" disabled={disabled || !missing.length} onClick={() => onApply(periods)}>
          {missing.length ? '套用 v2 全部' : 'v2 已全部套用'}
        </button>
      </div>
    </details>
  );
}

type RecommendationProps = {
  active?: boolean;
  store: AppStore;
  symbol: string;
  timeframe: Timeframe;
  indicators: readonly IndicatorInstance[];
  savedStock?: ParameterStock;
  parameterError?: string | null;
  onNotice: (message: string) => void;
};

export function MaRecommendation(props: RecommendationProps) {
  const { store, symbol, timeframe, indicators } = props;
  const [editor, setEditor] = useState(timeframe !== '1D');
  useEffect(() => setEditor(timeframe !== '1D'), [symbol, timeframe]);
  return <div className="ws-ma-timeframes">
    <details key={`${symbol}:${timeframe}`} className="timeframe-ma-editor" open={editor} onToggle={event => setEditor(event.currentTarget.open)}>
      <summary>自訂 {timeframe} 均線／畫線</summary>
      {props.active !== false && editor && <IndicatorPanel key={`${symbol}:${timeframe}`} store={store} symbol={symbol} timeframe={timeframe} indicators={indicators.filter(indicator => indicator.scope.timeframe === timeframe)} />}
    </details>
    {timeframe === '1D' ? <DailyMaRecommendation {...props} /> : <HelpDisclosure label="日 K 建議與監控參數"><DailyMaRecommendation {...props} /></HelpDisclosure>}
  </div>;
}

function DailyMaRecommendation({
  store,
  symbol,
  timeframe,
  indicators,
  savedStock,
  parameterError,
  onNotice,
}: RecommendationProps) {
  const [loaded, setLoaded] = useState<{ symbol: string; result: MaRecommendationLoadResult }>();
  // Daily SMAs are the stock's shared MA parameters when synced: keep the 4-line limit here too.
  const { parameters: synced, view: syncIssue, info: syncInfo } = useStockMaSyncState(symbol, '1D');
  // Index charts share one MA set that only the administrator edits; everyone else can look but not apply.
  const readOnly = useIndexMaReadOnly(symbol, '1D');
  const limitMessage = parameterLimitMessage(syncInfo?.kind ?? 'stock');
  const kind = maInstrumentKind(symbol);
  const dividendChoice = useSyncExternalStore(sitePreferences.subscribe, sitePreferences.get).dividends;
  const restored = !isIndexSymbol(symbol) && restoresDividends(getMarketProfile(symbol).market, dividendChoice);
  const overLimit = (adding: readonly number[]) => !!synced
    && new Set([...parameterChartPeriods(indicators, '1D', synced), ...adding]).size > MAX_PARAMETER_MAS;
  useEffect(() => {
    const abort = new AbortController();
    void fetchMaRecommendation(symbol, undefined, fetch, abort.signal).then((result) => {
      if (!abort.signal.aborted) setLoaded({ symbol, result });
    });
    return () => abort.abort();
  }, [symbol]);
  const result = loaded?.symbol === symbol ? loaded.result : undefined;
  const data = result?.status === 'ok' ? result.data : undefined;
  const periods = data ? recommendedPeriods(data) : [];
  const missing = missingRecommended(indicators, periods);
  const applied = appliedDailySmaPeriods(indicators);
  const apply = (selected: readonly number[]) => {
    if (overLimit(missingRecommended(indicators, selected))) { onNotice(limitMessage); return; }
    const added = applyRecommended(store, symbol, selected);
    onNotice(added.length
      ? `已在日線圖加入 SMA ${added.join(' / ')}。`
      : `日線圖已有 SMA ${selected.join(' / ')}，已切換到日線。`);
  };
  const toggle = (period: number) => {
    if (!applied.includes(period) && overLimit([period])) { onNotice(limitMessage); return; }
    const changed = toggleRecommended(store, symbol, period);
    onNotice(changed.added ? `已在日線圖加入 SMA ${period}。`
      : changed.removed ? `已從日線圖移除 SMA ${period}${changed.locked ? ' 的未鎖定均線；同參數鎖定均線仍保留。' : '。'}`
        : `SMA ${period} 已鎖定，請先解鎖後再取消套用。`);
  };
  const link = maSelectorLink(symbol);
  const comparable = data ? hasComparableMaWindow(data) : false;
  const ranges = data ? MA_RANGE_KEYS.map((key) => data.ranges.find((range) => range.key === key)!) : [];
  return (
    <div className="ws-ma-reco" data-testid="ma-recommendation" aria-busy={!result}>
      <dl className="ws-volatility-values">
        <div title="ma-selector 依日線選出「最能分出多空」的 SMA：短期 15–33、中期 34–45、長期 46–110（股票每 3 個月、指數與商品每月更新一次）。括號內為結構分數。">
          <dt>建議均線</dt>
          <dd>
            {data
              ? ranges.map((range) => `${MA_RANGE_LABELS[range.key].slice(0, 1)} ${range.final}${scoreText(scoreOf(range))}`).join(' · ')
              : '—'}
          </dd>
        </div>
      </dl>
      <p className="ws-ma-reco-status">
        {!result
          ? '建議均線載入中'
          : result.status === 'ok'
            ? `日線至 ${result.data.asof}${result.data.limited ? ' · 資料不足 3.5 年，中長期僅供參考' : ''}`
            : result.message}
      </p>
      {data && <MaMetaLine data={data} />}
      {data && <MaPriceBasisNote adjusted={data.adjusted} restored={restored} kind={kind} />}
      {data && syncInfo?.kind === 'index' && <p className="ws-ma-reco-status" role="note">{readOnly ? `${INDEX_READ_ONLY_MESSAGE}，這裡只供查看。` : '套用會改掉共用的指數均線，日報與提醒也用同一組。'}</p>}
      {savedStock && parameterMAs(savedStock).length > 0 && <p className="ws-ma-reco-status" data-testid="stock-ma-parameters">
        個股均線（所有清單共用）：{parameterMAs(savedStock).join(' / ')}{synced ? (syncIssue ? '（尚未同步）' : '（已同步）') : ''}
      </p>}
      {parameterError && <p role="status">{parameterError}</p>}
      {data && (
        <>
          <div className="ws-ma-reco-actions">
            <button
              type="button"
              className="primary-button"
              disabled={(readOnly && missing.length > 0) || (!missing.length && timeframe === '1D')}
              onClick={() => apply(periods)}
            >
              {missing.length ? '套用全部建議' : timeframe === '1D' ? '建議已套用' : '切到日線查看'}
            </button>
          </div>
          <p className="ws-ma-reco-status" role="note">{comparable
            ? '跨區間持倉以起點前一日收盤重新計價，並按逐日市值計算回撤；報酬與交易次數採同一觀察窗。'
            : '舊版回測視窗：保留報酬供參考；與新版視窗不可直接比較，暫不顯示回撤與交易次數。'}</p>
          <table className="ws-ma-reco-table">
            <thead>
              <tr>
                <th scope="col">區間</th>
                <th scope="col">候選（點選套用／取消，★＝建議）</th>
                <th scope="col">反手報酬</th>
              </tr>
            </thead>
            <tbody>
              {ranges.map((range) => {
                return (
                  <tr key={range.key}>
                    <th scope="row">
                      {MA_RANGE_LABELS[range.key]}
                      <small>
                        {range.min}–{range.max}
                      </small>
                      {range.rank && <small title={`區間最高分 ${range.rank.best}，在 ${range.rank.n} 檔基準股票的區間最高分中${beats(range.rank)}`}>{beats(range.rank)}</small>}
                    </th>
                    <td>
                      <div className="ws-ma-candidates">
                        {selectableCandidates(range).map((candidate) => (
                          <CandidateButton key={candidate.period} period={candidate.period} star={candidate.period === range.final} score={candidate.score}
                            extra={'score2y' in candidate && candidate.score2y !== null ? `2年 ${Math.round(candidate.score2y)}` : undefined}
                            applied={applied} disabled={readOnly} onToggle={toggle} />
                        ))}
                      </div>
                      <MaRangeNotes range={range} />
                    </td>
                    <td>
                      <MaBacktestMetrics range={range} comparable={comparable} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <MaBreakoutOdds ranges={ranges} />
          {data.v2 && <MaRecommendationV2 v2={data.v2} applied={applied} disabled={readOnly} onToggle={toggle} onApply={apply} />}
          <HelpDisclosure label="建議均線與分數說明">
            {ranges.map((range) => `${MA_RANGE_LABELS[range.key]} ${range.min}–${range.max}`).join('、')}（{kind ? '每月' : '每檔每 3 個月'}更新一次），括號內為結構分數。分數＝結構分數（0–100）：突破、二日、回測、雜訊、糾結等指標相對 {maReferenceDescription(data)}的百分位加權，越高越能分出多空。候選＝與最高分相差 ≤15 分；建議＝多空反手報酬距最佳
            ≤5 個百分點者中分數最高，所以★不一定是分數最高的那條。{data.shortRule && '短期加重雜訊與糾結、二日不計分；新線沒有比舊線高出 10 分以上就沿用舊線（每月底檢查）。'}反手報酬為歷史模擬，不代表未來績效。{kind ?? '股票'}適合度{' '}
            {data.suitability.short === null ? '—' : `${Math.round(data.suitability.short)} / 100`}。
            「贏過 X%」＝這檔的區間最高分（平滑後）在 {maReferenceDescription(data)}各自的區間最高分中贏過幾 %；「2年」＝同一個短期公式在近 2 年的分數，短期與中期可以用同一把尺比較。兩者只是參考，不影響選線。
          </HelpDisclosure>
        </>
      )}
      <a href={link} target="_blank" rel="noopener noreferrer">
        {data ? '在 ma-selector 查看完整候選、判定圖與回測 ↗' : `在 ma-selector 即時計算這${kind ? `個${kind}` : '檔股票'} ↗`}
      </a>
    </div>
  );
}
