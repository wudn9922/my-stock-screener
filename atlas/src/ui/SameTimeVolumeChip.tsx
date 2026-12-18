import type { SameTimeVolume } from '../market-data/SameTimeVolume';
import { hasVerifiedIntradayIndexVolume, type IntradayIndexVolume } from '../market-data/IntradayVolume';
import { indexCandleDay } from '../market-data/indexCandleDay';
import type { Bar } from '../market-data/MarketDataProvider';
import { formatMarketVolume, formatMarketVolumeDetail } from './format';

/**
 * Compact readouts beside the volume legend: today's volume against the previous session's volume up
 * to the same exchange time, and why an index's live bar has no volume when its source publishes none.
 * Insufficient data renders nothing rather than a zero or a stale ratio.
 */
export function SameTimeVolumeChip({ symbol, ratio, indexVolume, indexVolumeMissing, latestIndexBar, postClose = false }: {
  symbol: string;
  ratio: SameTimeVolume | null;
  /** Only for an index daily chart whose live bar has no source volume. */
  indexVolume: IntradayIndexVolume | null;
  indexVolumeMissing: boolean;
  latestIndexBar?: Bar;
  postClose?: boolean;
}) {
  const showRatio = ratio?.status === 'ok' && !ratio.stale;
  const showMissing = indexVolumeMissing && indexVolume?.status === 'unavailable';
  // Use the same unit as the legend only for the actual daily candle rebuilt from
  // this comparison's verified 5m feed. A positive archive number is not evidence
  // of shares, even when a parallel 5m estimate independently passes its checks.
  const reconstructedTaiwanIndex = symbol === '^TWII' && ratio?.status === 'ok' && !ratio.comparison
    && indexVolume?.status === 'ok' && indexVolume.date === ratio.date
    && indexCandleDay(symbol, '1D', latestIndexBar?.time) === ratio.date
    && latestIndexBar?.volume === indexVolume.volume && hasVerifiedIntradayIndexVolume(latestIndexBar);
  const quantity = (volume: number) => reconstructedTaiwanIndex
    ? formatMarketVolume(volume, 'TW') : formatMarketVolumeDetail(volume, symbol);
  const showUnverified = ratio?.status === 'unavailable' && ratio.volumeUnverified;
  if (!showRatio && !showMissing && !showUnverified) return null;
  // The Taiwan MIS index rows are a different source/unit, not an explanation
  // for absent volume on a foreign index.
  const taiwanMisIndex = ['^TWII', '^TWOII'].includes(symbol.toUpperCase());
  const missingDetail = taiwanMisIndex
    ? '台灣交易所 MIS 的指數列沒有與歷史日線同口徑的成交量（只有成交金額或空白）；單位不同不混用，待日線來源補上。'
    : '缺少可驗證且與日線口徑一致的成交量，不以其他來源或單位代替。';
  return <>
    {showRatio && <div className="volume-readout-chip" data-latest-volume-comparison data-testid="same-time-volume"
      title={ratio.comparison === 'full-session'
        ? `${ratio.date} 全日成交量 ${quantity(ratio.currentVolume)}，${ratio.previousDate} 全日成交量 ${quantity(ratio.previousVolume)}；包含收盤集合競價，不使用 5 分 K 加總。`
        : `今日 ${ratio.date} 開盤至 ${ratio.cutoff}（交易所時間）累計 ${quantity(ratio.currentVolume)}，` +
        `${ratio.previousSessionVerified ? '前一交易日' : '最近有資料的對照日（未驗證為前一交易日）'} ${ratio.previousDate} 同時段 ${quantity(ratio.previousVolume)}。` +
        (ratio.delayMinutes ? `資料約延遲 ${ratio.delayMinutes} 分鐘（以累計截止時間計）。` : '') +
        '只用已完成的正常交易時段 5 分 K；資料不足時不顯示。'}>
      <span className="indicator-name">{ratio.comparison === 'full-session' ? '量比（全日）' : '量比(同時間)'}</span>
      <span className="indicator-value">{ratio.ratio.toFixed(2)}×</span>
    </div>}
    {showUnverified && <div className="volume-readout-chip muted" data-latest-volume-comparison data-testid="same-time-volume-unverified" title={ratio.reason}>
      <span className="indicator-name">{postClose ? '全日成交量待確認' : '分時成交量待查，暫不計算量比'}</span>
    </div>}
    {showMissing && <div className="volume-readout-chip muted" data-testid="index-volume-missing"
      title={postClose ? `收盤日線來源未提供可核對的成交量。${missingDetail}` : `${indexVolume.reason}。${missingDetail}`}>
      <span className="indicator-name">{postClose ? '收盤量：日線來源未提供' : '今日量：盤中來源未提供'}</span>
    </div>}
  </>;
}
