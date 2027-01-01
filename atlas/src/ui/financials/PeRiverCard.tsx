import { Suspense, lazy, useEffect, useMemo, useState, type ReactNode } from 'react';
import { RefreshCw } from 'lucide-react';
import { type FinancialHistory } from '../../fundamentals/FinancialHistory';
import { getValuation, reconciledUsTtm, TTM_SIGN_CONFLICT, type Valuation } from '../../fundamentals/ValuationProvider';
import { ZONE_TEXT, buildPeRiver, formatMultiple, zoneOf, type PriceBar } from '../../fundamentals/peRiver';
import { marketCalendar } from '../../market-data/MarketCalendar';
import { peObservationTime } from '../../market-data/peSessionTiming';
import { calendarDate, getMarketProfile } from '../../market-data/MarketProfile';
import { PanelBoundary } from '../PanelBoundary';
import { FoldCard } from './FoldCard';
import { FinancialNote } from './FinancialNote';
import { Skeleton } from '../PageState';
import { BAND_COLORS, buildRiverChartData } from './peRiverChartData';
import { currentBasisLabel, coverageText, delayText, epsBasisText, excludedText, pendingText, percentileText, premiumText, shortWarning, unavailableDetail } from './peRiverText';
import { weeklyPriceEvidence, type WeeklyPriceEvidence } from './weeklyPeBasis';
import './peRiver.css';

// lightweight-charts is only fetched once there is a river to draw.
const PeRiverChart = lazy(() => import('./PeRiverChart'));

export type PriceLoad =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ok'; bars: PriceBar[]; priceBasis: string | undefined; asOfSec: number; stale: boolean; evidence?: WeeklyPriceEvidence };

/** Weekly bars come with their own price basis; 10 years is what the provider offers for 1W. */
export async function loadWeeklyPrices(symbol: string, signal: AbortSignal): Promise<PriceLoad> {
  try {
    const { marketProvider } = await import('../../app/dataSources');
    const provider = marketProvider();
    const market = getMarketProfile(symbol);
    const calendar = market.market === 'US' ? marketCalendar.ensure(Date.now()) : Promise.resolve();
    let result = await provider.getBars(symbol, '1W', undefined, signal);
    if (result.archive && provider.getOlderBars) {
      try { result = await provider.getOlderBars(symbol, '1W', result, signal); }
      catch (error) { signal.throwIfAborted(); void error; /* retain the available archive */ }
    }
    await calendar;
    signal.throwIfAborted();
    const last = result.bars.at(-1);
    const asOfSec = result.quote?.asOf ?? result.asOf ?? last?.time ?? 0;
    return {
      status: 'ok',
      bars: result.bars.map((bar) => ({
        time: bar.time, close: bar.close,
        ...(market.market === 'US' ? { observedAt: peObservationTime(bar.time, '1W', market, asOfSec, marketCalendar) } : {}),
      })),
      priceBasis: result.priceBasis,
      asOfSec,
      stale: result.cacheStatus === 'stale',
      evidence: weeklyPriceEvidence(result, getMarketProfile(symbol)),
    };
  } catch (error) {
    if (signal.aborted) return { status: 'loading' };
    return { status: 'error', message: error instanceof Error && error.message ? error.message : '股價資料暫時無法取得。' };
  }
}

/** Fetches the weekly price history for the file's symbol and shows the P/E river (folded unless the page asks for it open). */
export function PeRiverCard({ history, defaultOpen = false }: { history: FinancialHistory; defaultOpen?: boolean }) {
  const symbol = history.symbol;
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<{ symbol: string; attempt: number; load: PriceLoad; valuation: Valuation | null } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([
      loadWeeklyPrices(symbol, controller.signal),
      history.market === 'US' ? getValuation(symbol, controller.signal).catch(() => null) : null,
    ]).then(([load, valuation]) => {
      if (!controller.signal.aborted) setLoaded({ symbol, attempt, load, valuation });
    });
    return () => controller.abort();
  }, [symbol, attempt, history.market]);
  const current = loaded?.symbol === symbol && loaded.attempt === attempt ? loaded : null;
  return <PeRiverPanel history={history} load={current?.load ?? { status: 'loading' }} valuation={current?.valuation}
    onRetry={() => setAttempt((n) => n + 1)} defaultOpen={defaultOpen} />;
}

