import { MarketDate } from './MarketDate';
import { palette } from '../app/palette';
import { liquidityDescription } from '../report/indicatorLiquidity';
import { useEffect, useId, useState } from 'react';
import {
  loadBreakoutWarning, type BreakoutWarning, type BreakoutWarningMarket, type BreakoutWarningMethod,
  type BreakoutWarningResult, type BreakoutWarningMargin, type BreakoutWarningContextPoint,
} from '../report/breakoutWarning';
import { useCompactLayout } from './useCompactLayout';
import { TimeChart, type ChartLine, type ChartScale } from './rates/TimeChart';
import { expiredWarningSummary } from './marketPresentation';
import { RetailLeverageLine } from './RetailLeverageLine';
import { HelpDisclosure } from './HelpDisclosure';
import { SignalTile } from './SignalOverview';
import { signalCardId } from './signalOverviewSlot';
import './breakoutWarning.css';

const ORDER = ['swing', 'ema20'] as const;
type MethodKey = typeof ORDER[number];
type MarketKey = 'tw' | 'us';
const ACTIVE_DAYS: Record<MarketKey, number> = { tw: 20, us: 40 };
const isActive = (method: BreakoutWarningMethod) => method.latest.active ?? method.latest.low;
const hasV2Method = ({ latest, stats }: BreakoutWarningMethod) =>
  latest.active !== undefined || latest.episodeStart !== undefined || latest.episodeDay !== undefined ||
  stats.byDay !== undefined || stats.base !== undefined || stats.byStart !== undefined ||
  stats.list.some(e => e.retest !== undefined || e.bearSwingAny !== undefined ||
    e.bearSwingDay40 !== undefined || e.bearTrend !== undefined || e.fromHigh60 !== undefined || e.margin !== undefined);
const pct = (value: number | null, digits = 1) => value === null ? '資料不足' : `${(value * 100).toFixed(digits)}%`;
const rank = (value: number | null) => value === null ? '資料不足' : `P${Number(value.toFixed(1))}`;
const signedMove = (value: number | null, digits: number) => `${value !== null && value > 0 ? '+' : ''}${pct(value, digits)}`;
const indexFormat = (value: number) => value.toLocaleString('zh-TW', { maximumFractionDigits: 0 });
const rankFormat = (value: number) => 'P' + value.toFixed(0);
const indexScale: ChartScale = { format: indexFormat, logarithmic: true };
const percentileScale: ChartScale = { format: rankFormat, range: { min: 0, max: 100 } };

function CombinedChart({ market, method, limit }: { market: BreakoutWarningMarket; method: BreakoutWarningMethod; limit: number }) {
  const lines: ChartLine[] = [
    { id: '指數', scale: 'left', color: palette.text, points: market.closes.map(row => ({ time: row.date, value: row.close })) },
    { id: '分位', scale: 'right', color: palette.accent, points: method.rows.map(row => ({ time: row.date, value: row.pct })) },
    { id: 'P' + limit + ' 門檻', scale: 'right', color: palette.red, dashed: true, width: 1, points: method.rows.map(row => ({ time: row.date, value: limit })) },
  ];
  const bands = method.rows.filter(row => row.low).map(row => ({ from: row.date, to: row.date, color: palette.red + '33' }));
  return <>
    <TimeChart lines={lines} format={rankFormat} leftScale={indexScale} rightScale={percentileScale} bands={bands} zoom
      className="bw-chart bw-combined" ariaLabel={market.index.name + '與' + method.label + '達成率分位合併圖'} />
    <p className="bw-legend">左：{market.index.name}（對數） · 右：達成率近兩年分位（0–100） · P{limit} 虛線 · 紅底：該日分位偏低</p>
  </>;
}

const countText = (count: number, n: number) => n === 0 ? '無樣本' : `${count}/${n}`;
const percentText = (value: number | null | undefined, digits = 1) =>
  value == null ? '資料不足' : `${value < 0 ? '−' : ''}${(Math.abs(value) * 100).toFixed(digits)}%`;
function marginText(margin: BreakoutWarningMargin | null | undefined) {
  if (!margin) return '資料不足';
  if (margin.state === 'cold') return `過冷 ${percentText(margin.coldMdd, 0)}`;
  const heat = margin.heatPct === null ? '資料不足' : rankFormat(margin.heatPct);
  return `${margin.state === 'hot' ? '過熱' : '不熱不冷'} ${heat}`;
}

