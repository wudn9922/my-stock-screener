import { useEffect, useState } from 'react';
import { usePageActive } from '../app/pageActivity';
import { loadSentiment, type SentimentReport, type SentimentMarket, type SentimentLayer } from '../report/sentiment';
import { formatDateTime } from '../ui/format';
import { PageState } from '../ui/PageState';
import './sentimentPage.css';

const MARKETS = { tw: '台股', us: '美股' } as const;
const LAYERS = { retail: '散戶網路評論', youtube: 'YouTube 財經影片', analysts: '分析師評論' } as const;
const STANCES = { bullish: '看多', bearish: '看空', neutral: '中立' } as const;
const MARKET_KEYS = ['tw', 'us'] as const;
const LAYER_KEYS = ['retail', 'youtube', 'analysts'] as const;
const STANCE_KEYS = ['bullish', 'bearish', 'neutral'] as const;
const number = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 0 });
const percent = new Intl.NumberFormat('zh-TW', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const pct = (value: number) => `${percent.format(value)}%`;
const point = (value: number) => `${value > 0 ? '+' : value < 0 ? '−' : ''}${percent.format(Math.abs(value))}`;
type LayerData = NonNullable<SentimentReport['markets'][SentimentMarket][SentimentLayer]>;

function DateLabel({ value, withTime = false }: { value: string; withTime?: boolean }) {
  return <time dateTime={value}>{formatDateTime(value, withTime)}</time>;
}

/** A report marks an unreliable layer in the note's leading 【…】 tag, e.g. 【信度不足，暫不採計】. */
const isExcluded = (layer: LayerData) => /^\s*【[^】]*不採計[^】]*】/u.test(layer.basis_note ?? '');

/** Summarize an observed cohort the report itself counts, never average incompatible sample counts into a market-wide result. */
export function cohortLead(cohorts: SentimentReport['markets'][SentimentMarket]) {
  let largest: { key: SentimentLayer; layer: LayerData } | null = null;
  for (const key of LAYER_KEYS) {
    const layer = cohorts[key];
    if (layer && !isExcluded(layer) && layer.sample_size > (largest?.layer.sample_size ?? 0)) largest = { key, layer };
  }
  if (!largest) return null;
  const { key, layer } = largest;
  const maximum = Math.max(...STANCE_KEYS.map(stance => layer[`${stance}_pct`]));
  const leaders = STANCE_KEYS.filter(stance => layer[`${stance}_pct`] === maximum);
  return { key, leaders, percent: maximum, sampleSize: layer.sample_size };
}

function ReportHeader({ report, onReload }: { report: SentimentReport; onReload: () => void }) {
  const sample = report.kind === 'sample';
  return (
    <header className="sentiment-header">
      <div>
        <p className="sentiment-badge" data-kind={report.kind}>{sample ? '試跑範例 · 非正式報告' : '最新一期報告'}</p>
        <div className="sentiment-dates">
          {sample && report.sample_date && <p>試跑日期 <DateLabel value={report.sample_date} /></p>}
          <p>採樣期間 {report.period
            ? <><DateLabel value={report.period.start} /> 至 <DateLabel value={report.period.end} /></>
            : '未提供'}</p>
          {report.generated_at && <p>產生時間 <DateLabel value={report.generated_at} withTime />（台北）</p>}
        </div>
      </div>
      <button className="ghost-button sentiment-reload" type="button" onClick={onReload}>重新整理報告</button>
    </header>
  );
}

function ReportSummary({ report }: { report: SentimentReport }) {
  return (
    <section className="card sentiment-summary" aria-labelledby="sentiment-summary-heading">
      <h2 id="sentiment-summary-heading">{report.kind === 'sample' ? '試跑重點' : '本週觀察'}</h2>
      {report.summary && <p className="sentiment-editorial">{report.summary}</p>}
      <ul className="sentiment-summary-markets">
        {MARKET_KEYS.map(market => {
          const lead = cohortLead(report.markets[market]);
          return <li key={market}>
            <b>{MARKETS[market]}</b>
            {lead
              ? <span>{LAYERS[lead.key]}（{number.format(lead.sampleSize)} {lead.key === 'youtube' ? '支' : '則'}）：{lead.leaders.map(stance => STANCES[stance]).join('、')}{lead.leaders.length > 1 ? '並列最高 ' : '占比最高 '}{pct(lead.percent)}</span>
              : <span>尚無可比較樣本</span>}
          </li>;
        })}
      </ul>
      <p className="sentiment-disclaimer">這是線上聲量占比，不代表實際部位或全體投資人，也不是投資建議。</p>
    </section>
  );
}

function Distribution({ data }: { data: LayerData }) {
  const weekChange = data.wow_change_pp;
  return (
    <>
      <span className="sentiment-bar" aria-hidden="true">
        {STANCE_KEYS.map(stance => (
          <span key={stance} className={`sentiment-tone-${stance}`} style={{ flexGrow: data[`${stance}_pct`] }} />
        ))}
      </span>
      <span className="sentiment-proportions">
        {STANCE_KEYS.map(stance => <span key={stance}>
          <i className={`sentiment-tone-${stance}`} aria-hidden="true" />{STANCES[stance]} <b>{pct(data[`${stance}_pct`])}</b>
        </span>)}
      </span>
      {weekChange && <span className="sentiment-week">
        與上週比（百分點）：
        {STANCE_KEYS.map((stance, index) => <span key={stance}>
          {index > 0 ? ' · ' : ''}{STANCES[stance]} {point(weekChange[stance])}
        </span>)}
      </span>}
    </>
  );
}

function MarketTable({ market, cohorts }: { market: SentimentMarket; cohorts: SentimentReport['markets'][SentimentMarket] }) {
  const label = MARKETS[market];
  return (
    <section className="card sentiment-market" aria-labelledby={`sentiment-market-${market}`}>
      <h2 id={`sentiment-market-${market}`}>{label}</h2>
      {/* Above phone width the rows are laid out as grids, so the table roles are stated explicitly. */}
      <table className="sentiment-table" role="table" aria-label={`${label}看多看空比例`}>
        <thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col">樣本層別</th><th role="columnheader" scope="col">情緒分布</th><th role="columnheader" scope="col">樣本數</th></tr></thead>
        <tbody role="rowgroup">
          {LAYER_KEYS.map(layer => {
            const data = cohorts[layer];
            const unit = layer === 'youtube' ? '支' : '則';
            return <tr key={layer} role="row">
              <th role="rowheader" scope="row">{LAYERS[layer]}</th>
              <td role="cell" className="sentiment-distribution">{data ? <Distribution data={data} /> : <span className="sentiment-missing">未提供</span>}
                {data?.basis_note && <small className="sentiment-basis">{data.basis_note}</small>}</td>
              <td role="cell" className="sentiment-count">{data ? `${number.format(data.sample_size)} ${unit}` : '—'}</td>
            </tr>;
          })}
        </tbody>
      </table>
      {LAYER_KEYS.some(layer => cohorts[layer]?.basis_note) &&
        <details className="sentiment-sample-notes"><summary>樣本說明</summary><dl>
          {LAYER_KEYS.map(layer => cohorts[layer]?.basis_note &&
            <div key={layer}><dt>{LAYERS[layer]}</dt><dd>{cohorts[layer]?.basis_note}</dd></div>)}
        </dl></details>}
      {!LAYER_KEYS.some(layer => cohorts[layer]?.wow_change_pp) &&
        <p className="sentiment-card-note">未提供與上週比較。</p>}
    </section>
  );
}

function Highlights({ report }: { report: SentimentReport }) {
  return (
    <section className="card sentiment-highlights" aria-labelledby="sentiment-highlights-heading">
      <h2 id="sentiment-highlights-heading">代表性論點與來源</h2>
      {!report.highlights.length ? <p className="sentiment-card-note">此份資料未提供代表性論點或來源連結。</p> : (
        <ul className="sentiment-highlights-list">
          {report.highlights.map((item, index) => (
            <li key={`${item.url}:${index}`}>
              <p className="sentiment-highlight-context">{MARKETS[item.market]} · {STANCES[item.stance]} · <DateLabel value={item.date} /></p>
              <p>{item.summary}</p>
              <a href={item.url} target="_blank" rel="noopener noreferrer" className="sentiment-source-link">
                {item.source_name}（另開分頁）
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function MethodNotes({ report }: { report: SentimentReport }) {
  const excluded = MARKET_KEYS.flatMap(market => LAYER_KEYS.flatMap(layer => {
    const count = report.excluded[market][layer];
    return count === null ? [] : [{ market, layer, count }];
  }));
  return (
    <section className="card sentiment-method" aria-labelledby="sentiment-method-heading">
      <h2 id="sentiment-method-heading">怎麼讀這份報告</h2>
      <p>散戶網路評論、YouTube 財經影片與分析師評論分開統計。不同來源的樣本數和採樣方式可能不同，不加總成單一市場比例。</p>
      {report.notes.length > 0 && <ul>{report.notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
      <h3>剔除樣本</h3>
      {excluded.length > 0
        ? <ul>{excluded.map(({ market, layer, count }) => <li key={`${market}:${layer}`}>{MARKETS[market]} · {LAYERS[layer]}：{number.format(count)} {layer === 'youtube' ? '支' : '則'}</li>)}</ul>
        : <p>此份資料未提供剔除樣本數，不等於沒有剔除。</p>}
    </section>
  );
}

type State = Awaited<ReturnType<typeof loadSentiment>> | { status: 'loading' };

export default function SentimentPage() {
  const active = usePageActive();
  const [state, setState] = useState<State>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  const reload = () => setAttempt(value => value + 1);
  useEffect(() => {
    if (!active) return;
    const operation = new AbortController();
    void loadSentiment(undefined, undefined, operation.signal).then(result => {
      if (!operation.signal.aborted) setState(result);
    });
    return () => operation.abort();
  }, [active, attempt]);
  const refresh = () => {
    setState({ status: 'loading' });
    reload();
  };

  if (state.status === 'loading') return <PageState kind="loading" title="載入股市情緒報告…" />;
  if (state.status === 'missing') return <PageState kind="empty" title="目前沒有股市情緒報告" message={state.message} onRetry={refresh} />;
  if (state.status !== 'ok') return <PageState kind="error" title="無法顯示股市情緒報告" message={state.message} onRetry={refresh} />;
  const { report } = state;
  return (
    <div className="page sentiment-page">
      <ReportHeader report={report} onReload={refresh} />
      <ReportSummary report={report} />
      <div className="sentiment-markets">
        {MARKET_KEYS.map(market => <MarketTable key={market} market={market} cohorts={report.markets[market]} />)}
      </div>
      <Highlights report={report} />
      <MethodNotes report={report} />
    </div>
  );
}