/** The card itself (no fetching), so every state can be rendered and tested. The chart mounts once it is opened. */
export function PeRiverPanel({
  history,
  load,
  valuation,
  onRetry,
  defaultOpen = false,
}: {
  history: FinancialHistory;
  load: PriceLoad;
  valuation?: Valuation | null;
  onRetry?: () => void;
  defaultOpen?: boolean;
}) {
  const market = useMemo(() => getMarketProfile(history.symbol), [history.symbol]);
  const result = useMemo(
    () => (load.status === 'ok' ? buildPeRiver(history, load.bars, { asOfSec: load.asOfSec, priceBasis: load.priceBasis }) : null),
    [history, load],
  );
  const chartData = useMemo(() => (result?.status === 'ok' ? buildRiverChartData(result.model, market) : null), [result, market]);
  const state = load.status !== 'ok' ? load.status : result!.status === 'ok' ? 'ok' : 'unavailable';

  const dataDate = load.status === 'ok' && load.asOfSec > 0 ? calendarDate(load.asOfSec, market) : null;
  const priceDate = dataDate ? '股價至 ' + dataDate : '股價日期未確認';
  // Only the current summary uses the shared sign decision. Historical
  // weekly points and ranks retain their own filing dates and EPS.
  const sign = valuation?.symbol === history.symbol
    ? reconciledUsTtm(valuation, load.status === 'ok' ? load.bars.at(-1)?.close : null) : null;
  const ttmSummary = sign ? `近四季本益比：${sign.negativeEarnings ? '虧損，本益比不適用'
    : sign.pe !== null ? formatMultiple(sign.pe)
    : sign.reason === 'missing-eps' ? `—（${TTM_SIGN_CONFLICT}）` : '—（暫無股價）'}` : null;
  let body;
  if (load.status === 'loading') {
    body = (
      <div className="pe-river-loading" role="status" aria-label="載入股價與本益比河流中">
        <Skeleton height={28} width="60%" />
        <Skeleton height={220} />
      </div>
    );
  } else if (load.status === 'error') {
    body = (
      <div className="pe-river-empty" role="alert">
        <b>股價資料載入失敗</b>
        <p>{load.message}</p>
        <p>本益比河流需要約 10 年的週收盤價；財報其他區塊不受影響。</p>
        {onRetry && (
          <button type="button" className="ghost-button" onClick={onRetry}>
            <RefreshCw size={15} />
            重新載入
          </button>
        )}
      </div>
    );
  } else if (result && result.status === 'unavailable') {
    const detail = unavailableDetail(result.reason, result);
    body = (
      <div className="pe-river-empty" role="status" data-reason={result.reason}>
        <b>{ttmSummary ?? result.message}</b>
        {ttmSummary && <p>{result.message}</p>}
        {detail && <p>{detail}</p>}
        {result.notes.map((note) => (
          <p key={note}>{note}</p>
        ))}
        <p className="pe-river-fine">歷史本益比不代表未來，僅供研究參考。</p>
      </div>
    );
  } else if (result && chartData) {
    const { model } = result;
    const current = ttmSummary ? null : model.current;
    const warning = shortWarning(model);
    body = (
      <div className="pe-river-body">
        {current ? (
          <>
            <div className="fin-headline">
              <b className="fin-big">{formatMultiple(current.pe)}</b>
              <span className="fin-big-unit">{currentBasisLabel(current)}</span>
              <span className="pe-river-price">{priceDate} · {current.close.toFixed(2)} {market.currency}</span>
              <span className="fin-period">{current.basis === 'ttm' ? 'TTM' : '年度'} EPS {current.eps.toFixed(2)} · 期末 {current.epsPeriodEnd}</span>
            </div>
            <p className="pe-river-fine">河流圖口徑：{delayText(history.market)}與頂部即時 EPS 口徑可能不同。</p>
            {current.basis === 'annual' && <p className="pe-river-fine">未能以符合條件的連續四季 EPS 計算 TTM，改採年度 EPS。</p>}
            <div className="fin-chips">
              <span className="fin-chip pe-percentile">{percentileText(current)}</span>
              <span className="fin-chip">{premiumText(current)}</span>
            </div>
            <p className="pe-river-zone">{ZONE_TEXT[zoneOf(current.percentile)]}。</p>
          </>
        ) : (
          <p className="fin-card-note pe-river-nocurrent">{ttmSummary ?? model.currentReason}</p>
        )}
        {model.pendingQuarter && <p className="fin-warn pe-river-warn" data-testid="pe-river-pending">{pendingText(model.pendingQuarter)}</p>}
        <PeRiverChartBoundary>
          <PeRiverChart data={chartData} ariaLabel={`${history.symbol} 股價與本益比河流圖，五條線為歷史本益比 P10 到 P90 對應的股價`} />
        </PeRiverChartBoundary>
        <ul className="pe-river-legend" aria-label="河流倍數">
          {model.levels.map((level) => (
            <li key={level.p}>
              <i style={{ background: BAND_COLORS[level.p] }} aria-hidden="true" />
              <span>
                P{level.p} · {formatMultiple(level.multiple)}
              </span>
              <b>{current ? (current.eps * level.multiple).toFixed(2) : '—'}</b>
            </li>
          ))}
        </ul>
        <FinancialNote className="pe-river-fine" label="河流圖說明與資料口徑">
        <p>{current ? '右欄為以目前 EPS 乘上該倍數的股價。' : ''}橘黃線為股價，藍色線為 EPS × 歷史本益比倍數（縱軸為對數座標）。</p>
        {warning && <p className="fin-warn pe-river-warn">{warning}</p>}
        {model.notes.map((note) => (
          <p key={note} className="fin-warn pe-river-warn">
            {note}
          </p>
        ))}
        <dl className="pe-river-basis">
          <div>
            <dt>資料日</dt>
            <dd>
              {priceDate}（週 K 收盤，已還原分割、未還原股利）{load.status === 'ok' && load.stale ? '，較早取得的資料可能不是最新' : ''}
            </dd>
          </div>
          <div>
            <dt>EPS 口徑</dt>
            <dd>
              {epsBasisText(model)}
              {current ? `；最新一期 ${current.epsPeriodEnd}` : ''}
            </dd>
          </div>
          <div>
            <dt>樣本</dt>
            <dd>
              {coverageText(model)}
              {excludedText(model) ? `。${excludedText(model)}` : ''}
            </dd>
          </div>
          <div>
            <dt>統計方式</dt>
            <dd>
              倍數線為本檔有效本益比的 P10／P30／P50／P70／P90（線性內插）；百分位為目前本益比在同一序列的名次；本益比 &gt; 200 倍視為異常剔除。{delayText(history.market)}
            </dd>
          </div>
        </dl>
        <p className="pe-river-fine">
          百分位表示目前本益比在自身歷史序列中的相對位置，不是回測或買賣訊號。本益比由本頁財報檔重算，分母與圖表頁標頭採用的 EPS 可能不同，倍數不宜直接相比；歷史本益比不代表未來，僅供研究參考。
        </p>
        </FinancialNote>
      </div>
    );
  }

  return (
    <FoldCard
      className="pe-river"
      title="本益比河流圖"
      summary={ttmSummary ?? riverSummary(load, result, priceDate, history.market)}
      defaultOpen={defaultOpen}
      lazy
      dataAttributes={{ 'data-group': 'pe-river', 'data-state': state }}
    >
      {body}
    </FoldCard>
  );
}

