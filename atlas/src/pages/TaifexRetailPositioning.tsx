import { useEffect, useId, useState } from 'react';
import { usePageActive } from '../app/pageActivity';
import {
  fetchTaifexRetailPositioning,
  taifexRetailPercentileBand,
  taifexRetailTrend,
  type TaifexContract,
  type TaifexRetailLoadResult,
  type TaifexRetailPosition,
  type TaifexRetailReport,
} from '../report/taifexRetailPositioning';
import { formatDateTime } from '../ui/format';
import './taifexRetailPositioning.css';

const contracts = { TMF: '微台', MTX: '小台' } as const;
const contractKeys = ['TMF', 'MTX'] as const;
const fixed = new Intl.NumberFormat('zh-TW', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const rank = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 1 });
const lots = new Intl.NumberFormat('zh-TW');
const change = (value: number) => `${Math.abs(value) < 0.005 ? '' : value > 0 ? '+' : '−'}${fixed.format(Math.abs(value))}`;

function ContractSummary({ code, position }: { code: TaifexContract; position: TaifexRetailPosition }) {
  const band = taifexRetailPercentileBand(position.percentile1y);
  return (
    <section className="taifex-position-contract" data-primary={code === 'TMF' || undefined} aria-label={`${contracts[code]}（${code}）`}>
      <h3>{contracts[code]} <span>{code}</span></h3>
      <p className="taifex-position-current">
        <span>目前多空比</span>
        <strong>{change(position.ratioPct)}%</strong>
        {band && <span className="taifex-position-band">{band}</span>}
      </p>
      <dl className="taifex-position-metrics">
        <div><dt>週變化</dt><dd>{position.weekChangePp === null ? '資料不足' : `${change(position.weekChangePp)} 百分點`}</dd></div>
        <div><dt>近 1 年百分位</dt><dd>{position.percentile1y === null ? '資料不足' : `第 ${rank.format(position.percentile1y)} 百分位`}</dd></div>
      </dl>
      <p className="taifex-position-oi">全部未平倉 {lots.format(position.totalOi)} 口</p>
    </section>
  );
}