function ContextLine({ label, date, point, marketKey }: {
  label: string; date?: string; point?: BreakoutWarningContextPoint | null; marketKey: MarketKey;
}) {
  return <div><dt>{label}{date && <> <MarketDate value={date} /></>}</dt><dd>
    {marketKey === 'tw' && <span>融資：{marginText(point?.margin)}</span>}
    <span>大盤離 60 日高點：{percentText(point?.fromHigh60)}</span>
  </dd></div>;
}

function MethodStatus({ method, activeDays }: { method: BreakoutWarningMethod; activeDays: number }) {
  const { latest } = method;
  // An explicit false is authoritative even when the snapshot percentile remains low.
  if (latest.active === undefined) return <span className="bw-label">{latest.low
    ? `▼ 偏低提醒 · 已連續 ${latest.lowDays} 個交易日` : '● 未偏低'}</span>;
  const day = latest.episodeDay ?? '未知';
  const start = latest.episodeStart ? <MarketDate value={latest.episodeStart} /> : '未知';
  const hasEpisode = latest.episodeStart != null || latest.episodeDay != null;
  const summary = expiredWarningSummary(latest.episodeStart, latest.episodeDay, latest.low, latest.pct);
  const dateText = latest.episodeStart?.slice(5).replace('-', '/');
  const at = dateText ? summary.indexOf(dateText) : -1;
  return <div className="bw-status">
    <span className="bw-label">{latest.active
      ? <>▼ 提醒中 · 第 {day}／{activeDays} 天（{start} 起）</>
      : hasEpisode ? (dateText && at >= 0 ? <>{summary.slice(0, at)}<time dateTime={latest.episodeStart!} title={latest.episodeStart!}>{dateText}</time>{summary.slice(at + dateText.length)}</> : summary) : '● 未偏低'}</span>
    {latest.active && <span className="bw-snapshot-rank"><MarketDate value={latest.date} /> 分位 {rank(latest.pct)}
      {latest.pct !== null && (latest.low ? '（仍偏低）' : '（已回升）')}</span>}
  </div>;
}

const OUTCOME_LABELS = ['跌 ≥7%', '二次探底', '曾轉空頭走勢', '第 40 天仍空頭走勢', '大趨勢轉空'] as const;
const GROUP_OUTCOMES = [OUTCOME_LABELS[0], OUTCOME_LABELS[1], OUTCOME_LABELS[3]];
const START_GROUP_LABELS = {
  hot: '融資過熱', neutral: '融資不熱不冷', cold: '融資過冷',
  'above-10': '大盤跌幅未達 10%', 'at-or-below-10': '大盤跌幅達 10%',
} as const;
const LONG_GROUP_LABELS = {
  'between-15-and-10': '大盤跌幅 10% 至未滿 15%',
  'at-or-below-15': '大盤跌幅達 15%',
} as const;

