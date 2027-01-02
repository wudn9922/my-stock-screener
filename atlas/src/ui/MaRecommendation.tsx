import { HelpDisclosure } from './HelpDisclosure';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { restoresDividends, sitePreferences } from '../app/sitePreferences';
import { getMarketProfile, isIndexSymbol } from '../market-data/MarketProfile';
import type { AppStore } from '../app/AppStore';
import { indicatorColors, type IndicatorInstance } from '../indicators/IndicatorRegistry';
import type { Timeframe } from '../market-data/MarketDataProvider';
import {
  fetchMaRecommendation,
  maInstrumentKind,
  maMetaParts,
  maRangeLabel,
  hasComparableMaWindow,
  maReferenceDescription,
  maSelectorLink,
  recommendedPeriods,
  recommendedRanges,
  type MaRecommendation as MaRecommendationData,
  type MaRecommendationLoadResult,
  type MaRecommendationRange,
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
    : [...range.candidates, { period: range.final, score: null, sarReturn: null, sarDrawdown: null, sarWinRate: null, sarTrades: null, tests: null, odds: null }];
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
  if (!range.unsuitable && !heldNote && range.second === null) return null;
  return <>
    {range.unsuitable && <p className="ws-ma-reco-note ws-ma-reco-caution" role="note">反手回測為負，此區間均線僅供參考</p>}
    {heldNote && <p className="ws-ma-reco-note ws-ma-reco-held">沿用舊線（本次試算 MA{range.computedFinal}，差距未達換線門檻）</p>}
    {range.second !== null && <p className="ws-ma-reco-note ws-ma-reco-held">另一條可參考：MA{range.second}（差 10 天以上、分數不輸）</p>}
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

/** One toggle button per candidate period. */
function CandidateButton({ period, star, score, extra, applied, disabled = false, onToggle }: {
  period: number;
  star: boolean;
  score: number | null;
  /** Secondary score shown under the period, e.g. 「回測 7 次」. */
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
  const ranges = data ? recommendedRanges(data) : [];
  const twoRanges = !!data?.lineRule;
  return (
    <div className="ws-ma-reco" data-testid="ma-recommendation" aria-busy={!result}>
      <dl className="ws-volatility-values">
        <div title="ma-selector 依日線選出「最能分出多空」的 SMA（股票每 3 個月、指數與商品每月更新一次）。括號內為結構分數。">
          <dt>建議均線</dt>
          <dd>
            {data
              ? ranges.map((range) => `${maRangeLabel(range).slice(0, -1)} ${range.final}${scoreText(scoreOf(range))}`).join(' · ')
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
                      {maRangeLabel(range)}
                      <small>
                        {range.min}–{range.max}
                      </small>
                      {range.rank && <small title={`區間最高分 ${range.rank.best}，在 ${range.rank.n} 檔基準股票的區間最高分中${beats(range.rank)}`}>{beats(range.rank)}</small>}
                    </th>
                    <td>
                      <div className="ws-ma-candidates">
                        {selectableCandidates(range).map((candidate) => (
                          <CandidateButton key={candidate.period} period={candidate.period} star={candidate.period === range.final} score={candidate.score}
                            extra={candidate.tests === null ? undefined : `回測 ${candidate.tests} 次`}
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
          <HelpDisclosure label="建議均線與分數說明">
            {ranges.map((range) => `${maRangeLabel(range)} ${range.min}–${range.max}`).join('、')}（{kind ? '每月' : '每檔每 3 個月'}更新一次），括號內為結構分數。分數＝結構分數（0–100）：突破、回測、雜訊、糾結等指標相對 {maReferenceDescription(data)}的百分位加權，越高越能分出多空。候選＝與最高分相差 ≤15 分；建議＝多空反手報酬距最佳
            ≤5 個百分點者中分數最高，所以★不一定是分數最高的那條。{twoRanges && '候選一定是分數的高峰（比左右各 3 條都高）；較長的線（短中期 34 以上、長期 71 以上）要高出 10 分才取代較短的線；長期要近 3 年回測至少 6 次才算數；新線沒有比舊線高出 10 分以上就沿用舊線（每月底檢查）。'}反手報酬為歷史模擬，不代表未來績效。{kind ?? '股票'}適合度{' '}
            {data.suitability.short === null ? '—' : `${Math.round(data.suitability.short)} / 100`}。
            「贏過 X%」＝這檔的區間最高分（平滑後）在 {maReferenceDescription(data)}各自的區間最高分中贏過幾 %，只是參考，不影響選線。
          </HelpDisclosure>
        </>
      )}
      <a href={link} target="_blank" rel="noopener noreferrer">
        {data ? '在 ma-selector 查看完整候選、判定圖與回測 ↗' : `在 ma-selector 即時計算這${kind ? `個${kind}` : '檔股票'} ↗`}
      </a>
    </div>
  );
}
