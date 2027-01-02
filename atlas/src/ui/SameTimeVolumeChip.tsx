import type { DailyClosingVolume } from '../market-data/stockClosingQuote';
import type { VolumeForecast } from '../market-data/VolumeEstimator';
import { StockVolumeForecastChip } from './StockVolumeForecast';
import type { SameTimeVolume } from '../market-data/SameTimeVolume';
import { TWII_SOURCE_VOLUME_NOTE, type IntradayIndexVolume } from '../market-data/IntradayVolume';
import { formatMarketVolumeDetail } from './format';

/**
 * Stocks, US ETFs and US indices with a volume use the completed regular-session forecast. Keep the
 * original source-unit readout for other indices and for the workspace's explicitly unentitled Taiwan accounts. A pending or temporarily
 * unavailable stock forecast must still be passed as such, not replaced with the old ratio.
 */
export function SameTimeVolumeChip({ symbol, ratio, indexVolume, indexVolumeMissing, postClose = false, forecast, dailyClose, holiday }: {
  symbol: string;
  forecast?: VolumeForecast | null;
  dailyClose?: DailyClosingVolume;
  holiday?: boolean;
  ratio: SameTimeVolume | null;
  /** Only for an index daily chart whose live bar has no source volume. */
  indexVolume: IntradayIndexVolume | null;
  indexVolumeMissing: boolean;
  postClose?: boolean;
}) {
  if (forecast !== undefined) return <StockVolumeForecastChip key={symbol} symbol={symbol} forecast={forecast} dailyClose={dailyClose} holiday={holiday} />;
  const showRatio = ratio?.status === 'ok' && !ratio.stale;
  const showMissing = indexVolumeMissing && indexVolume?.status === 'unavailable';
  const quantity = (volume: number) => formatMarketVolumeDetail(volume, symbol);
  // A valid within-feed ratio cannot prove the absolute ^TWII unit.
  const volumeMethod = symbol === '^TWII' ? TWII_SOURCE_VOLUME_NOTE : '';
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
        ? `${ratio.date} 全日成交量 ${quantity(ratio.currentVolume)}，${ratio.previousDate} 全日成交量 ${quantity(ratio.previousVolume)}；包含收盤集合競價，不使用 5 分 K 加總。${volumeMethod}`
        : `今日 ${ratio.date} 開盤至 ${ratio.cutoff}（交易所時間）累計 ${quantity(ratio.currentVolume)}，` +
        `${ratio.previousSessionVerified ? '前一交易日' : '最近有資料的對照日（未驗證為前一交易日）'} ${ratio.previousDate} 同時段 ${quantity(ratio.previousVolume)}。` +
        (ratio.delayMinutes ? `資料約延遲 ${ratio.delayMinutes} 分鐘（以累計截止時間計）。` : '') +
        '只用已完成的正常交易時段 5 分 K；資料不足時不顯示。' + volumeMethod}>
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