function DayTable({ method }: { method: BreakoutWarningMethod }) {
  const { stats, latest } = method;
  const days = [...(stats.byDay ?? [])].sort((a, b) => a.day - b.day);
  const current = latest.episodeDay == null ? undefined
    : days.filter(row => row.day <= latest.episodeDay!).at(-1)?.day;
  const base = stats.base;
  return <section className="bw-stat-section">
    <h4>提醒第 N 天時，之後 40 個交易日</h4>
    {!days.length && !base ? <p className="bw-table-note">資料不足</p> :
      <div className="bw-table-scroll" role="region" aria-label="提醒天數統計" tabIndex={0}>
        <table className="bw-table bw-day-table"><thead><tr><th scope="col">提醒日</th>
          {OUTCOME_LABELS.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{days.map(row => <tr key={row.day} data-current={row.day === current ? 'true' : undefined}>
            <th scope="row">第 {row.day} 天</th>
            {[row.hit7, row.retest, row.bearSwingAny, row.bearSwingDay40, row.bearTrend].map((value, i) =>
              <td key={OUTCOME_LABELS[i]}>{countText(value, row.n)}</td>)}
          </tr>)}</tbody>
          <tfoot><tr><th scope="row">任一天</th>
            {[base?.hit7Rate, base?.retestRate, base?.bearSwingAnyRate, base?.bearSwingDay40Rate, base?.bearTrendRate]
              .map((value, i) => <td key={OUTCOME_LABELS[i]}>{base?.n === 0 ? '無樣本' : pct(value ?? null)}</td>)}
          </tr></tfoot>
        </table>
      </div>}
  </section>;
}

function StartGroups({ method }: { method: BreakoutWarningMethod }) {
  const rows = method.stats.byStart;
  return <details className="bw-groups">
    <summary>依提醒開始時的狀態分組</summary>
    <p className="bw-table-note">樣本少，僅供參考</p>
    {!rows?.length ? <p className="bw-table-note">資料不足</p> :
      <div className="bw-table-scroll" role="region" aria-label="提醒開始狀態分組統計" tabIndex={0}>
        <table className="bw-table"><thead><tr><th scope="col">開始狀態</th>
          {GROUP_OUTCOMES.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{rows.map(row => <tr key={row.group}>
            <th scope="row">{START_GROUP_LABELS[row.group]}</th>
            {[row.hit7, row.retest, row.bearSwingDay40].map((value, i) =>
              <td key={GROUP_OUTCOMES[i]}>{countText(value, row.n)}</td>)}
          </tr>)}</tbody>
        </table>
      </div>}
  </details>;
}

function LongHistory({ market }: { market: BreakoutWarningMarket }) {
  const rows = market.longHistory;
  return <details className="bw-groups">
    <summary>2007 年起：大盤已跌深時，融資冷不冷的差別</summary>
    <p className="bw-table-note">樣本少，僅供參考</p>
    {!rows?.length ? <p className="bw-table-note">資料不足</p> :
      <div className="bw-table-scroll" role="region" aria-label="大盤跌深與融資長期統計" tabIndex={0}>
        <table className="bw-table"><thead><tr><th scope="col">大盤跌幅</th><th scope="col">融資</th>
          {GROUP_OUTCOMES.map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{rows.map(row => <tr key={row.fromHigh + ':' + row.marginCold}>
            <th scope="row">{LONG_GROUP_LABELS[row.fromHigh]}</th><td>{row.marginCold ? '過冷' : '未過冷'}</td>
            {[row.hit7, row.retest, row.bearSwingDay40].map((value, i) =>
              <td key={GROUP_OUTCOMES[i]}>{countText(value, row.n)}</td>)}
          </tr>)}</tbody>
        </table>
      </div>}
  </details>;
}

// A true event can already be observed in an unfinished window; false cannot yet be concluded.
const eventText = (value: boolean | null | undefined, pending: boolean) =>
  value === true ? '是' : value === false && !pending ? '否' : '未知';

function EpisodeHistory({ method, data, marketKey, v2 }: {
  method: BreakoutWarningMethod; data: BreakoutWarning; marketKey: MarketKey; v2: boolean;
}) {
  const { stats } = method, p = data.params;
  if (!stats.list.length) return null;
  return <details className="bw-episodes"><summary>歷次提醒</summary>
    <div className="bw-table-scroll" role="region" aria-label="歷次提醒統計" tabIndex={0}>
      <table className="bw-table"><thead><tr><th scope="col">開始日</th><th scope="col">達成率</th><th scope="col">分位</th>
        <th scope="col">{p.horizonDays} 日最低價相對起點</th>
        {v2 && <>{marketKey === 'tw' && <th scope="col">融資（開始時）</th>}
          <th scope="col">離 60 日高點</th><th scope="col">二次探底</th><th scope="col">空頭走勢</th></>}
      </tr></thead><tbody>
        {[...stats.list].reverse().map(e => <tr key={e.date} data-hit={e.hit === null ? 'pending' : String(e.hit)}>
          <td>{e.date}</td><td>{pct(e.rate)}</td><td>{rank(e.pct)}</td><td>{e.drawdown === null ? '觀察中' : signedMove(e.drawdown, 2)}</td>
          {v2 && <>{marketKey === 'tw' && <td>{marginText(e.margin)}</td>}
            <td>{percentText(e.fromHigh60)}</td><td>{eventText(e.retest, e.hit === null)}</td>
            <td className="bw-event-outcomes">
              <span>曾轉：{eventText(e.bearSwingAny, e.hit === null)}</span>
              <span>第 40 天：{eventText(e.bearSwingDay40, e.hit === null)}</span>
              <span>大趨勢：{eventText(e.bearTrend, e.hit === null)}</span>
            </td></>}
        </tr>)}
      </tbody></table>
    </div>
  </details>;
}

function MethodBlock({ methodKey, method, data, market, marketKey, v2, activeDays }: {
  methodKey: MethodKey; method: BreakoutWarningMethod; data: BreakoutWarning; market: BreakoutWarningMarket;
  marketKey: MarketKey; v2: boolean; activeDays: number;
}) {
  const { latest, stats } = method, p = data.params;
  const done = stats.episodes;
  return <div className="bw-method" data-method={methodKey} data-state={isActive(method) ? 'low' : 'normal'}>
    <div className="bw-method-head">
      <h3>{method.label}</h3>
      <MethodStatus method={method} activeDays={activeDays} />
    </div>
    {v2 && <dl className="bw-context">
      <ContextLine label="提醒開始" point={market.context?.byMethod?.[methodKey]} marketKey={marketKey} />
      <ContextLine label="資料日" date={market.asOf} point={market.context} marketKey={marketKey} />
    </dl>}
    <dl className="bw-values">
      <div><dt>近期達成率</dt><dd>{pct(latest.rate)}<small>（{latest.n.toLocaleString('zh-TW')} 筆）</small></dd></div>
      <div><dt>近兩年分位</dt><dd>{rank(latest.pct)}<small>（偏低門檻：≤ P{p.lowPercentile}）</small></dd></div>
    </dl>
    <div className="bw-figure"><CombinedChart market={market} method={method} limit={p.lowPercentile} /></div>
    <p className="bw-history">
      {done ? <>過去 {done} 次提醒，{p.horizonDays} 個交易日內大盤跌 {Math.round(p.drawdown * 100)}% 以上 <b>{stats.hits} 次</b>
        （任一天約 {pct(stats.baseHitRate, 0)}）；期間最低價相對起點的平均變動 {signedMove(stats.avgDrawdown, 1)}（任一天 {signedMove(stats.baseAvgDrawdown, 1)}）。</>
        : '尚無已完成的歷史提醒。'}
      {stats.pending ? ` 另有 ${stats.pending} 次尚在觀察中。` : ''}
    </p>
    {v2 && <DayTable method={method} />}
    {v2 && marketKey === 'tw' && <StartGroups method={method} />}
    <EpisodeHistory method={method} data={data} marketKey={marketKey} v2={v2} />
  </div>;
}

export function WarningBody({ data, market, marketKey = market === data.markets.tw ? 'tw' : 'us' }: {
  data: BreakoutWarning; market: BreakoutWarningMarket; marketKey?: MarketKey;
}) {
  const methods = ORDER.flatMap(key => market.methods[key] ? [[key, market.methods[key]] as [MethodKey, BreakoutWarningMethod]] : []);
  const activeCount = methods.filter(([, m]) => isActive(m)).length;
  const v2 = data.params.activeDays !== undefined || market.context !== undefined || market.longHistory !== undefined ||
    methods.some(([, method]) => hasV2Method(method));
  const expiredLow = methods.some(([, { latest }]) => latest.active === false && latest.low);
  const status = activeCount ? '風險升高' : expiredLow ? '提醒期已結束，目前達成率仍偏低' : v2 ? '目前沒有進行中的提醒' : '未偏低';
  const countLabel = v2 ? '項提醒中' : '項偏低';
  const activeDays = data.params.activeDays?.[marketKey] ?? ACTIVE_DAYS[marketKey];
  const compact = useCompactLayout();
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const p = data.params;
  const retainedNotice = market.update?.status === 'retained' && <>
    沿用 <time dateTime={market.asOf} title={market.asOf}>{market.asOf.slice(5).replace('-', '/')}</time> 的資料：這次{marketKey === 'tw' ? '台股' : '美股'}資料不夠完整
  </>;
  return <>
    <SignalTile signal="breakout-warning" value={activeCount ? `${activeCount} ${countLabel}` : expiredLow ? '仍偏低' : v2 ? '未提醒' : '未偏低'}
      alert={activeCount > 0 || expiredLow} note={methods.map(([, m]) => `${m.label} ${rank(m.latest.pct)}`).join(' · ')} />
    <button type="button" className="bw-summary" aria-expanded={open} aria-controls={!compact || open ? detailId : undefined} onClick={() => setOpen(v => !v)}>
      <span className="bw-summary-text"><b>突破達成率警示</b>{expiredLow && <small>{status}</small>}<small>{methods.map(([, m]) => m.label).join('、')} · 日頻資料日 <MarketDate value={market.asOf} /></small>{compact && retainedNotice && <small className="bw-retained">{retainedNotice}</small>}</span>
      {activeCount > 0 && <span className="bw-summary-count"><b>{activeCount}</b><small>／{methods.length} {countLabel}</small></span>}
    </button>
    {(!compact || open) && <div className="bw-detail" id={detailId}>
      <div className="bw-score"><b>{status}</b>{activeCount > 0 && <span>{activeCount}／{methods.length} {countLabel}</span>}<span>日頻資料日 <MarketDate value={market.asOf} /></span></div>
      {!compact && retainedNotice && <p className="bw-retained">{retainedNotice}</p>}
      <p className="bw-purpose"><b>不是賣出訊號。</b>{v2
        ? `提醒之後大約 ${activeDays} 個交易日內，大盤較深回檔的比例較高，之後大致回到一般水準。`
        : '提醒之後一段時間，大盤較深回檔的比例較高；但回測中報酬並沒有比較差。'}</p>
      {methods.map(([key, m]) => <MethodBlock key={key} methodKey={key} method={m} data={data} market={market}
        marketKey={marketKey} v2={v2} activeDays={activeDays} />)}
      {v2 && marketKey === 'tw' && <LongHistory market={market} />}
      <div className="bw-notes"><HelpDisclosure label="計算與資料說明">
        <p>提醒：全市場突破的成功率跌到自己近兩年最低一成。{v2 && '提醒期內大盤轉成空頭走勢的比例也較高。融資與大盤跌幅只是背景資訊，不改變提醒等級。'}</p>
        {market.note && <p>{market.note}</p>}
        {market.liquidity && <p>{liquidityDescription(market.liquidity)}</p>}
        <p>達成率：訊號日落在參考日前 {p.windowDays - 1}～{p.observationDays} 個交易日、已滿 {p.observationDays} 日的突破，{p.observationDays} 日內最低價都守住才算成功（與突破卡片「固定五日守住」相同）；少於 {p.minSignals} 筆留空。分位：與自己過去 {p.percentileWindow} 個交易日相比（至少 {p.percentileMinValid} 個有效值），只用當日以前資料。</p>
        <p>是否偏低以未四捨五入的分位判定，顯示 P{p.lowPercentile} 時不一定偏低。{v2 && '提醒期另依最近一次提醒起算的交易日數判定。'}提醒間隔不到 {p.episodeGapDays} 個交易日的算同一次；最低價以提醒當天收盤為基準，看之後 {p.horizonDays} 個交易日。正值表示期間最低價仍高於起點。</p>
        <p>樣本少（2021 年起），提醒多集中在 2022 年空頭；歷史突破取自永久封存的股票，包含封存後下市的，但不含更早下市的，仍有存活者偏差。資料來自 GitHub 永久 K 線封存，通常比當日行情晚一個交易日。現行名單共 {market.stocks.toLocaleString('zh-TW')} 檔，成功讀取 {(market.stocks - market.failedStocks).toLocaleString('zh-TW')} 檔{market.failedStocks ? `，${market.failedStocks} 檔沒有可讀取的封存` : ''}。這裡統計可讀取的歷史封存，不要求資料日有成交；下方每週六更新的「全市場突破條件達成率」另採自己的週報資料日，市場寬度與週報都從現行名單中，只計資料日有有效日線且成交量大於零的股票。</p>
      </HelpDisclosure></div>
    </div>}
  </>;
}

export function BreakoutWarningCard({ market }: { market: 'tw' | 'us' }) {
  const [result, setResult] = useState<BreakoutWarningResult>();
  useEffect(() => {
    const controller = new AbortController();
    void loadBreakoutWarning(controller.signal).then(value => { if (!controller.signal.aborted) setResult(value); });
    return () => controller.abort();
  }, []);
  const report = result?.data?.markets[market];
  const ready = !!result?.data && !!report && Object.keys(report.methods).length > 0;
  return <section className="card breakout-warning-card" id={signalCardId('breakout-warning')} aria-label="突破達成率警示" data-testid="breakout-warning-card" data-ready={ready ? '' : undefined}>
    <h2>突破達成率警示 <small>{market === 'tw' ? '台股' : '美股'}</small></h2>
    {ready ? <WarningBody key={market} data={result.data!} market={report} marketKey={market} />
      : <p className="muted-text" role="status">{result?.error ?? (result ? '此市場的突破達成率警示尚未產生。' : '正在載入突破達成率警示…')}</p>}
    {ready && market === 'tw' && <RetailLeverageLine />}
  </section>;
}