function Trend({ history }: { history: TaifexRetailReport['history'] }) {
  const [code, setCode] = useState<TaifexContract>('TMF');
  const id = useId();
  const width = 360;
  const height = 120;
  const { segments, ticks } = taifexRetailTrend(history, code, width, height);
  const first = history[0];
  const last = history.at(-1)!;
  const start = formatDateTime(first.date, false);
  const end = formatDateTime(last.date, false);
  const single = first.date === last.date;
  return (
    <figure className="taifex-position-trend" aria-labelledby={id}>
      <figcaption id={id}>歷史多空比走勢</figcaption>
      <div className="taifex-position-switch" role="group" aria-label="走勢契約">
        {contractKeys.map(contract => <button
          className="ghost-button"
          type="button"
          key={contract}
          aria-pressed={contract === code}
          onClick={() => setCode(contract)}
        >{contracts[contract]} {contract}</button>)}
      </div>
      <div className="taifex-position-plot">
        <div aria-hidden="true" className="taifex-position-y">
          {ticks.map(tick => <span key={tick}>{tick}%</span>)}
        </div>
        <svg
          viewBox={`0 0 ${width} ${height}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`${contracts[code]}多空比走勢，${single ? end : `${start} 至 ${end}`}，最新 ${change(last[code].ratioPct)}%`}
        >
          {ticks.map((tick, index) => (
            <line
              key={tick}
              className={tick === 0 ? 'taifex-position-zero' : 'taifex-position-grid'}
              x1={0} x2={width} y1={height / (ticks.length - 1) * index} y2={height / (ticks.length - 1) * index}
              vectorEffect="non-scaling-stroke"
            />
          ))}
          {segments.map((segment, index) => segment.length === 1
            ? <circle className="taifex-position-dot" key={index} cx={segment[0].x} cy={segment[0].y} r={2.25} />
            : <polyline
              className="taifex-position-line"
              key={index}
              points={segment.map(({ x, y }) => `${x.toFixed(2)},${y.toFixed(2)}`).join(' ')}
              vectorEffect="non-scaling-stroke"
            />)}
        </svg>
        <div className="taifex-position-x" aria-hidden="true">
          <time dateTime={first.date}>{start}</time>
          {!single && <time dateTime={last.date}>{end}</time>}
        </div>
      </div>
      <p className="taifex-position-note">{single ? '目前僅有一筆資料。' : `共 ${lots.format(history.length)} 個交易日；平日無資料時不連線（含休市）。`}</p>
    </figure>
  );
}

type ReportState =
  | Extract<TaifexRetailLoadResult, { status: 'ok' }>
  | ((Exclude<TaifexRetailLoadResult, { status: 'ok' }> | { status: 'loading' }) & { previous?: TaifexRetailReport });

const verifiedReport = (state: ReportState) => state.status === 'ok' ? state.report : state.previous;

export default function TaifexRetailPositioning() {
  const active = usePageActive();
  const headingId = useId();
  const [state, setState] = useState<ReportState>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!active) return;
    const operation = new AbortController();
    void fetchTaifexRetailPositioning(undefined, undefined, operation.signal).then(result => {
      if (!operation.signal.aborted) {
        setState(current => {
          const previous = verifiedReport(current);
          if (result.status !== 'ok') return { ...result, previous };
          // A valid but older response can come from a different publication replica.
          return previous && result.report.asOf < previous.asOf
            ? { status: 'invalid', message: '收到較早的期貨散戶資料。', previous }
            : result;
        });
      }
    });
    return () => operation.abort();
  }, [active, attempt]);

  const report = verifiedReport(state);
  const latest = report?.history.at(-1);
  return (
    <section className="card taifex-position" aria-labelledby={headingId}>
      <header className="taifex-position-header">
        <h2 id={headingId}>期貨散戶多空比</h2>
        {report && <p>資料日期 <time dateTime={report.asOf}>{formatDateTime(report.asOf, false)}</time></p>}
      </header>
      {state.status === 'loading' ? (
        <p className="taifex-position-note" role="status">{report ? '正在更新期貨散戶資料…' : '載入期貨散戶資料…'}</p>
      ) : state.status !== 'ok' && (
        <div className="taifex-position-unavailable">
          <p className="taifex-position-note" role="status">{report ? '無法更新期貨散戶資料，仍顯示上次核對的資料。' : state.message}</p>
          <button type="button" className="ghost-button" onClick={() => {
            setState(current => ({ status: 'loading', previous: verifiedReport(current) }));
            setAttempt(value => value + 1);
          }}>重試期貨資料</button>
        </div>
      )}
      {report && latest && (
        <>
          <div className="taifex-position-overview">
            {contractKeys.map(code => <ContractSummary key={code} code={code} position={latest[code]} />)}
          </div>
          <Trend history={report.history} />
        </>
      )}
      <footer className="taifex-position-source">
        <p><strong>散戶＝非三大法人，含大戶</strong>。多空比＝（散戶多單－散戶空單）÷ 全部未平倉；只採一般交易時段，加總各月份與小台週契約。結算日不含當日已到期契約，與法人資料口徑一致。</p>
        <p>週變化比較前第 5 個交易日。近 1 年百分位描述歷史相對位置：第 80 百分位以上偏高，第 20 百分位以下偏低，其餘正常；未滿 1 年或資料不完整時不顯示。</p>
        <div className="taifex-position-links"><span>來源：臺灣期貨交易所</span>
          <a href="https://www.taifex.com.tw/cht/3/futDailyMarketReport" target="_blank" rel="noopener noreferrer">每日行情（另開分頁）</a>
          <a href="https://www.taifex.com.tw/cht/3/futContractsDate" target="_blank" rel="noopener noreferrer">三大法人資料（另開分頁）</a>
        </div>
      </footer>
    </section>
  );
}
