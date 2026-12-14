import { useEffect, useState } from "react";
import type { MarketDataProvider } from "../../market-data/MarketDataProvider";
import { usePageActive } from "../../app/pageActivity";
import { inRegularSession, LIVE_INTERVAL_MS } from "../../market-data/LiveQuotes";
import { getMarketProfile } from "../../market-data/MarketProfile";
import { watchIntradayRefresh } from "../../market-data/intradayRefresh";
import { marketCalendar } from "../../market-data/MarketCalendar";
import {
  sameTimeVolume,
  type SameTimeVolume,
} from "../../market-data/SameTimeVolume";
import { loadFailureReason } from "../../market-data/loadFailureReason";
import { formatMarketVolume, formatMarketVolumeDetail } from "../format";
import { ResearchNote } from "./Common";

export function SameTimeVolumePanel({
  symbol,
  provider,
}: {
  symbol: string;
  provider: MarketDataProvider;
}) {
  const [state, setState] = useState<{
    symbol: string;
    provider: MarketDataProvider;
    result: SameTimeVolume;
  }>();
  const active = usePageActive();
  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    const load = () =>
      provider.getBars(symbol, "5m", undefined, abort.signal).then(
        async (result) => {
          const now = Date.now();
          await marketCalendar.ensure(now);
          if (!abort.signal.aborted)
            setState({
              symbol,
              provider,
              result: sameTimeVolume(result, symbol, now / 1000, marketCalendar),
            });
        },
        (error) => {
          if (!abort.signal.aborted)
            setState({
              symbol,
              provider,
              result: {
                status: "unavailable",
                reason: loadFailureReason(error),
              },
            });
        },
      );
    let initial = true;
    const stop = watchIntradayRefresh({ lastAttempt: -Infinity }, LIVE_INTERVAL_MS, async () => {
      if (!initial) {
        await marketCalendar.ensure(Date.now());
        if (document.hidden || abort.signal.aborted || !inRegularSession(getMarketProfile(symbol), Date.now(), 0)) return;
      }
      initial = false;
      await load();
    });
    return () => {
      stop();
      abort.abort();
    };
  }, [symbol, provider, active]);
  const result =
    state?.symbol === symbol && state.provider === provider
      ? state.result
      : null;
  const taiwanStock = /\.TWO?$/.test(symbol);
  const volume = (value: number) =>
    taiwanStock ? formatMarketVolume(value, symbol, 2)
      : `${value.toLocaleString("zh-TW", { maximumFractionDigits: 2 })} 股`;
  const exact = (value: number) =>
    taiwanStock && value >= 1000 ? formatMarketVolumeDetail(value, symbol) : undefined;
  const heading = result?.status === "ok" && !result.previousSessionVerified
    ? "同時間量比（最近有資料的對照日）" : "前一交易日同時間量比";
  return (
    <section className="same-time-volume" aria-label={heading}>
      <h3>{heading}</h3>
      {!result ? (
        <p role="status">載入 5 分鐘成交量…</p>
      ) : result.status === "unavailable" ? (
        <p role="status">無法計算：{result.reason}</p>
      ) : (
        <>
          <b className="same-time-value">{result.ratio.toFixed(2)} 倍</b>
          <p>
            本次交易日 <time dateTime={result.date}>{result.date}</time>，對照交易日{" "}
            <time dateTime={result.previousDate}>{result.previousDate}</time>，累計至 {result.cutoff}
            （交易所時間）{result.delayMinutes && ` · 資料約延遲 ${result.delayMinutes} 分鐘`}
          </p>
          <p>
            本次 <span title={exact(result.currentVolume)}>{volume(result.currentVolume)}</span>
            {" · 前次 "}<span title={exact(result.previousVolume)}>{volume(result.previousVolume)}</span>
          </p>
          {result.stale && (
            <p role="status">最近可用交易資料，非今日即時量比</p>
          )}
          <ResearchNote title="同期量比來源與算法">
            <p>
              採已完成的正常交易時段 5 分鐘
              K，同樣累計到上方時間；不含盤前盤後。缺時段、零分母或資料不足不估算。來源：
              {result.source}
              （延遲資料）。日曆可驗證時只對照前一交易日；無法確認時明示所用的對照日。
            </p>
          </ResearchNote>
        </>
      )}
    </section>
  );
}
