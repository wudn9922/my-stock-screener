import { useEffect, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import type { PageProps } from './pageProps';
import { loadRates, loadRatesHistory, type CachedResult, type Rates } from '../report/rates';
import { PageState } from '../ui/PageState';
import { KeyNumbers } from '../ui/rates/KeyNumbers';
import { YieldBandCard } from '../ui/rates/YieldBandCard';
import { SpreadCard } from '../ui/rates/SpreadCard';
import { ScenarioCard } from '../ui/rates/ScenarioCard';
import { EtfCompareCard } from '../ui/rates/EtfCompareCard';
import { slashDate, taipeiSnapshotTime, type HistoryState } from '../ui/rates/shared';
import '../ui/rates.css';

export type RatesViewProps = Pick<PageProps, 'navigate' | 'openChart'>;

/** Calendar days after which the summary counts as out of date (weekends and holidays included). */
const STALE_DAYS = 6;

function daysSince(date: string | null, now = Date.now()): number | null {
  if (!date) return null;
  const time = Date.parse(`${date}T00:00:00Z`);
  return Number.isNaN(time) ? null : Math.floor((now - time) / 86400000);
}

/**
 * 美債與利率研究 (world page → rates view). Loads rates.json, then rates-history.json in parallel;
 * it never depends on the daily report, so it renders outside ReportGate.
 */
export default function RatesView({ openChart }: RatesViewProps) {
  const [rates, setRates] = useState<CachedResult<Rates> | null>(null);
  const [history, setHistory] = useState<HistoryState>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);
  const [fedBound, setFedBound] = useState<'upper' | 'lower'>('upper');
  useEffect(() => {
    let live = true;
    const refresh = attempt > 0;
    setRates(null);
    setHistory({ status: 'loading' });
    void loadRates(refresh).then((result) => {
      if (live) setRates(result);
    });
    void loadRatesHistory(refresh).then((result) => {
      if (!live) return;
      setHistory(result.status === 'ok' ? { status: 'ok', data: result.data, stale: result.stale } : result);
    });
    return () => {
      live = false;
    };
  }, [attempt]);
  const retry = () => setAttempt((value) => value + 1);

  if (!rates) return <PageState kind="loading" title="載入美債利率資料…" />;
  if (rates.status === 'missing')
    return <PageState kind="empty" title="資料尚未產生" message="美債與利率資料還沒有產生，每日排程執行後就會出現。" onRetry={retry} />;
  if (rates.status !== 'ok') return <PageState kind="error" title="美債利率資料暫時無法顯示" message={rates.message} onRetry={retry} />;

  const data = rates.data;
  const snapshotTime = data.generatedAt ? Date.parse(data.generatedAt) : NaN;
  const age = daysSince(data.asOf);
  const outdated = age !== null && age > STALE_DAYS;
  // Older published JSON may still describe the previous midpoint or use bp.
  const visibleNotes = data.notes.map((note) => {
    if (note.includes('利差單位 bp') || note.includes('10Y−Fed＝'))
      return '利差畫面以百分點顯示：10Y−Fed 預設為 10 年殖利率減 Fed 目標區間上限，可切換下限；10Y−3M 為 10 年殖利率減 3 個月殖利率。';
    return note.replace('10Y−Fed 使用政策目標區間中點', '10Y−Fed 預設使用政策目標區間上限')
      .replace(/(\d+(?:\.\d+)?)\s*bp/g, (_, amount: string) => `${(Number(amount) / 100).toFixed(2)}%`)
      .replace(/\bbp\b/g, '百分點');
  });
  return (
    <div className="rates-view">
      <p className="rates-meta">
        美國 10 年期殖利率觀測日 {slashDate(data.asOf)}
        {data.generatedAt && Number.isFinite(snapshotTime) && <> · Atlas 快照 <time dateTime={data.generatedAt}>{taipeiSnapshotTime.format(snapshotTime)}</time>（台北時間）</>}
        {data.sources.etfAsOf && data.sources.etfAsOf !== data.asOf && <> · ETF 資料日 {slashDate(data.sources.etfAsOf)}</>}
      </p>
      <p className="rates-meta">
        <a href="https://www.federalreserve.gov/releases/h15/current/" target="_blank" rel="noreferrer">聯準會 H.15</a> 於美國營業日美東 16:15 發布。Atlas 隨日報讀取 <a href="https://fred.stlouisfed.org/series/DGS10" target="_blank" rel="noreferrer">FRED 10 年期利率</a>，不是即時報價。
      </p>
      {(rates.stale || outdated || data.missing.length > 0) && (
        <div className="rates-alert" role="status">
          <AlertTriangle size={15} aria-hidden="true" />
          <span>
            {rates.stale && <>重新載入失敗，顯示上次成功取得的資料（{rates.message}）。</>}
            {outdated && <>10 年期殖利率觀測日距今已 {age} 天。</>}
            {data.missing.length > 0 && <>以下序列本次未能更新、沿用舊值：{data.missing.join('、')}。</>}
          </span>
        </div>
      )}
      <KeyNumbers rates={data} history={history} fedBound={fedBound} />
      <div className="rates-grid">
        <YieldBandCard country="US" policy={data.policy?.upper ?? null} date={data.asOf}
          value={data.curves.nominal.find(curve => curve.key === 'now')?.values[data.tenors.indexOf('10Y')] ?? null} />
        <SpreadCard rates={data} history={history} fedBound={fedBound} onFedBoundChange={setFedBound} />
        {data.etfs.length > 0 && <ScenarioCard etfs={data.etfs} />}
        {data.etfs.length > 0 && <EtfCompareCard etfs={data.etfs} openChart={openChart} />}
      </div>
      <footer className="rates-sources">
        <details className="rates-disclosure">
          <summary>資料來源與備註</summary>
          <div className="rates-disclosure-body">
        <p>
          來源：{data.sources.rates ?? 'FRED'}（美國聯準會 H.15 資料）{data.sources.etf ? `；${data.sources.etf}` : ''}。
        </p>
        {visibleNotes.length > 0 && (
          <ul>
            {visibleNotes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
          </div>
        </details>
      </footer>
    </div>
  );
}