/** One line in the folded head: the current multiple once the prices are in, else the state. */
function riverSummary(load: PriceLoad, result: ReturnType<typeof buildPeRiver> | null, priceDate: string, market: FinancialHistory['market']): string {
  if (load.status === 'loading') return '載入股價與本益比中';
  if (load.status === 'error') return '股價資料暫時無法載入，展開後可重試';
  if (result && result.status === 'ok') {
    const current = result.model.current;
    const basisNote = market === 'US' && current?.basis === 'ttm'
      ? '。河流圖依該週收盤前可用的 EPS 計算；圖表標頭採最新估值快照，價格與 EPS 口徑可能不同。' : '';
    return current ? `${priceDate} · ${currentBasisLabel(current)} ${formatMultiple(current.pe)} · EPS 期末 ${current.epsPeriodEnd} · ${percentileText(current)}${basisNote}` : '河流圖已計算，目前沒有可用的本益比';
  }
  return result?.message ?? '資料不足，無法計算河流圖';
}

/** Chunk-load or chart errors become a short message inside the card instead of taking the page down. */
function PeRiverChartBoundary({ children }: { children: ReactNode }) {
  return (
    <PanelBoundary>
      <Suspense fallback={<Skeleton height={260} />}>{children}</Suspense>
    </PanelBoundary>
  );
}
