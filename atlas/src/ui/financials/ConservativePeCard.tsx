import { useEffect, useMemo, useState } from 'react';
import type { FinancialHistory, PeriodKind } from '../../fundamentals/FinancialHistory';
import { assessEligibility, conservativeEps, conservativePeClose, conservativePePriceIssue, forecastInertia, type EpsObservation, type Forecast } from '../../fundamentals/conservativePe';
import { conservativePeScenarioBaseline, fetchStress, mechanicalStressPe, sameScenarioBaseline, type StressRow } from '../../fundamentals/conservativePeAi';
import { ConservativePeAiPanel } from './ConservativePeAiPanel';
import { formatCalendarDates } from '../format';
import { formatNumber } from './financialsView';
import { FoldCard } from './FoldCard';

function forecastBaseLabel(base: EpsObservation, kind: PeriodKind): string {
  const end = formatCalendarDates(base.end);
  if (base.period === null) return end;
  if (kind === 'annual') return `${base.period} 年度，最近年度，${end}`;
  // Decode the fiscal label used by the forecast, not the calendar quarter of the period end.
  const year = Math.floor(base.period / 4);
  const quarter = base.period % 4 + 1;
  return `${year} 年第 ${quarter} 季，去年同季，${end}`;
}

function ForecastDetail({ title, kind, result }: { title: string; kind: PeriodKind; result: Forecast }) {
  return <section aria-label={title}>
    <h3>{title}</h3>
    <p>{result.applicable ? result.pe === null ? '缺少可比較的收盤價' : `${formatNumber(result.pe, 1)} 倍` : `不適用：${formatCalendarDates(result.reason)}`}</p>
    {result.inertia && <>
      <p>g1 / g2 / g3：{result.inertia.rates.map(v => `${formatNumber(v, 1)}%`).join(' / ')}</p>
      <p>速度 {formatNumber(result.inertia.velocity, 1)} 個百分點；加速度 {formatNumber(result.inertia.acceleration, 1)} 個百分點；下一期年增率 {formatNumber(result.inertia.nextGrowth, 1)}%</p>
      {result.inertia.excessive && <p className="fin-warn">外推幅度過大</p>}
    </>}
    {result.applicable && <p>預估基期 EPS {formatNumber(result.base.eps!, 2)}（{forecastBaseLabel(result.base, kind)}）；預估下一期 EPS {formatNumber(result.projectedEps, 2)}；本益比分母 EPS {formatNumber(result.denominator, 2)}</p>}
    {result.inputs && <details><summary>驗算用 EPS</summary><ul>{result.inputs.map(row => <li key={row.end}>{formatCalendarDates(row.end)}：{row.eps === null ? '—' : formatNumber(row.eps, 2)}</li>)}</ul></details>}
  </section>;
}

