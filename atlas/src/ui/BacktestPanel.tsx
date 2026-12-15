import { EquityChart } from './EquityChart';
import { BacktestPeriodRange } from './BacktestPeriodRange';
import { HelpDisclosure } from './HelpDisclosure';
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { barDateText } from './barDateText';
import { closedBars, type BarResult, type Timeframe } from '../market-data/MarketDataProvider';
import { getMarketProfile, marketDateTime, sessionDate, US_SYMBOL_REGEX, type MarketProfile } from '../market-data/MarketProfile';
import { barEndTime } from '../market-data/MarketTiming';
import { marketCalendar } from '../market-data/MarketCalendar';
import { worldAssetFor } from '../market-data/worldAssets';
import { runBacktest } from '../strategy/BacktestEngine';
import type {
  MovingAverageType,
  StrategyDirection,
  StrategyResult,
} from '../strategy/types';
import { reportError } from '../errors/UserErrors';

const inputHints = {
  period: '參考均線週期請輸入 1 到 5000 的整數。',
  above: '均線上方百分比請輸入大於或等於 0 的數字。',
  below: '均線下方百分比請輸入 0 到 99.99 之間的數字。',
  capital: '初始資金至少為 0.01。',
  commission: '手續費請輸入 0 到 10000 個基點，或留空。',
  sellTax: '賣出證交稅請輸入 0 到 10000 個基點，或留空。',
  slippage: '滑價請輸入 0 到 9999.99 個基點，或留空。',
} as const;
type InputKey = keyof typeof inputHints;

interface BacktestPanelProps {
  symbol: string;
  timeframe: Timeframe;
  result: BarResult | null;
  market?: MarketProfile;
  refreshDaily?: (signal: AbortSignal) => Promise<BarResult>;
  onResult: (result: StrategyResult | null) => void;
}

function numberText(value: number, digits = 2) {
  return Number.isFinite(value)
    ? value.toLocaleString(undefined, {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
      })
    : '—';
}

function priceText(value: number, currency: string) {
  return `${currency} ${numberText(value)}`;
}

function percentText(value: number) {
  return `${(value * 100).toFixed(2)}%`;
}

/** A late fetch alone can't certify today's daily OHLC; require final same-session price evidence. */
export function verifiedBacktestDaily(result: BarResult, market: MarketProfile, day: string): boolean {
  const last = result.bars.at(-1);
  const weekday = new Date(day + 'T00:00:00Z').getUTCDay();
  if (!last || !(weekday >= 1 && weekday <= 5) || result.closedSessions?.includes(day)
    || sessionDate(last.time, market) !== day) return false;
  const end = barEndTime(last.time, '1D', market);
  if (result.archive?.lastDate === day) return Number.isFinite(end);
  const asOf = result.asOf ?? 0;
  if (asOf < end) return false;
  const print = result.quote?.regularSessionPrint ?? result.quote;
  return !!print && print.asOf >= end && print.asOf <= asOf && sessionDate(print.asOf, market) === day
    && Math.abs(print.price - last.close) < 0.005;
}

