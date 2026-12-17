import { useRef, useState, useSyncExternalStore } from 'react';
import { dataHealth, healthAge, type HealthEntry } from '../report/dataHealth';
import type { ReportState } from '../report/useReport';
import { loadUniverse } from '../report/universe';
import { loadThemes } from '../report/themes';
import { formatDateTime } from './format';
import './research.css';

export function DataHealthPanel({ report }: { report: ReportState }) {
  const recorded = useSyncExternalStore(dataHealth.subscribe, dataHealth.getSnapshot);
  const [checking, setChecking] = useState(false);
  const started = useRef(false);
  const reportEntry: HealthEntry =
    report.status === 'ok'
      ? {
          id: 'report',
          label: '每日報告',
          status: 'ok',
          date: report.report.generatedAt ?? report.report.reportDate,
          source: '每日量化報告',
          detail: `${report.report.groups.length} 個群組`,
        }
      : { id: 'report', label: '每日報告', status: report.status, detail: report.status === 'loading' ? '載入中' : report.message };
  const check = async () => {
    started.current = true;
    setChecking(true);
    const jobs = [
      {
        id: 'universe',
        label: '全市場與技術指標',
        run: async (): Promise<HealthEntry> => {
          const result = await loadUniverse(true);
          return result.status === 'ok'
            ? {
                id: 'universe',
                label: '全市場與技術指標',
                status: 'ok',
                date: result.universe.generatedAt,
                source: '全市場資料',
                detail: Object.values(result.universe.markets)
                  .map((market) => `${market.market} ${market.items.length} 檔 · ${market.asOf ?? '日期不明'}`)
                  .join('；'),
              }
            : { id: 'universe', label: '全市場與技術指標', status: result.status, detail: result.message };
        },
      },
      ...(['us', 'tw'] as const).map((market) => ({
        id: `themes-${market}`,
        label: `${market === 'us' ? '美股' : '台股'}題材`,
        run: async (): Promise<HealthEntry> => {
          const result = await loadThemes(true, market);
          return result.status === 'ok'
            ? {
                id: `themes-${market}`,
                label: `${market === 'us' ? '美股' : '台股'}題材`,
                status: 'ok',
                date: result.data.generatedAt ?? result.data.asOf,
                source: `等權題材 · ${result.data.benchmark.label}`,
                detail: `${result.data.themes.length} 個題材 · 資料日 ${result.data.asOf ?? '未知'}`,
              }
            : { id: `themes-${market}`, label: `${market === 'us' ? '美股' : '台股'}題材`, status: result.status, detail: result.message };
        },
      })),
      ...(['TW', 'US'] as const).map((market) => ({
        id: `growth-${market}`,
        label: `${market === 'TW' ? '台股' : '美股'}成長指標`,
        run: async (): Promise<HealthEntry> => {
          const { growthItemCountForMarket, growthSourceStatus, loadMarketGrowth } = await import('../fundamentals/GrowthProvider');
          const result = await loadMarketGrowth(market, true);
          const status = growthSourceStatus();
          return {
            id: `growth-${market}`,
            label: `${market === 'TW' ? '台股' : '美股'}成長指標`,
            status: result ? (status.reportFailed ? 'error' : 'ok') : 'missing',
            date: result?.generatedAt,
            source: result?.source,
            detail: result
              ? `${status.reportFailed ? '本次來源讀取失敗，沿用仍可用的資料；' : ''}${market === 'US' && status.yahooFailed ? 'Yahoo 補充來源不可用；' : ''}${growthItemCountForMarket(result, market)} 檔；個別缺值與涵蓋期數仍以篩選面板為準`
              : '基本面資料不可用，不能據此判定股票不符合條件',
          };
        },
      })),
      {
        id: 'rates',
        label: '美債與利率',
        run: async (): Promise<HealthEntry> => {
          const { fetchRates } = await import('../report/rates');
          const result = await fetchRates();
          return result.status === 'ok'
            ? {
                id: 'rates',
                label: '美債與利率',
                status: 'ok',
                date: result.data.generatedAt ?? result.data.asOf,
                source: result.data.sources.rates,
                detail: result.data.missing.length ? `沿用舊值：${result.data.missing.join('、')}` : `資料日 ${result.data.asOf ?? '未知'}`,
              }
            : { id: 'rates', label: '美債與利率', status: result.status, detail: result.message };
        },
      },
    ];
    await Promise.allSettled(
      jobs.map(async (job) => {
        dataHealth.record({ id: job.id, label: job.label, status: 'loading' });
        try {
          dataHealth.record(await job.run());
        } catch {
          dataHealth.record({ id: job.id, label: job.label, status: 'error', detail: '讀取失敗，請重試' });
        }
      }),
    );
    setChecking(false);
  };
  return (
    <details
      className="data-health research-disclosure"
      onToggle={(event) => {
        if (event.currentTarget.open && !started.current) void check();
      }}
    >
      <summary>
        資料健康總覽 <span>更新時間・來源・缺漏狀態</span>
      </summary>
      <div className="research-disclosure-body">
        <button type="button" className="ghost-button" disabled={checking} onClick={() => void check()}>
          {checking ? '檢查中…' : '重新檢查'}
        </button>
        <ul className="health-entries">
          {[reportEntry, ...recorded].map(entry => <HealthEntryRow key={entry.id} entry={entry} />)}
        </ul>
        <p className="muted">
          「可讀取」不代表所有指標都完整。每日資料超過 4 個日曆日會提示舊資料；個股財報另外列出檔案產生時間與檔內最新期末，不依檔齡判斷是否漏了申報。
        </p>
      </div>
    </details>
  );
}

export function HealthEntryRow({ entry }: { entry: HealthEntry }) {
  const periods = entry.statementPeriods;
  const age = healthAge(entry.date);
  const state = entry.status !== 'ok'
    ? { loading: '檢查中', missing: '資料缺少', invalid: '格式異常', error: '讀取失敗' }[entry.status]
    : periods ? '財報檔可讀' : age === null ? '日期不明' : age > 4 ? `已 ${age} 天未更新` : '可讀取';
  const warning = entry.status !== 'ok' || (!periods && (age === null || age > 4));
  return <li>
    <div><b>{entry.label}</b><span className={warning ? 'health-warning' : ''}>{state}</span></div>
    <small>
      {periods ? `檔案產生時間：${entry.date ? formatDateTime(entry.date) : '未知'}`
        : entry.date ? formatDateTime(entry.date) : '更新時間未知'}
      {entry.source ? ` · ${entry.source}` : ''}
    </small>
    {periods && <p>檔內最新季報期末：{periods.quarter ?? '未收錄'}；年報期末：{periods.annual ?? '未收錄'}</p>}
    {entry.detail && <p>{entry.detail}</p>}
  </li>;
}