export function ConservativePeCard({ history }: { history: FinancialHistory }) {
  const [loaded, setLoaded] = useState<{ symbol: string; price: ReturnType<typeof conservativePeClose> } | null>(null);
  const [stressLoaded, setStressLoaded] = useState<{ symbol: string; data: StressRow | null } | null>(null);
  const annual = useMemo(() => conservativeEps(history, 'annual'), [history]);
  const quarterly = useMemo(() => conservativeEps(history, 'quarterly'), [history]);
  const eligibility = useMemo(() => assessEligibility(annual), [annual]);
  const scenarioBaseline = useMemo(() => conservativePeScenarioBaseline(history), [history]);
  const symbol = history.symbol;
  const priceIssue = conservativePePriceIssue(history);
  useEffect(() => {
    if (!eligibility.applicable || priceIssue) return;
    let active = true;
    void import('../../app/dataSources').then(({ getDailyBarResult }) => getDailyBarResult(symbol)).then(result => {
      if (active) setLoaded({ symbol, price: conservativePeClose(symbol, result) });
    }).catch(() => { if (active) setLoaded({ symbol, price: null }); });
    return () => { active = false; };
  }, [symbol, eligibility.applicable, priceIssue]);
  const stressEligible = history.market === 'US' && scenarioBaseline !== null;
  useEffect(() => {
    if (!stressEligible) return;
    const controller = new AbortController();
    void fetchStress(symbol, controller.signal).then(data => {
      if (!controller.signal.aborted) setStressLoaded({ symbol, data });
    }).catch(() => {
      if (!controller.signal.aborted) setStressLoaded({ symbol, data: null });
    });
    return () => controller.abort();
  }, [stressEligible, symbol]);
  const stress = scenarioBaseline && stressEligible && stressLoaded?.symbol === symbol
    && stressLoaded.data && sameScenarioBaseline(stressLoaded.data.baseline, scenarioBaseline) ? stressLoaded.data : null;
  const price = loaded?.symbol === symbol ? loaded.price : null;
  const priceValue = priceIssue ? null : price?.value ?? null;
  return <FoldCard title="保守本益比" summary={eligibility.applicable ? '符合適用條件' : '不適用'} dataAttributes={{ 'data-group': 'conservative-pe' }}>
    {eligibility.applicable ? <>
      {eligibility.longTerm
        ? <p>適用：最近 {eligibility.years} 年 EPS 均為正；{eligibility.stableGrowth ? '穩定成長' : '穩定波動'}{eligibility.stableGrowth && eligibility.stableRange ? '、穩定波動' : ''}（成長比例 {formatNumber(eligibility.growthShare * 100, 1)}%，平均 EPS {formatNumber(eligibility.mean, 2)}）{eligibility.fiveYearGrowth ? '；近 5 年 EPS 亦逐年成長' : ''}。</p>
        : <p>適用：近 5 年 EPS 均為正且逐年成長（平均 EPS {formatNumber(eligibility.mean, 2)}）；未達長期穩定條件：{formatCalendarDates(eligibility.longTermReason ?? '')}。</p>}
      <p>{priceIssue ?? (price ? `估值參考（日 K 收盤）：${price.currency} ${price.value.toLocaleString('zh-TW', { maximumFractionDigits: 4 })} · ${formatCalendarDates(price.date)} · ${price.source}${price.stale ? '（過期快取）' : ''}` : loaded?.symbol === symbol ? '找不到可用的日 K 收盤價' : '載入日 K 收盤價')}</p>
      <h3>方法一：盈餘慣性</h3>
      <ForecastDetail title="季度慣性本益比" kind="quarterly" result={forecastInertia(quarterly, 'quarterly', priceValue)} />
      <ForecastDetail title="年度慣性本益比" kind="annual" result={forecastInertia(annual, 'annual', priceValue)} />
    </> : <>
      <p>不適用（符合其中一項即可）：</p>
      <ul>
        <li>長期穩定（至少 10 年）：{formatCalendarDates(eligibility.reason)}</li>
        <li>近 5 年 EPS 逐年成長：{formatCalendarDates(eligibility.fiveYearReason)}</li>
      </ul>
    </>}
    <h3>方法二：市場擔憂情境</h3>
    <ConservativePeAiPanel symbol={symbol} baseline={scenarioBaseline} price={priceIssue ? null : price} />
    {stress && scenarioBaseline && (() => {
      const pe = mechanicalStressPe(priceIssue ? null : price, stress, scenarioBaseline);
      return <p aria-label="機械壓力測試"><strong>機械壓力測試（非 AI、非預測）：最大部門利潤減少 30%</strong>
        {' · '}壓力本益比 {pe === null ? '暫無' : `${formatNumber(pe, 1)} 倍`}
        {' · '}EPS {formatNumber(stress.stressEps, 2)}
        {' · '}<a href={stress.segment.url} target="_blank" rel="noreferrer">{stress.segment.name}（{formatNumber(stress.segment.ratio * 100, 1)}%）</a>
      </p>;
    })()}
    <p>盈餘慣性為數學外推，不保證為最差情況；僅供研究參考。</p>
  </FoldCard>;
}
