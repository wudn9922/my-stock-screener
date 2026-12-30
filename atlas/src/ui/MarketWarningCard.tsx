import { MarketDate } from './MarketDate';
import { palette } from '../app/palette';
import { useEffect, useId, useState } from 'react';
import type { MarketWarnings } from '../report/schema';
import { currentMarketDrawdown, loadMarketWarnings, weeklySample, type WarningsResult } from '../report/marketWarnings';
import { TimeChart, type ChartLine, type ChartScale } from './rates/TimeChart';
import type { TimeBand } from './rates/TimeBands';
import { ResearchNote } from './research/Common';
import { useCompactLayout } from './useCompactLayout';
import { SignalTile } from './SignalOverview';
import { signalCardId } from './signalOverviewSlot';
import './marketWarnings.css';

const ratio = (value: number | null | undefined) => value == null ? '資料不足' : `${(value * 100).toFixed(1)}%`;
const percent = (value: number) => `${(value * 100).toFixed(0)}%`;
const number = (value: number) => value.toFixed(1);
const COLORS = [palette.accent, palette.green, palette.warn, palette.violet];
const priceScale: ChartScale = { logarithmic: true, format: value => value.toLocaleString('zh-TW', { maximumFractionDigits: 2 }) };
const ratioScale: ChartScale = { format: percent };
const countScale: ChartScale = { format: number };
function stateBands(rows: { date: string }[], active: (i: number) => boolean, color: string): TimeBand[] {
  return rows.flatMap((row, i) => active(i) ? [{ from: row.date, to: row.date, color }] : []);
}
type AvailableMarket = Extract<MarketWarnings['markets']['tw'], { asOf: string }>;
const sourceLabel = (source: 'yahoo' | 'kline-archive' | undefined) => source === 'kline-archive' ? 'GitHub 永久封存（Yahoo 分割調整、未股利還原）' : 'Yahoo 已收盤日線';
function WarningBody({ data, market, report, onInactive }: { data: MarketWarnings; market: 'tw' | 'us'; report: AvailableMarket; onInactive: (inactive: boolean) => void }) {
  const params = data.params, cfg = params.markets[market];
  const [selected, setSelected] = useState(cfg.indices[0]!);
  const [window, setWindow] = useState<5 | 10 | 20 | 60>(params.defaultWindow);
  // Phone and tablet show the card as a one-line summary; the full detail opens on tap.
  const compact = useCompactLayout();
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const index = report.indices[selected]!, latest = report.latest;
  const grey = (symbol: string): TimeBand[] => {
    const rows = report.indices[symbol]!.series, first = rows[0]!.date, last = rows.at(-1)!.date;
    return report.indices[symbol]!.corrections.filter(band => band.end >= first && band.start <= last)
      .map(band => ({ from: band.start < first ? first : band.start, to: band.end > last ? last : band.end, color: palette.axis + '23' }));
  };
  const chosen = weeklySample(index.series, window <= 10);
  const hasClose = index.series.some(row => row.close != null);
  const priceLine: ChartLine = {
    id: selected + ' 收盤', color: palette.text, scale: 'left',
    points: index.series.map(row => ({ time: row.date, value: row.close ?? null })),
  };
  const withIndex = (lines: ChartLine[]): ChartLine[] => hasClose ? [priceLine, ...lines] : lines;
  const scaleLegend = hasClose ? `白線：${selected} 收盤（左刻度）` : '此指數尚無收盤走勢資料';
  const ratioLine = (id: string, label: string, color: string, dashed = false): ChartLine => ({
    id: label, color, dashed, scale: 'right', points: index.series.map(row => ({ time: row.date,
      value: chosen.has(row.date) ? row[id as keyof typeof row] as number | null : null })),
  });
  const volumeLines = [
    ratioLine(`up_vol_up_ratio_${window}`, '上漲日量增', COLORS[0]!),
    ratioLine(`down_vol_down_ratio_${window}`, '下跌日量縮', COLORS[1]!),
    ratioLine('avg60', '60日兩比例平均', COLORS[2]!),
    ratioLine('median756', '過去中位數', COLORS[3]!, true),
  ];
  const marketLine = (key: 'leader_success' | 'market_success' | 'breakout_count_per_1000' | 'count_p30', id: string, color: string, dashed = false): ChartLine => ({
    id, color, dashed, scale: 'right', points: report.series.map(row => ({ time: row.date, value: row[key] })),
  });
  const priorSamples = report.countP30PriorSamples;
  const breadthHistoryNote = latest.breakout_count_per_1000 !== null && latest.count_p30 === null &&
    priorSamples !== undefined && priorSamples < params.quantileMinValid
    ? `歷史不足：已有 ${priorSamples}/${params.quantileMinValid} 個有效交易日（不含當日）` : undefined;
  const lights = [
    { label: '指數價量偏弱', value: latest.vol60_weak, na: market === 'us' },
    { label: '領頭羊突破受阻', value: latest.leader_lag, na: false },
    { label: '突破家數背離', value: latest.breadth_divergence, na: false, reason: breadthHistoryNote },
  ];
  const unknown = lights.filter(light => !light.na && light.value === null).length;
  const observed = lights.filter(light => !light.na).length;
  // This score is market-wide; changing the chart's selected index must not change its interpretation.
  const drawdown = report.update?.status === 'retained' ? null :
    currentMarketDrawdown(report.indices[cfg.indices[0]!]?.series ?? [], report.asOf);
  const correction = drawdown != null && drawdown >= params.correctionDrop;
  useEffect(() => {
    onInactive(correction);
    return () => onInactive(false);
  }, [correction, onInactive]);
  return <>
    <SignalTile signal="warning" value={correction ? '修正中' : `${latest.warning_level} 項亮燈`} muted={correction} alert={!correction && latest.warning_level > 0}
      note={correction ? '本警示暫不適用' : `${observed} 項觀察 · ${unknown} 項資料不足`} />
    <button type="button" className="mw-summary" aria-expanded={open} aria-controls={!compact || open ? detailId : undefined} onClick={() => setOpen(value => !value)}>
      <span className="mw-summary-text"><b>多頭末期警示</b><small>{observed} 項觀察 · {unknown} 項資料不足</small></span>
      <span className="mw-summary-count">{correction ? <b>修正中</b> : <><b>{latest.warning_level}</b><small> 項亮燈</small></>}</span>
    </button>
    {report.update?.status === 'retained' && <p className="mw-update-note" role="status">本市場未更新，保留 <MarketDate value={report.asOf} /> 的已發布資料。原因：{report.update.reason}</p>}
    {correction && <p className="mw-update-note" role="status">
      目前為修正中，本警示用於多頭末期，暫不適用。{cfg.indices[0]} 距近 60 個有效交易日收盤高點 −{(drawdown * 100).toFixed(1)}% · 資料日 <MarketDate value={report.asOf} />
    </p>}
    {(!compact || open) && <div className="mw-detail" id={detailId}>
    <div className="mw-score"><b>{latest.warning_level} <small>項亮燈</small></b><span>{correction ? '修正中，僅列原始燈號' : unknown ? `${unknown} 項資料不足` : latest.warning_level ? '風險升高' : '目前未亮燈'}</span><MarketDate value={report.asOf} /></div>
    <p className="mw-purpose">不是買賣訊號；抓不到修正時點，但亮燈後下一次修正較深的比例較高</p>
    <ul className="mw-lights">{lights.map(light => <li key={light.label} data-state={light.na || light.value === null ? 'na' : light.value ? 'warning' : 'off'}>
      <i aria-hidden="true" /><span>{light.label}</span><b>{light.na ? '不適用（無歷史驗證）' : light.value === null ? (light.reason ?? '資料不足') : light.value ? '警示' : '未亮燈'}</b>
    </li>)}</ul>
    <div className="mw-chart-block mw-chart-main">
      <div className="mw-tools"><label>指數<select aria-label="警示指數" value={selected} onChange={event => setSelected(event.target.value)}>{cfg.indices.map(symbol => <option key={symbol}>{symbol}</option>)}</select></label>
        <label>窗口<select aria-label="警示價量窗口" value={window} onChange={event => setWindow(Number(event.target.value) as typeof window)}>{params.windows.map(value => <option key={value} value={value}>{value} 日</option>)}</select></label></div>
      <p className="source-note">{index.validated ? '僅台股有歷史參考價值' : '此指數無歷史驗證'}{index.proxy ? ` · 成交量代理 ${index.proxy}` : ''} · {sourceLabel(index.meta?.price.source)}{index.proxy && index.meta?.volume ? ` · 量來源：${sourceLabel(index.meta.volume.source)}` : ''}</p>
      <dl className="mw-values"><div><dt>上漲日量增</dt><dd>{ratio(index.latest[`up_vol_up_ratio_${window}`])}</dd></div><div><dt>下跌日量縮</dt><dd>{ratio(index.latest[`down_vol_down_ratio_${window}`])}</dd></div><div><dt>avg60／過去中位數</dt><dd>{ratio(index.latest.avg60)}／{ratio(index.latest.median756)}</dd></div></dl>
      <TimeChart lines={withIndex(volumeLines)} format={percent} leftScale={priceScale} rightScale={ratioScale} zoom zoomTitle={`指數價量比例 · ${window} 日${window <= 10 ? '（每週取一次）' : ''}`} showLastValues={false} className="mw-plot" fullYearTicks ariaLabel={`${selected} 指數價量比例圖`}
        bands={[...grey(selected), ...stateBands(index.series, i => index.series[i]!.vol60_weak === true, palette.red + '28')]} />
      <p className="mw-legend">{scaleLegend} · 藍：上漲日量增 · 綠：下跌日量縮 · 黃：60日平均 · 紫虛線：過去中位數 · 紅底：價量偏弱</p>
    </div>
    <div className="mw-chart-block">
      <dl className="mw-values"><div><dt>領頭羊</dt><dd>{ratio(latest.leader_success)}</dd></div><div><dt>全市場</dt><dd>{ratio(latest.market_success)}</dd></div></dl>
      <TimeChart lines={withIndex([marketLine('leader_success', '領頭羊', COLORS[0]!), marketLine('market_success', '全市場', COLORS[1]!)])}
        format={percent} leftScale={priceScale} rightScale={ratioScale} zoom zoomTitle="領頭羊 vs 全市場突破成功率" showLastValues={false} className="mw-plot" fullYearTicks ariaLabel="領頭羊與全市場突破成功率圖"
        bands={[...grey(cfg.indices[0]!), ...stateBands(report.series, i => report.series[i]!.leader_lag === true, palette.red + '28')]} />
      <p className="mw-legend">{hasClose && '白線：指數收盤 · '}藍：領頭羊 · 綠：全市場 · 紅底：領頭羊落後</p>
    </div>
    <div className="mw-chart-block"><p className="mw-latest">{latest.breakout_count_per_1000 === null ? '資料不足' : number(latest.breakout_count_per_1000)}<small>／近 {params.countWindow} 日</small></p>
      <TimeChart lines={withIndex([marketLine('breakout_count_per_1000', '突破家數', COLORS[0]!), marketLine('count_p30', '歷史分位', COLORS[3]!, true)])}
        format={number} leftScale={priceScale} rightScale={countScale} zoom zoomTitle="突破家數 · 每千檔" showLastValues={false} className="mw-plot" fullYearTicks ariaLabel="每千檔突破家數圖" bands={grey(cfg.indices[0]!)} />
      <p className="mw-legend">{hasClose && '白線：指數收盤 · '}藍：突破家數 · 紫虛線：過去的偏低門檻</p>
    </div>
    <p className="mw-legend">灰底：大盤跌 {percent(params.correctionDrop)} 以上的修正段，事後才標上，僅供回顧</p>
    <ResearchNote title="計算說明">
      <p>圖上的塗色：價量偏弱是 60 日平均低於前 {params.medianWindow} 日中位數 {params.volumeGap * 100} 點；領頭羊落後是上漲走勢中落後全市場 {params.leaderGap * 100} 點以上（{cfg.successWindow} 日成熟窗口、{params.smoothDays} 日平均，少於 {params.minBreakouts} 次留空）；突破家數的門檻是過去 {params.quantileWindow} 日的 {params.countQuantile * 100}% 分位（至少 {params.quantileMinValid} 個有效值）。</p>
      <p>灰底由收盤高點至低點以 zigzag 事後標註，未完成段會變動，不參與燈號；後兩圖的灰底以市場基準指數 {cfg.indices[0]} 為準。</p>
      <p>每個高點只算第一次、只算更高的高點；收盤 ≥ 關鍵點＋{params.closeBufferAtr} ATR({params.atrPeriod})，再觀察完整 {params.observationDays} 個交易日，最低價皆大於關鍵點 × (1−{params.barrier}) 才成功。重試、較低高點、收盤沒站上另列，不進成功率分母。</p>
      <p>{params.leaderReturnDays} 日報酬、前 {params.liquidityDays} 日平均成交值；{params.leaderMembership}。{params.countDenominator}。{params.firstPivot}。</p>
      <p>領頭羊：平均成交值（收盤價 × 股數代理）至少 {cfg.minAmount.toLocaleString('zh-TW')} {market === 'tw' ? 'TWD' : 'USD'}、前日股價至少 {cfg.minPrice}，取報酬前 {percent(cfg.leaderShare)}。已知零量計為零，未知量保持缺值。</p>
      <p>所有中位數與分位數只用當日以前資料；只採已收盤日線，不跨無效日比較。上漲走勢：收盤高於 {params.trendDays} 日均線且均線高於 {params.trendSlopeDays} 日前。近 {params.highWindow} 日高點 × {params.nearHigh} 以上才檢查家數背離。</p>
      <p>指數優先採 Yahoo 已收盤日線，下載不足時以 GitHub 永久封存備援；兩者均為分割調整、未作股利還原，實際來源見各指數標示。個股使用 universe-full 的完整名單與日線快取。以下研究結論為使用者提供的原文，本次未重新驗證完整 21 年研究。</p>
      <p>{params.diagnosticDenominators}</p>
      {report.limitations.map(text => <p key={text}>{text}</p>)}
      {data.evidence.map(text => <p className="mw-evidence" key={text}>{text}</p>)}
      <details><summary>完整門檻設定</summary><pre>{JSON.stringify(params, null, 2)}</pre></details>
      <p>資料日 <MarketDate value={report.asOf} /> · 計算時間 <MarketDate value={report.update?.generatedAt ?? data.generatedAt} timestamp /> · 有效 {report.evaluated}／{report.universeCount} 檔 · 名單日 <MarketDate value={report.listingAsOf} /></p>
    </ResearchNote>
    </div>}
  </>;
}
export function MarketWarningCard({ market, onInactive }: { market: 'tw' | 'us'; onInactive: (inactive: boolean) => void }) {
  const [retry, setRetry] = useState(0);
  const [loaded, setLoaded] = useState<{ retry: number; result: WarningsResult }>();
  useEffect(() => {
    const controller = new AbortController();
    void loadMarketWarnings(controller.signal).then(result => { if (!controller.signal.aborted) setLoaded({ retry, result }); });
    return () => controller.abort();
  }, [retry]);
  const result = loaded?.retry === retry ? loaded.result : undefined;
  const report = result?.data?.markets[market];
  const ready = !!result?.data && !!report && 'asOf' in report;
  return <section className="card market-warning-card" id={signalCardId('warning')} aria-label="多頭末期警示" data-ready={ready ? '' : undefined}><h2>多頭末期警示 <small>{market === 'tw' ? '台股' : '美股'}</small></h2>
    {result?.data && report ? 'asOf' in report ? <WarningBody key={market} data={result.data} market={market} report={report} onInactive={onInactive} /> : <div role="status">
      <p className="mw-update-note">本市場未更新：{report.update.reason}。尚無可保留的已發布資料。</p>
      <button type="button" onClick={() => setRetry(value => value + 1)}>重試警示資料</button>
    </div> : <div role="status"><p>{result?.error ?? '載入警示資料…'}</p>
      {result?.error && <button type="button" onClick={() => setRetry(value => value + 1)}>重試警示資料</button>}</div>}
  </section>;
}
