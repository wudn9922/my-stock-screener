import type { SameTimeVolume } from '../market-data/SameTimeVolume';
import type { IntradayIndexVolume } from '../market-data/IntradayVolume';
import { getMarketProfile } from '../market-data/MarketProfile';
import { formatMarketVolumeDetail } from './format';

const taipeiCutoff = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

/**
 * Compact readouts beside the volume legend: today's volume against the previous session's volume up
 * to the same exchange time, and why an index's live bar has no volume when its source publishes none.
 * Insufficient data renders nothing rather than a zero or a stale ratio.
 */
export function SameTimeVolumeChip({ symbol, ratio, indexVolume, indexVolumeMissing, postClose = false }: {
  symbol: string;
  ratio: SameTimeVolume | null;
  /** Only for an index daily chart whose live bar has no source volume. */
  indexVolume: IntradayIndexVolume | null;
  indexVolumeMissing: boolean;
  postClose?: boolean;
}) {
  const showRatio = ratio?.status === 'ok' && !ratio.stale;
  const showMissing = indexVolumeMissing && indexVolume?.status === 'unavailable';
  const showUnverified = ratio?.status === 'unavailable' && ratio.volumeUnverified;
  if (!showRatio && !showMissing && !showUnverified) return null;
  // The Taiwan MIS index rows are a different source/unit, not an explanation
  // for absent volume on a foreign index.
  const taiwanMisIndex = ['^TWII', '^TWOII'].includes(symbol.toUpperCase());
  const cutoff = ratio?.status === 'ok'
    ? getMarketProfile(symbol).market !== 'US' ? `${ratio.cutoff}（台北）`
      : ratio.cutoffAt !== undefined ? `${taipeiCutoff.format(ratio.cutoffAt * 1000).replace(/\s+/g, ' ')}（台北）` : `${ratio.cutoff}（交易所時間）`
    : '';
  const missingDetail = taiwanMisIndex
    ? '台灣交易所 MIS 的指數列沒有與歷史日線同口徑的成交量（只有成交金額或空白）；單位不同不混用，待日線來源補上。'
    : '缺少可驗證且與日線口徑一致的成交量，不以其他來源或單位代替。';
  return <>
    {showRatio && <div className="volume-readout-chip" data-testid="same-time-volume"
      title={ratio.comparison === 'full-session'
        ? `${ratio.date} 全日成交量 ${formatMarketVolumeDetail(ratio.currentVolume, symbol)}，${ratio.previousDate} 全日成交量 ${formatMarketVolumeDetail(ratio.previousVolume, symbol)}；包含收盤集合競價，不使用 5 分 K 加總。`
        : `交易所交易日 ${ratio.date} 開盤至 ${cutoff}累計 ${formatMarketVolumeDetail(ratio.currentVolume, symbol)}，` +
        `${ratio.previousSessionVerified ? '前一交易日' : '最近有資料的對照日（未驗證為前一交易日）'} ${ratio.previousDate} 同時段 ${formatMarketVolumeDetail(ratio.previousVolume, symbol)}。` +
        (ratio.delayMinutes ? `資料約延遲 ${ratio.delayMinutes} 分鐘（以累計截止時間計）。` : '') +
        '只用已完成的正常交易時段 5 分 K；資料不足時不顯示。'}>
      <span className="indicator-name">{ratio.comparison === 'full-session' ? '量比（全日）' : '量比(同時間)'}</span>
      <span className="indicator-value">{ratio.ratio.toFixed(2)}×</span>
    </div>}
    {showUnverified && <div className="volume-readout-chip muted" data-testid="same-time-volume-unverified" title={ratio.reason}>
      <span className="indicator-name">{postClose ? '全日成交量待確認' : '分時成交量待查，暫不計算量比'}</span>
    </div>}
    {showMissing && <div className="volume-readout-chip muted" data-testid="index-volume-missing"
      title={`${indexVolume.reason}。${missingDetail}`}>
      <span className="indicator-name">今日量：盤中來源未提供</span>
    </div>}
  </>;
}
