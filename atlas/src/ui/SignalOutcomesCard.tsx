import { HelpDisclosure } from './HelpDisclosure';
import { useEffect, useState } from 'react';
import { fetchSignalOutcomes, type SignalOutcomes } from '../report/signalOutcomes';
import type { UniverseMarketKey } from '../report/universe';
import './breakouts.css';
import './signal-outcomes.css';
import { coverageCaption, signalSampleSufficient, formatSignalPercent, sharedZeroPending } from './signalOutcomesDisplay';

const TYPES = ['ambush-v2', 'ambush-v1', 'daily-scan-v1', 'daily-scan-v2', 'us-hot-v1'] as const;
const NAMES = { 'ambush-v2': '全市場潛伏 v2（流動性門檻）', 'ambush-v1': '全市場潛伏 v1（歷史條件）', 'daily-scan-v1': '每日公開掃描清單', 'daily-scan-v2': '標普 500 成分股潛伏（新規則）', 'us-hot-v1': '美股熱門 20 檔' };
const COMPARISON_NAMES = { 'ambush-v2': '潛伏 v2', 'ambush-v1': '潛伏 v1', 'daily-scan-v1': '每日掃描', 'daily-scan-v2': '美股潛伏新規則', 'us-hot-v1': '美股熱門' };
const HORIZONS = ['1', '5', '20'] as const;
const MONTHS = ['1', '3', '6'] as const;

const PENDING_REASONS: Readonly<Record<string, string>> = {
  archiveAdjustmentBlocked: '封存調整待確認',
  'nonpositive-or-nonfinite-price': '價格異常',
  'alpaca:no-bar': '來源未提供 K 棒',
};

function pendingDetails({ reasons, symbols }: { reasons: Record<string, number>; symbols: string[] }) {
  const entries = Object.entries(reasons).filter(([, n]) => n > 0);
  // Each reason counts distinct stocks; the same stock can have multiple reasons.
  const counts = entries.map(([code, n]) => `${PENDING_REASONS[code] ?? code} ${n} 檔`);
  const total = entries.length === 1 ? entries[0]![1] : null;
  const suffix = total !== null && total > symbols.length ? ` 等 ${total} 檔`
    : total === null && symbols.length === 30 ? '，僅列前 30 檔' : '';
  return (counts.length ? `：${counts.join('、')}` : '') +
    (symbols.length ? `（${symbols.join('、')}${suffix}）` : '');
}

