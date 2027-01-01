import { useEffect, useState } from 'react';
import { formatCalendarDates } from '../format';
import { formatNumber } from './financialsView';
import { fetchScenario, naturalizeScenarioNarrative, ScenarioCitationUnavailable, sameScenarioBaseline, scenarioIsCurrent, scenarioPe, type Scenario, type ScenarioBaseline } from '../../fundamentals/conservativePeAi';

function citationDayLabel(source: string, period: string): string {
  if (source === 'official-monthly') return '查詢日（台北）';
  if (source === 'official-quarterly') return '查詢日（來源僅 UTC 日期）';
  if (source === 'official-quarterly-trend' || source === 'official-quarterly-history' || source === 'official-quarterly-margin' || source === 'official-quarterly-pretax-year' || source === 'official-quarterly-margin-year' || source === 'official-quarterly-other-income' || source === 'official-quarterly-demand' || source === 'official-quarterly-debt' || source === 'official-quarterly-losses' || source === 'official-quarterly-one-off' || source === 'official-quarterly-rate-lag' || source === 'official-quarterly-spread') return period.endsWith('FY') ? '年度結束日' : '季底';
  return '公布日';
}

export function ConservativePeAiPanel({ symbol, baseline, price }: {
  symbol: string; baseline: ScenarioBaseline | null; price: { value: number; currency: string } | null;
}) {
  const [loaded, setLoaded] = useState<{ symbol: string; data: Scenario | null; error?: 'citation' | 'unavailable' } | null>(null);
  const eligible = baseline !== null;
  useEffect(() => {
    if (!eligible) return;
    const controller = new AbortController();
    void fetchScenario(symbol, controller.signal).then(data => {
      if (!controller.signal.aborted) setLoaded({ symbol, data });
    }).catch(error => {
      if (!controller.signal.aborted) setLoaded({
        symbol, data: null, error: error instanceof ScenarioCitationUnavailable ? 'citation' : 'unavailable',
      });
    });
    return () => controller.abort();
  }, [symbol, eligible]);
  if (!baseline) return <p>未取得符合盈餘穩定與股數基準的財報。</p>;
  if (loaded?.symbol !== symbol) return <p>載入市場擔憂情境…</p>;
  if (!loaded.data) {
    if (loaded.error === 'citation') return <p>目前沒有能核對來源的情境報告，請等下次更新。</p>;
    return <p>{loaded.error === 'unavailable' ? '尚未產生（資料暫時無法取得）' : '尚未產生'}</p>;
  }
  const data = loaded.data;
  const current = scenarioIsCurrent(data);
  if (!current) return <p>AI 分析已逾期，等待重新分析。</p>;
  const sameBasis = sameScenarioBaseline(data.baseline, baseline);
  const pe = scenarioPe(price, data, baseline);
  return <section aria-label="市場擔憂情境" style={{ overflowWrap: 'anywhere' }}>
    <p>AI 分析 {formatCalendarDates(data.generatedAt.slice(0, 10))} · <strong>分析模型：{data.model ?? '未記錄'}</strong>{data.provider && `（${data.provider}）`}</p>
    {data.scenarioEps === null ? <p>未量化：可核對的證據不足以支持盈餘損失比例。</p> : <p>
      情境本益比 {pe === null ? '暫無' : formatNumber(pe, 1) + ' 倍'} · 估計 EPS {formatNumber(data.scenarioEps, 2)}
    </p>}
    {!sameBasis && <p className="fin-warn">財報基期或股數基準已更新，待重新分析後估值。</p>}
    <p>基期 EPS {data.baseline.currency} {formatNumber(data.baseline.eps, 2)}（{data.baseline.basis === 'ttm' ? '近四季' : '年度'}，{formatCalendarDates(data.baseline.end)}）
      {data.affectedEarningsRatio !== null && ` · 假設盈餘損失 ${(data.affectedEarningsRatio * 100).toFixed(1)}%`}</p>
    <p>市場擔憂：{naturalizeScenarioNarrative(data.concern)}</p><p>估計依據：{naturalizeScenarioNarrative(data.evidence)}</p>
    <p>信心：{{ low: '低', medium: '中', high: '高' }[data.confidence]}</p>
    {data.segment ? <details><summary>{{ 'operating-income': '財報分部營業利益', 'pre-tax-income': '財報分部稅前利益',
      'net-income': '財報分部淨利', 'issuer-reported-profit': '財報公司定義的分部利益' }[data.segment.metric]}</summary>
      <a href={data.segment.url} target="_blank" rel="noreferrer">{formatCalendarDates(data.segment.periodEnd)} 財報</a><p>{data.segment.excerpt}</p></details>
      : null}
    {data.riskEvidence && <p><strong>引用的風險因素：</strong>{data.riskEvidence}{data.riskSource && <> ·
      <a href={data.riskSource.url} target="_blank" rel="noreferrer">{formatCalendarDates(data.riskSource.periodEnd)} {data.riskSource.source === 'official-sec-filing'
        ? 'SEC 申報文件' : `${data.riskSource.source === 'official-mops-annual'
          ? '公開資訊觀測站年報' : '公司公開年報'}，PDF 第 ${data.riskSource.page} 頁`}</a>（公布日 {formatCalendarDates(data.riskSource.date)}）</>}</p>}
    {data.officialAnnouncements && data.officialAnnouncements.length > 0 && <details><summary>引用的交易所重大訊息</summary><ul>
      {data.officialAnnouncements.map(item => <li key={item.id}><a href={item.url} target="_blank" rel="noreferrer">
        {formatCalendarDates(item.date)} {item.title}</a>{item.summary && <>：{item.summary}</>}<br />
        {item.attribution}（<a href={item.license} target="_blank" rel="noreferrer">授權</a>）</li>)}
    </ul><p>僅顯示本次引用；先前 {Math.max(90, data.evidenceWindowDays ?? 30)} 天彙總憑證已核 {data.officialAnnouncementCoverage ?? 0} 日，非完整歷史查詢。</p></details>}
    {!data.officialAnnouncements?.length && data.officialAnnouncementCoverage !== undefined && <p>
      {data.officialAnnouncementCoverage === 0 ? '尚無已核對的重大訊息歷史憑證，未視為沒有重大訊息。'
        : `近 ${Math.max(90, data.evidenceWindowDays ?? 30)} 天已有 ${data.officialAnnouncementCoverage} 日官方憑證；本次未引用，並不代表公司沒有公告。`}
    </p>}
    {data.quantitativeCitations && data.quantitativeCitations.length > 0 && <details><summary>可核對的量化來源</summary><ul>
      {data.quantitativeCitations.map(item => <li key={item.id}>
        <a href={item.url} target="_blank" rel="noreferrer">{formatCalendarDates(item.period ?? item.date)} {({
          'official-filing': '官方申報文件', 'official-issuer-release': '公司營收公告',
          'official-mops-annual': '公開資訊觀測站年報', 'official-issuer-annual': '公司公開年報', 'official-monthly': '官方月營收',
          'official-quarterly': '官方季報累計營收', 'official-quarterly-trend': '季報獲利趨勢（程式計算）',
          'official-quarterly-history': '公司歷史壞年份（程式計算）', 'official-quarterly-margin': '近期獲利率下滑（程式計算）', 'official-quarterly-margin-year': '獲利率重演壞年份（程式計算）', 'official-quarterly-losses': '呆帳或理賠回到壞年份（程式計算）', 'official-quarterly-spread': '利差縮到壞年份（程式計算）', 'official-quarterly-other-income': '業外或一次性收益消失（程式計算）', 'official-quarterly-demand': '營收下滑（程式計算）', 'official-quarterly-debt': '借款利息增加（程式計算）',
          'official-quarterly-pretax-year': '稅前利益率重演壞年份（程式計算）',
          'official-quarterly-one-off': '一次性利益消失（程式計算）',
          'official-quarterly-rate-lag': '費率晚一年調整（程式計算）',
          'official-product-sales': '單一產品停賣（程式計算）', article: '新聞正文',
        })[item.source]}</a>{item.period && ` · ${citationDayLabel(item.source, item.period)} ${formatCalendarDates(item.date)}`}：{item.excerpt}
      </li>)}
    </ul></details>}
    {data.news.length > 0 && <details><summary>新聞來源（標題，近 {data.evidenceWindowDays ?? 30} 天）</summary><ul>{data.news.map(item => <li key={item.url}><a href={item.url} target="_blank" rel="noreferrer">{formatCalendarDates(item.date)} {item.title}</a></li>)}</ul></details>}
    <p>以基期 EPS × (1 − 盈餘損失比例) 計算，再使用上方可比較的收盤價除以情境 EPS；非保證最低盈餘。</p>
  </section>;
}
