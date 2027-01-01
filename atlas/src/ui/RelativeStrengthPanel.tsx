import { palette } from '../app/palette';
import { useEffect, useMemo, useRef, useState } from "react";
import { getCompletedResearchDailyResult } from "../app/dataSources";
import type { BarResult } from "../market-data/MarketDataProvider";
import { getMarketProfile } from "../market-data/MarketProfile";
import { researchBenchmarks, researchComparison, researchPeriods, type ResearchComparison } from '../app/stockResearchRoute';
import { customComparisonSymbol, hasComparableMarkets, hasPublishedComparisonListing, relativeStrength, stockRs, supportsCustomComparison } from "../pages/relativeStrength";
import { loadUniverse, type UniverseLoadResult } from '../report/universe';
import { TimeChart } from "./rates/TimeChart";
import { HelpDisclosure } from "./HelpDisclosure";
import { formatPercent } from "./format";
import { MarketDate } from './MarketDate';
import "./analysisComparisons.css";

const percent = (value: number) => `${value.toFixed(1)}%`;
const CUSTOM = 'custom-stock';
const US_BENCHMARK_NAMES = new Map([['SPY', '標普 500 ETF'], ['^IXIC', '那斯達克綜合指數']]);
export function RelativeStrengthPanel({ symbol, name, options, onChange }: {
  symbol: string; name?: string; options?: ResearchComparison; onChange?: (choice: ResearchComparison) => void;
}) {
  const tw = getMarketProfile(symbol).market === "TW";
  const [local, setLocal] = useState<ResearchComparison>({});
  const choices = researchBenchmarks(symbol);
  // Keep the mounted, hidden panel's choices when switching tabs.
  const lastOptions = useRef<ResearchComparison | undefined>(undefined);
  useEffect(() => {
    if (options !== undefined) lastOptions.current = { benchmark: options.benchmark, sessions: options.sessions };
  }, [options]);
  const selectedOptions = options ?? lastOptions.current ?? local;
  // Only the fixed benchmarks and period are shareable; a custom ticker stays local and is never read from the URL.
  const { benchmark: fixedBenchmark = choices[0][0], sessions = 63 } = researchComparison(symbol, selectedOptions.benchmark, selectedOptions.sessions);
  const select = (choice: ResearchComparison) => {
    setLocal(choice);
    onChange?.(choice);
  };
  const [custom, setCustom] = useState(false);
  const [draftSymbol, setDraftSymbol] = useState("");
  const [customSymbol, setCustomSymbol] = useState("");
  const [inputError, setInputError] = useState("");
  const benchmark = custom ? customSymbol : fixedBenchmark;
  const [loadState, setLoadState] = useState<{
    key: string;
    result: { stock: BarResult; benchmark: BarResult } | null;
  }>();
  const [attempt, setAttempt] = useState(0);
  const [universe, setUniverse] = useState<UniverseLoadResult>();
  useEffect(() => {
    let active = true;
    void loadUniverse().then(result => { if (active) setUniverse(result); });
    return () => { active = false; };
  }, [symbol]);
  const publishedUniverse = universe?.status === 'ok' ? universe.universe : undefined;
  const rs = publishedUniverse ? stockRs(publishedUniverse, symbol) : null;
  const listings = publishedUniverse?.markets[tw ? 'TW' : 'US']?.items;
  const listedName = (ticker: string) => listings?.find(item => item.symbol === ticker)?.name || ticker;
  const benchmarkName = (ticker: string) => US_BENCHMARK_NAMES.get(ticker)
    ?? choices.find(([id]) => id === ticker)?.[1] ?? listedName(ticker);
  const stockLabel = name?.trim() || listedName(symbol);
  const benchmarkLabel = benchmarkName(benchmark);
  const publishedListing = !custom || hasPublishedComparisonListing(symbol, benchmark, publishedUniverse);
  const waitingForListing = custom && !tw && !publishedListing && universe === undefined;
  const loadKey = `${symbol}/${benchmark}/${attempt}`;
  const settled = loadState?.key === loadKey ? loadState : undefined;
  const loaded = settled?.result;
  const unavailableMarket = !!(custom && loaded && !hasComparableMarkets(symbol, loaded.stock, loaded.benchmark));
  useEffect(() => {
    if (!benchmark || !publishedListing) return;
    let active = true;
    void Promise.all([getCompletedResearchDailyResult(symbol), getCompletedResearchDailyResult(benchmark)])
      .then(([stock, benchmark]) => {
        if (active) setLoadState({ key: loadKey, result: { stock, benchmark } });
      })
      .catch(() => {
        if (active) setLoadState({ key: loadKey, result: null });
      });
    return () => {
      active = false;
    };
  }, [symbol, benchmark, loadKey, publishedListing]);
  const comparison = useMemo(
    () =>
      loaded && !unavailableMarket
        ? relativeStrength(
            custom ? loaded.stock.bars.filter(bar => !bar.noTrade) : loaded.stock.bars,
            custom ? loaded.benchmark.bars.filter(bar => !bar.noTrade) : loaded.benchmark.bars,
            symbol,
            benchmark,
            sessions,
          )
        : null,
    [loaded, unavailableMarket, custom, symbol, benchmark, sessions],
  );
  const lines = useMemo(
    () =>
      comparison
        ? [
            {
              id: symbol,
              color: palette.accent,
              points: comparison.points.map((point) => ({
                time: point.time,
                value: point.stock,
              })),
            },
            {
              id: benchmark,
              color: palette.warn,
              points: comparison.points.map((point) => ({
                time: point.time,
                value: point.benchmark,
              })),
            },
          ]
        : [],
    [comparison, symbol, benchmark],
  );
  return (
    <section className="analysis-comparison" aria-label="個股與大盤強弱比較">
      <h3>相對大盤</h3>
      <div className="analysis-rs" data-testid="stock-rs">
        <span>RS 百分位 <small>1–99</small></span>
        <b>{rs ? rs.rank : '—'}</b>
        <small>{!universe ? '載入全市場 RS…' : rs
          ? <>{tw ? '台股' : '美股'}全市場 · 基準 {benchmarkName(rs.benchmark)} · RS 百分位資料日{' '}
            <MarketDate value={rs.date} />（全市場每晚更新）{rs.stale ? '（舊資料）' : ''}</>
          : universe.status === 'error' ? '全市場 RS 暫時無法取得' : '全市場 RS 尚無可用資料'}</small>
        {comparison && <small>走勢至 <MarketDate value={comparison.end} /></small>}
      </div>
      <div className="analysis-controls">
        <label>
          比較基準
          <select
            aria-label="比較基準"
            value={custom ? CUSTOM : fixedBenchmark}
            onChange={(event) => {
              if (event.target.value === CUSTOM) return setCustom(true);
              setCustom(false);
              select({ benchmark: event.target.value, sessions });
            }}
          >
            {choices.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
            {supportsCustomComparison(symbol) && <option value={CUSTOM}>自訂股票／ETF</option>}
          </select>
        </label>
        <label>
          比較期間
          <select
            aria-label="相對強弱期間"
            value={sessions}
            onChange={(event) => select({ benchmark: fixedBenchmark, sessions: Number(event.target.value) })}
          >
            {researchPeriods.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {custom && (
        <form
          className="analysis-controls analysis-custom-controls"
          onSubmit={(event) => {
            event.preventDefault();
            const validated = customComparisonSymbol(draftSymbol, symbol);
            if (validated.symbol === null) return setInputError(validated.error);
            setDraftSymbol(validated.symbol);
            setInputError("");
            setCustomSymbol(validated.symbol);
          }}
        >
          <label>
            比較股票代號
            <input
              type="text"
              autoCapitalize="characters"
              autoComplete="off"
              spellCheck={false}
              maxLength={16}
              placeholder={tw ? "2317.TW" : "NVDA"}
              aria-invalid={!!inputError}
              aria-describedby={inputError ? "rs-custom-symbol-error" : "rs-custom-symbol-hint"}
              value={draftSymbol}
              onChange={(event) => {
                setDraftSymbol(event.target.value);
                setInputError("");
              }}
            />
          </label>
          <button type="submit" className="ghost-button">套用比較</button>
          <p id="rs-custom-symbol-hint" className="analysis-caption">
            {tw ? "限台股（台幣）；請加 .TW（上市）或 .TWO（上櫃）。" : "限選股報表或封存名單可確認的美股及 ETF（美元），例如 NVDA、QQQ。"}
          </p>
          {inputError && <p id="rs-custom-symbol-error" role="alert">{inputError}</p>}
        </form>
      )}
      {!benchmark ? (
        <p role="status">輸入另一檔股票或 ETF 代號後，選擇套用比較。</p>
      ) : waitingForListing ? (
        <p role="status">確認美股掛牌資料…</p>
      ) : !publishedListing ? (
        <p role="status">選股報表與封存名單無法確認這兩檔的美股掛牌，暫不比較。</p>
      ) : unavailableMarket ? (
        <p role="status">無法確認兩檔行情的市場與幣別相同，暫不比較。</p>
      ) : settled && loaded === null ? (
        <p role="alert">
          {custom ? `無法取得 ${benchmark} 的比較行情，請確認代號或稍後重試。` : "無法取得比較行情，請稍後重試。"}{" "}
          <button
            type="button"
            className="ghost-button"
            onClick={() => setAttempt((n) => n + 1)}
          >
            重試比較
          </button>
        </p>
      ) : !loaded ? (
        <p role="status">載入比較行情…</p>
      ) : !comparison ? (
        <p role="status">共同交易日不足，暫無法比較。</p>
      ) : (
        <>
          <p className="analysis-stat" data-testid="relative-strength-result">
            {stockLabel} {formatPercent(comparison.stockReturn)} · {benchmarkLabel}{" "}
            {formatPercent(comparison.benchmarkReturn)}
            <br />
            <b>
              {comparison.excess >= 0 ? "領先" : "落後"}{custom ? benchmarkLabel : "大盤"}{" "}
              {Math.abs(comparison.excess).toFixed(2)} 個百分點
            </b>
          </p>
          <TimeChart
            lines={lines}
            format={percent}
            ariaLabel={custom ? `${stockLabel} 與 ${benchmarkLabel} 累積報酬比較` : "個股與大盤累積報酬比較"}
            zeroLine
            className="analysis-time-chart"
          />
          <p className="analysis-caption">
            <span data-testid="research-return-range">起點 <MarketDate value={comparison.start} /> · 至 <MarketDate value={comparison.end} /></span> · {comparison.sessions}{" "}
            個共同交易日 · 藍：{stockLabel}／金：{benchmarkLabel}
          </p>
          <HelpDisclosure label="相對強弱計算與來源">
            RS 百分位沿用全市場選股報表的排名（1–99），越高越強，是 3／6／9／12 個月相對報酬加權（40/20/20/20）後的市場排名；固定使用報表的市場基準與資料日，不隨下方比較期間或基準切換。未有全市場排名時不推估。
            共同起點歸零，比較價格累積報酬；超額報酬＝個股報酬減比較基準報酬，不含股息。僅使用雙方皆有資料的交易日，不補值。
            {comparison.sessions < sessions
              ? "歷史不足所選期間，顯示實際可比範圍。"
              : ""}
            來源：{loaded.stock.source}／{loaded.benchmark.source}
            ，延遲行情，最新日可能仍在交易中。
          </HelpDisclosure>
        </>
      )}
    </section>
  );
}