export function SignalOutcomesCard({ market }: { market: UniverseMarketKey }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<SignalOutcomes | null>(null);
  const [error, setError] = useState('');
  const [months, setMonths] = useState<(typeof MONTHS)[number]>('1');
  useEffect(() => {
    if (!open) return;
    const abort = new AbortController();
    void fetchSignalOutcomes(abort.signal).then(value => {
      if (!abort.signal.aborted) { setData(value); setError(''); }
    }).catch((reason: unknown) => {
      if (!abort.signal.aborted) setError(reason instanceof Error ? reason.message : '訊號統計暫時無法取得。');
    });
    return () => abort.abort();
  }, [open]);
  const entry = data?.markets[market];
  const visibleTypes = TYPES.filter(kind => (kind !== 'daily-scan-v2' && kind !== 'us-hot-v1') || Boolean(entry?.signals[kind]));
  const zeroPendingShared = sharedZeroPending(visibleTypes.map(kind => entry?.signals[kind]?.windows[months].pendingVerification?.count));
  return <details className="card breakout-card signal-outcomes" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>訊號事後表現</summary>
    <div className="bo-body">
      <p className="bo-note">全市場訊號，與你目前的篩選條件無關；報酬不含股息及交易成本。</p>
      {error ? <p role="status">{error}</p> : !data ? <p role="status">載入中…</p> : !entry ? <p role="status">此市場尚未開始累積。</p> : <>
        <p className="bo-note">行情觀察至 {entry.observedThrough} · 訊號窗口基準 {entry.asOf} · 大盤：{market === 'TW' ? '加權指數' : 'S&P 500 價格指數（^GSPC），全市場相對強弱則以 SPY（ETF）為基準'}</p>
        {!!entry.missingDailyScanDates?.length && <p className="bo-note">
          {market === 'TW' ? '台股' : '美股'}每日掃描缺漏日期：{entry.missingDailyScanDates.join('、')}
        </p>}
        <div className="signal-window" role="group" aria-label="訊號期間">
          {MONTHS.map(m => <button key={m} type="button" aria-pressed={months === m} onClick={() => setMonths(m)}>近 {m} 月</button>)}
        </div>
        <table className="signal-comparison">
          <caption>近 {months} 月 · 訊號與同期大盤平均報酬</caption>
          <thead><tr>
            <th scope="col">群組</th><th scope="col">天期</th><th scope="col">成熟筆數</th>
            <th scope="col">訊號</th><th scope="col">同期大盤</th>
          </tr></thead>
          <tbody>
            {HORIZONS.flatMap(n => visibleTypes.map(kind => {
              // Each group has its own benchmark, paired by signal date and horizon.
              const h = entry.signals[kind]?.windows[months].horizons[n];
              const sufficient = signalSampleSufficient(h, data.minSample);
              return <tr key={kind + n}>
                <th scope="row">{COMPARISON_NAMES[kind]}</th>
                <td>T+{n}</td><td>{h?.mature.toLocaleString('zh-TW') ?? '—'}{h && !sufficient && <small className="signal-sample-status">樣本不足</small>}</td>
                <td>{formatSignalPercent(sufficient ? h?.mean : null)}</td>
                <td>{formatSignalPercent(sufficient ? h?.benchmarkMean : null)}</td>
              </tr>;
            }))}
          </tbody>
        </table>
        {zeroPendingShared && <p className="bo-note" role="note">近 {months} 月沒有待查證訊號的群組：{visibleTypes.filter(kind => entry.signals[kind]?.windows[months].pendingVerification?.count === 0).map(kind => COMPARISON_NAMES[kind]).join('、')}。</p>}
        {entry.signals['daily-scan-v2'] && <p className="bo-note">美股潛伏自 {entry.signals['daily-scan-v2'].startDate} 起改用新規則；新舊訊號分開計算。</p>}
        {visibleTypes.map(kind => {
          const signal = entry.signals[kind];
          if (!signal) return <p key={kind} className="bo-note">{NAMES[kind]}：尚無可確認的訊號日期。</p>;
          const result = signal.windows[months];
          const pending = result.pendingVerification ?? signal.pendingVerification;
          const legacyScope = !result.pendingVerification && months !== '6';
          return <section key={kind} className="signal-cohort" aria-label={NAMES[kind]}>
            <h3>{NAMES[kind]}</h3>
            <p className="bo-note">{coverageCaption(Number(months), entry.asOf, signal, result.coverage)}</p>
            {kind === 'ambush-v1' && <p className="bo-note">來自同日全市場行情快照，不是每日公開掃描的入選名單。</p>}
            <p className="bo-ratio"><strong>{result.samples.toLocaleString()}</strong> 筆訊號</p>
            {pending && !(zeroPendingShared && !pending.count && !legacyScope && result.pendingVerification) && <p className="bo-note" role="note" aria-label={legacyScope ? '近 6 月待查證訊號（舊版資料）' : `近 ${months} 月待查證訊號`}>
              {legacyScope ? `舊版資料未分列近 ${months} 月；近 6 月` : `近 ${months} 月`}
              {pending.count ? `有 ${pending.count.toLocaleString()} 筆訊號待查證，暫不計入${pendingDetails(pending)}` : '沒有待查證訊號'}。
            </p>}
            {!!result.unverifiable?.count && <p className="bo-note" role="note">
              封存逾期且比對未通過：{result.unverifiable.reasons.archiveAdjustmentBlocked} 檔、
              {result.unverifiable.count.toLocaleString()} 筆訊號無法驗證，不計入績效。封存恢復後重算。
            </p>}
            {!!result.unavailable && <p className="bo-note">另有 {result.unavailable.toLocaleString()} 筆因停牌、零成交或缺少 K 線而未計入。</p>}
            {HORIZONS.map(n => {
              const h = result.horizons[n];
              const insufficient = !signalSampleSufficient(h, data.minSample);
              return <div key={n} className="bo-row signal-horizon" aria-label={`T+${n}`}>
                <div className="bo-row-head"><b>T+{n}</b><b className="bo-win">{insufficient ? '—' : formatSignalPercent(h.winRate)}<small>{insufficient ? '樣本不足' : '勝率'}</small></b></div>
                <p className="bo-note">成熟 {h.mature.toLocaleString()} · 尚未成熟 {h.pending.toLocaleString()}</p>
                <dl className="bo-metrics">
                  <div><dt>平均報酬</dt><dd>{formatSignalPercent(insufficient ? null : h.mean)}</dd></div>
                  <div><dt>中位數報酬</dt><dd>{formatSignalPercent(insufficient ? null : h.median)}</dd></div>
                  <div><dt>同期大盤平均</dt><dd>{formatSignalPercent(insufficient ? null : h.benchmarkMean)}</dd></div>
                </dl>
              </div>;
            })}
            <dl className="bo-metrics">
              <div><dt>20 日內平均最大漲幅</dt><dd>{formatSignalPercent(signalSampleSufficient(result.horizons['20'], data.minSample) ? result.mfe : null)}</dd></div>
              <div><dt>20 日內平均最大跌幅</dt><dd>{formatSignalPercent(signalSampleSufficient(result.horizons['20'], data.minSample) ? result.mae : null)}</dd></div>
            </dl>
          </section>;
        })}
        <HelpDisclosure label="計算說明">每檔每交易日各算一筆；以訊號日收盤至後續收盤的分割調整價格計算。各天期獨立成熟；未到指定交易日不計勝率。大盤按相同訊號日期與天期配對平均。成熟不足 {data.minSample} 筆不顯示勝率與報酬；未記錄日期不視為零訊號。</HelpDisclosure>
      </>}
    </div>
  </details>;
}