export function BacktestPanel({ symbol, timeframe, result, market, refreshDaily, onResult }: BacktestPanelProps) {
  const dateText = (value: number | null | undefined) =>
    value == null ? '—' : barDateText(value, symbol, timeframe, market ?? result?.market);
  const currency =
    market?.currency ?? result?.market?.currency ?? getMarketProfile(symbol).currency;
  const [slowType, setSlowType] = useState<MovingAverageType>('SMA');
  const [slowPeriod, setSlowPeriod] = useState('21');
  const [entryAbovePct, setEntryAbovePct] = useState('0');
  const [exitBelowPct, setExitBelowPct] = useState('0');
  const [direction, setDirection] = useState<StrategyDirection>('long');
  const panelMarket = market ?? result?.market ?? getMarketProfile(symbol);
  const isTaiwan = panelMarket.market === 'TW';
  const [initialCapital, setInitialCapital] = useState(isTaiwan ? '1000000' : '10000');
  const [commissionBps, setCommissionBps] = useState(isTaiwan ? '14.25' : '');
  const [sellTaxBps, setSellTaxBps] = useState(isTaiwan ? '30' : '');
  const [refreshing, setRefreshing] = useState(false);
  const activeRun = useRef<AbortController | null>(null);
  useEffect(() => () => activeRun.current?.abort(), [symbol, timeframe]);
  const [slippageBps, setSlippageBps] = useState('');
  const [output, setOutput] = useState<StrategyResult | null>(null);
  const [closedBarCount, setClosedBarCount] = useState<number | null>(null);
  const [includedSessionCloseObservations, setIncludedSessionCloseObservations] = useState(0);
  const [error, setError] = useState('');
  const formId = useId();
  const [invalid, setInvalid] = useState<readonly InputKey[]>([]);
  // Read the browser's actual constraints, including badInput on unfinished numeric input.
  const inspect = (form: HTMLFormElement) => {
    const fields = (Object.keys(inputHints) as InputKey[]).filter(key => {
      const field = form.elements.namedItem(key);
      return field instanceof HTMLInputElement && !field.validity.valid;
    });
    setInvalid(fields);
    return fields.length === 0;
  };
  const inputProps = (key: InputKey) => ({
    name: key,
    'aria-invalid': invalid.includes(key) || undefined,
    'aria-describedby': invalid.includes(key) ? `${formId}-${key}-error` : undefined,
  });
  const useUsCalendar = result?.market?.market === 'US' && result.session === 'regular'
    && result.dataState !== 'simulated' && result.asOf !== undefined
    && timeframe !== '1M' && US_SYMBOL_REGEX.test(symbol) && !worldAssetFor(symbol);
  const [calendarPending, setCalendarPending] = useState(false);
  useEffect(() => {
    if (!useUsCalendar) {
      setCalendarPending(false);
      return;
    }
    let active = true;
    setCalendarPending(true);
    void marketCalendar.ensure(Date.now()).finally(() => { if (active) setCalendarPending(false); });
    return () => { active = false; };
  }, [useUsCalendar, symbol]);

  const clearRun = useCallback(() => {
    activeRun.current?.abort();
    activeRun.current = null;
    setRefreshing(false);
    setOutput(null);
    setClosedBarCount(null);
    setIncludedSessionCloseObservations(0);
    setError('');
    onResult(null);
  }, [onResult]);

  useEffect(clearRun, [symbol, timeframe, result, clearRun]);

  const run = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (activeRun.current || (useUsCalendar && calendarPending)) return;
    if (!inspect(event.currentTarget)) return;
    setError('');
    setIncludedSessionCloseObservations(0);
    const runController = new AbortController();
    activeRun.current = runController;
    try {
      if (!result) throw new Error('請等圖表 K 棒載入後再執行回測。');
      const now = Date.now() / 1000;
      const profile = market ?? result.market ?? getMarketProfile(symbol);
      let snapshot = result;
      const today = sessionDate(now, profile);
      const sessionClose = marketDateTime(today, profile.sessionCloseMinutes, profile);
      const weekday = new Date(today + 'T00:00:00Z').getUTCDay();
      if (profile.market === 'TW' && timeframe === '1D' && result.dataState !== 'simulated' &&
          refreshDaily && weekday >= 1 && weekday <= 5 && !result.closedSessions?.includes(today) && now >= sessionClose &&
          !verifiedBacktestDaily(result, profile, today)) {
        setRefreshing(true);
        // Verify fresh OHLC, not a late wall clock or a 13:25 quote attached to old bars.
        try {
          const fresh = await refreshDaily(runController.signal);
          if (verifiedBacktestDaily(fresh, profile, today)) {
            // The archive provider can initially return a short overlap: retain only the days preceding it.
            const prior = result.bars.filter((bar) => sessionDate(bar.time, profile) < sessionDate(fresh.bars[0].time, profile));
            snapshot = { ...fresh, bars: [...prior, ...fresh.bars] };
          }
        } catch { /* Keep the last verified candle and report the actual ending date. */ }
      }
      if (runController.signal.aborted) return;
      const asOf = snapshot.asOf ?? now;
      const bars = closedBars({ ...snapshot, market: profile }, timeframe, asOf,
        useUsCalendar ? marketCalendar : undefined).filter((bar) =>
        profile.market !== 'TW' || timeframe !== '1D' || snapshot.dataState === 'simulated' ||
        sessionDate(bar.time, profile) !== today || verifiedBacktestDaily(snapshot, profile, today));
      setClosedBarCount(bars.length);
      if (!bars.length) throw new Error('此週期沒有已收盤的 K 棒可用。');
      const slow = Number(slowPeriod),
        upper = Number(entryAbovePct),
        lower = Number(exitBelowPct),
        capital = Number(initialCapital);
      if (!Number.isInteger(slow) || slow < 1 || slow > 5000)
        throw new Error('參考均線週期必須是 1 到 5000 的整數。');
      if (!entryAbovePct.trim() || !Number.isFinite(upper) || upper < 0)
        throw new Error('均線上方百分比必須大於或等於 0。');
      if (!exitBelowPct.trim() || !Number.isFinite(lower) || lower < 0 || lower >= 100)
        throw new Error('均線下方百分比必須介於 0 到 100（不含 100）。');
      if (!Number.isFinite(capital) || capital <= 0)
        throw new Error('初始資金必須大於 0。');

      const optionalCost = (value: string, label: string, maximum: number) => {
        if (!value.trim()) return undefined;
        const parsed = Number(value);
        if (
          !Number.isFinite(parsed) ||
          parsed < 0 ||
          (label === 'Slippage' ? parsed >= maximum : parsed > maximum)
        ) {
          throw new Error(
            label === 'Slippage'
              ? '滑價必須介於 0 到 10000 個基點（不含 10000）。'
              : label === 'Tax' ? '賣出證交稅必須介於 0 到 10000 個基點。' : '手續費必須介於 0 到 10000 個基點。',
          );
        }
        return parsed;
      };
      const commission = optionalCost(commissionBps, 'Commission', 10_000);
      const sellTax = isTaiwan ? optionalCost(sellTaxBps, 'Tax', 10_000) : undefined;
      const slippage = optionalCost(slippageBps, 'Slippage', 10_000);
      const next = runBacktest({
        config: {
          symbol,
          timeframe,
          kind: 'price-cross',
          fastType: slowType,
          slowType,
          fastPeriod: slow,
          slowPeriod: slow,
          direction,
          entryAbovePct: upper,
          exitBelowPct: lower,
        },
        closedBars: bars,
        initialCapital: capital,
        costs:
          commission === undefined && sellTax === undefined && slippage === undefined
            ? undefined
            : {
                ...(commission === undefined ? {} : { commissionBps: commission }),
                ...(sellTax === undefined ? {} : { sellTaxBps: sellTax }),
                ...(slippage === undefined ? {} : { slippageBps: slippage }),
              },
      });
      setOutput(next);
      const observationTimes = new Set(snapshot.sessionCloseObservations ?? []);
      setIncludedSessionCloseObservations(
        bars.filter((bar) => observationTimes.has(bar.time)).length,
      );
      onResult(next);
    } catch (caught) {
      setError(reportError('strategy', caught));
      setOutput(null);
      setClosedBarCount(0);
      onResult(null);
    } finally {
      if (activeRun.current === runController) {
        activeRun.current = null;
        if (!runController.signal.aborted) setRefreshing(false);
      }
    }
  };

  const adjustedText = result?.adjusted
    ? '資料來源標示 OHLC 已調整。'
    : '除權息與分割調整的正確性未經驗證；本工具不另行調整 OHLC 價格。';

  return (
    <section className="research-panel backtest-panel" aria-label={`${symbol} 策略回測`}>
      <div className="section-heading">
        <span>策略回測</span>
        <span>
          {symbol} · {timeframe} · {currency}
        </span>
      </div>
      <p className="small muted">
        {result ? `來源：${timeframe === '1D' && result.archive ? '歷史日 K（每日更新）' : result.source}${result.dataState === 'simulated' ? ' · 模擬資料' : ''}` : '等待圖表資料來源。'}
      </p>
      <HelpDisclosure label="回測執行與價格說明">
        研究用途：只使用已收盤 K 棒，以下一根 K 棒開盤價模擬成交；訊號不會下單。{adjustedText}
      </HelpDisclosure>
      <form className="research-form" onSubmit={run} onChange={(event) => {
        inspect(event.currentTarget);
        clearRun();
      }} onInvalid={(event) => {
        event.preventDefault();
        inspect(event.currentTarget);
      }}>
        <p className="small">均線百分比進出場</p>
        <div className="research-field-row">
            <label>
              參考均線
              <select
                aria-label="參考均線類型"
                value={slowType}
                onChange={(event) => setSlowType(event.target.value as MovingAverageType)}
              >
                <option value="SMA">SMA</option>
                <option value="EMA">EMA</option>
              </select>
            </label>
            <label>
              參考均線週期
              <input
                {...inputProps('period')}
                aria-label="參考均線週期"
                type="number"
                min="1"
                max="5000"
                step="1"
                value={slowPeriod}
                onChange={(event) => setSlowPeriod(event.target.value)}
                required
              />
            </label>
          </div>
        <div className="research-field-row">
          <label>
            均線上方 %（{direction === 'long' ? '進場' : '出場'}）
            <input
              {...inputProps('above')}
              aria-label="均線上方百分比"
              type="number"
              min="0"
              step="any"
              value={entryAbovePct}
              onChange={(event) => setEntryAbovePct(event.target.value)}
              required
            />
          </label>
          <label>
            均線下方 %（{direction === 'long' ? '出場' : '進場'}）
            <input
              {...inputProps('below')}
              aria-label="均線下方百分比"
              type="number"
              min="0"
              max="99.99"
              step="any"
              value={exitBelowPct}
              onChange={(event) => setExitBelowPct(event.target.value)}
              required
            />
          </label>
        </div>
        <HelpDisclosure label="均線百分比進出場說明">
          做多：收盤由下往上超過均線上方指定百分比時進場，收盤由上往下低於均線下方指定百分比時出場；做空則相反。等於門檻不觸發，0% 表示均線本身。訊號均於下一根已收盤 K 棒的開盤價成交。
        </HelpDisclosure>
        <label>
          部位方向
          <select
            aria-label="部位方向"
            value={direction}
            onChange={(event) => setDirection(event.target.value as StrategyDirection)}
          >
            <option value="long">做多</option>
            <option value="short">做空</option>
          </select>
        </label>
        <label>
          初始資金（{currency}）
          <input
            {...inputProps('capital')}
            aria-label="初始資金"
            type="number"
            min="0.01"
            step="any"
            value={initialCapital}
            onChange={(event) => setInitialCapital(event.target.value)}
            required
          />
        </label>
        <div className="research-field-row">
          <label>
            單邊手續費（買、賣各收，基點，選填）
            <input
              {...inputProps('commission')}
              aria-label="手續費基點"
              type="number"
              min="0"
              max="10000"
              step="any"
              value={commissionBps}
              onChange={(event) => setCommissionBps(event.target.value)}
              placeholder="0"
            />
          </label>
          <label>
            滑價（基點，選填）
            <input
              {...inputProps('slippage')}
              aria-label="滑價基點"
              type="number"
              min="0"
              max="9999.99"
              step="any"
              value={slippageBps}
              onChange={(event) => setSlippageBps(event.target.value)}
              placeholder="0"
            />
          </label>
        </div>
        {isTaiwan && <label>
          賣出證交稅（基點，選填）
          <input {...inputProps('sellTax')} aria-label="賣出證交稅基點" type="number" min="0" max="10000"
            step="any" value={sellTaxBps} onChange={(event) => setSellTaxBps(event.target.value)} placeholder="0" />
        </label>}
        <p className="small muted">
          {closedBarCount === null
            ? '只會使用已過收盤時間的 K 棒。'
            : `已選用 ${closedBarCount} 根已收盤 K 棒；尚未收盤的 K 棒不納入。`}
        </p>
        {invalid.length > 0 && <div role="alert">
          {invalid.map(key => <p className="research-error" id={`${formId}-${key}-error`} key={key}>{inputHints[key]}</p>)}
        </div>}
        <button className="primary-button" type="submit" disabled={!result || refreshing || invalid.length > 0 || (useUsCalendar && calendarPending)} style={{ minHeight: 44 }}>
          {refreshing ? '確認收盤 K 棒…' : '執行回測'}
        </button>
      </form>
      {error && (
        <p className="research-error" role="alert">
          {error}
        </p>
      )}
      {result && output && (
        <div className="backtest-results" aria-live="polite">
          <h3>模擬結果</h3>
          <p className="small muted">
            {output.status === 'insolvent' ? '已停止：資金不足' : '完成'} · 僅用已收盤 K 棒 ·
            以下一根 K 棒開盤價成交 · 不會自動交易。
          </p>
          <p className="small muted">成本設定：手續費 {output.assumptions.commissionBps} bp／每次買賣；
            {isTaiwan && `賣出證交稅 ${output.assumptions.sellTaxBps} bp；`}滑價 {output.assumptions.slippageBps} bp。</p>
          {includedSessionCloseObservations > 0 && (
            <p className="research-disclaimer" role="status">
              包含 {includedSessionCloseObservations} 筆資料來源回報的 13:30 收盤觀測點，視為瞬時樣本而非一般 K 棒。
            </p>
          )}
          {output.warning && (
            <p className="research-error" role="status">
              {output.warning}
            </p>
          )}
          {output.openPosition && (
            <p className="research-open-position" role="status">
              未平倉{output.openPosition.direction === 'long' ? '多單' : '空單'} · 進場{' '}
              {dateText(output.openPosition.entryTime)} 價格{' '}
              {priceText(output.openPosition.entryPrice, currency)} · 市值價{' '}
              {priceText(output.openPosition.markPrice, currency)}
            </p>
          )}
          <dl className="backtest-metrics">
            <div>
              <dt>已平倉交易</dt>
              <dd>{output.metrics.trades}</dd>
            </div>
            <div>
              <dt>勝率</dt>
              <dd>{percentText(output.metrics.winRate)}</dd>
            </div>
            <div>
              <dt>總報酬</dt>
              <dd>{percentText(output.metrics.totalReturn)}</dd>
            </div>
            <div>
              <dt>最大回撤</dt>
              <dd>{percentText(output.metrics.maxDrawdown)}</dd>
            </div>
            <div>
              <dt>平均每筆損益（{currency}）</dt>
              <dd>{priceText(output.metrics.averageTrade, currency)}</dd>
            </div>
            <div>
              <dt>獲利因子</dt>
              <dd>
                {output.metrics.profitFactor === null
                  ? '不適用'
                  : numberText(output.metrics.profitFactor)}
              </dd>
            </div>
            <div>
              <dt>持倉時間比</dt>
              <dd>{percentText(output.metrics.exposure)}</dd>
            </div>
            <div>
              <dt>期間</dt>
              <dd>
                {output.metrics.dateRange
                  ? timeframe === '1W' || timeframe === '1M'
                    ? <BacktestPeriodRange {...output.metrics.dateRange} timeframe={timeframe}
                        market={market ?? result.market ?? getMarketProfile(symbol)} observed={result.normalization?.currentPeriod} />
                    : `${dateText(output.metrics.dateRange.from)} – ${dateText(output.metrics.dateRange.to)}`
                  : '無資料'}
              </dd>
            </div>
          </dl>
          {output.hold && <>
            <h3>同期間買進持有</h3>
            <p>報酬 {percentText(output.hold.totalReturn)} · 最大回撤 {percentText(output.hold.maxDrawdown)}</p>
            <p className="small muted">首根開盤買進，末根收盤賣出，計入相同手續費與滑價{isTaiwan && '、賣出證交稅'}。策略未平倉部位按收盤價估值。</p>
            <EquityChart result={output} market={panelMarket} timeframe={timeframe} />
          </>}
          <details className="research-details">
            <summary>訊號（{output.signals.length}）</summary>
            {output.signals.length ? (
              <ol className="research-record-list">
                {output.signals.map((signal, index) => (
                  <li key={`${signal.time}-${signal.action}-${index}`}>
                    <b>{signal.action}</b> · {dateText(signal.time)} · 收盤{' '}
                    {priceText(signal.close, currency)}
                  </li>
                ))}
              </ol>
            ) : (
              <p className="small muted">此設定沒有任何訊號。</p>
            )}
          </details>
          <details className="research-details">
            <summary>已平倉交易（{output.trades.length}）</summary>
            {output.trades.length ? (
              <ol className="research-record-list">
                {output.trades.map((trade, index) => (
                  <li key={`${trade.entryTime}-${trade.exitTime}-${index}`}>
                    <b>{trade.direction === 'long' ? '多' : '空'}</b> · 進場 {dateText(trade.entryTime)}{' '}
                    {priceText(trade.entryPrice, currency)} · 出場 {dateText(trade.exitTime)}{' '}
                    {priceText(trade.exitPrice, currency)} · 損益{' '}
                    {priceText(trade.pnl, currency)} · 報酬 {percentText(trade.return)}
                  </li>
                ))}
              </ol>
            ) : (
              <p className="small muted">此期間沒有已平倉交易。</p>
            )}
          </details>
        </div>
      )}
    </section>
  );
}
