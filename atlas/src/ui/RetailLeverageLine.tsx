import { useEffect, useState } from 'react';
import { loadRetailLeverage, type RetailLeverageResult } from '../report/retailLeverage';
import { MarketDate } from './MarketDate';

const LABEL = '散戶正二買超';

/** 台股突破達成率警示卡片裡的一行背景資訊；不計入提醒數，也不改變提醒等級。 */
export function RetailLeverageText({ result }: { result: RetailLeverageResult }) {
  if (!result.data) return <p className="bw-retail">{LABEL}：{result.error}</p>;
  const { latest, params: p, stats } = result.data;
  const pending = stats.list.filter(e => !e.complete);
  const pendingHits = pending.filter(e => e.hit).length;
  const drop = `${Math.round(p.drawdown * 100)}%`;
  const amount = latest.netBuy === null ? null : Math.round(latest.netBuy / 1e8);
  return <details className="bw-retail" data-state={latest.hot ? 'hot' : 'normal'}>
    <summary>
      <span>{LABEL}：<b>{latest.pct === null ? '資料不足' : latest.hot ? '過熱' : '正常'}</b>
        {latest.pct !== null && <> · 近兩年 P{Math.floor(latest.pct)}</>}</span>
      <MarketDate value={latest.date} />
    </summary>
    <p>{amount !== null && <>近 {p.sumDays} 個交易日，三大法人以外的人{amount < 0 ? '淨賣出' : '淨買進'}台股正二 ETF 約 {Math.abs(amount).toLocaleString('zh-TW')} 億元。</>}
      買進力道達近兩年 P{p.hotPercentile} 以上時標示過熱，代表很多人正用正二往下接或追價。</p>
    <p>過去 {stats.episodes} 次過熱，之後 {p.horizonDays} 個交易日內大盤再跌 {drop} 以上 <b>{stats.hits} 次</b>
      {stats.baseHitRate !== null && <>（任一天約 {Math.round(stats.baseHitRate * 100)}%）</>}。
      {pending.length > 0 && <>另有 {pending.length} 次尚在觀察中{pendingHits > 0 && <>，其中 {pendingHits} 次已跌逾 {drop}</>}。</>}
      次數少，僅供參考；不是買進或賣出訊號，也不改變上面的提醒。</p>
  </details>;
}

export function RetailLeverageLine() {
  const [result, setResult] = useState<RetailLeverageResult>();
  useEffect(() => {
    const controller = new AbortController();
    void loadRetailLeverage(controller.signal).then(value => { if (!controller.signal.aborted) setResult(value); });
    return () => controller.abort();
  }, []);
  return result ? <RetailLeverageText result={result} /> : null;
}
