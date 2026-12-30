import { REGIMES, type MarketRegime, type OutcomeKey, type RegimeStats } from '../report/breakouts';

const labels = { strong: '強勢', medium: '中性', weak: '弱勢' };

/** The reading for today's market stays in sight; the other groups and how they are split wait behind it. */
export function RegimeSummary({ stats, current, rule, minSample, days }: {
  stats: RegimeStats; current?: MarketRegime | null; rule: OutcomeKey; minSample: number; days: number;
}) {
  const reading = (key: MarketRegime) => {
    const result = stats[key].comparison.rules[rule];
    return !result || result.evaluatedN < minSample || result.winRate === null ? null : result;
  };
  const now = current ? reading(current) : null;
  return <details className="bo-details bo-regime">
    <summary><span>目前市場：{current ? labels[current] : '寬度資料不足'}{current && <> · {now ? <>同類市場成功率 <b>{now.winRate!.toFixed(1)}%</b></> : '同類市場樣本不足'}</>}</span></summary>
    <div className="bo-regime-body">
      <p>依突破當日站上 60 日均線的比例分組：</p>
      <ul>{REGIMES.map(key => {
        const bucket = stats[key];
        const result = reading(key);
        return <li key={key}>{labels[key]}：{!result ? '樣本不足' :
          <>{days} 日觀察成功率 {result.winRate!.toFixed(1)}%（樣本 {result.evaluatedN.toLocaleString('zh-TW')}）；
            至資料日中位報酬 {bucket.returnN >= minSample && bucket.medianReturn !== null ?
              `${bucket.medianReturn.toFixed(2)}%（樣本 ${bucket.returnN.toLocaleString('zh-TW')}）` : '樣本不足'}</>}</li>;
      })}</ul>
      {stats.unclassifiedN > 0 && <small>另有 {stats.unclassifiedN.toLocaleString('zh-TW')} 筆缺少訊號當日寬度，不納入分組。</small>}
    </div>
  </details>;
}
