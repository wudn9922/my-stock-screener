import { useState } from 'react';
import { offsetMonth, monthlyRevenueCoverageNotice } from '../../report/monthlyRevenue';
import { formatDateTime } from '../format';
import { useMonthlyRevenue } from '../useMonthlyRevenue';
import { BarChart } from './BarChart';

export function MonthlyRevenueCard({ symbol }: { symbol: string }) {
  const [attempt, setAttempt] = useState(0);
  const file = useMonthlyRevenue(true, attempt, symbol);
  const [selected, setSelected] = useState<number | null>(null);
  const item = file?.items[symbol];
  const notice = monthlyRevenueCoverageNotice(file);
  if (!item || !file) {
    const loading = file === undefined;
    return <section className="card fin-monthly-card" aria-label="台股月營收" data-reserve={loading || undefined} aria-busy={loading}>
      <h2>月營收（億元）</h2>
      <p role="status">{loading ? '載入月營收資料中…' : file ? '目前沒有這檔股票的月營收紀錄。' : '月營收資料暫時無法取得。'}{notice && ` ${notice}`}
        {file === null && <button type="button" onClick={() => setAttempt(n => n + 1)}>重試</button>}
      </p>
      {loading && <div className="fin-report-skeleton" aria-hidden="true" />}
    </section>;
  }
  const months = Array.from({ length: 24 }, (_, i) => offsetMonth(file.asOf, i - 23));
  const monthLabels = months.map(month => formatDateTime(month, false));
  const rows = months.map(month => item?.rows.find(row => row.month === month));
  const values = rows.map(row => row ? row.revenue / 1e8 : null);
  const yoy = rows.map(row => row?.yoy ?? null);
  const format = (value: number | null | undefined) => value == null ? '—' : value.toLocaleString('zh-TW', { maximumFractionDigits: 2 });
  const percent = (value: number | null | undefined) => value == null ? '—' : `${format(value)}%`;
  const active = selected ?? 23;
  return <section className="card fin-monthly-card" aria-label="台股月營收" data-reserve>
    <h2>月營收（億元）</h2>
    {notice && <p>{notice}</p>}
    <p>{monthLabels[active]}：{format(values[active])} 億元 · 月增 {percent(rows[active]?.mom)} · 年增 {percent(yoy[active])}</p>
    {rows[active]?.flags?.length ? <p>本月{rows[active]?.flags?.includes('negative-revenue') ? '營收為負' : '增幅超過 1,000%'}，不列入成長率篩選。</p> : null}
    <p>近三月累計年增：{percent(item.yoy3)}</p>
    <BarChart title="月營收與年增率" values={values} texts={values.map(value => value === null ? null : format(value))}
      axis={months.map(month => ({ main: month.slice(5), sub: month.endsWith('-01') ? month.slice(0, 4) : undefined, startSub: month.slice(0, 4) }))}
      ariaLabels={monthLabels.map((month, i) => `${month} 營收 ${format(values[i])} 億元，年增 ${percent(yoy[i])}`)}
      labelMode="extremes" selected={active} onSelect={setSelected} overlay={{ values: yoy, label: '年增率' }}
      initialVisibleCount={12} periodLabels={monthLabels} periodUnit="月" />
    <p className="fin-monthly-source">來源：TWSE／TPEx、公開資訊觀測站官方月營收。未取得月份留空。</p>
  </section>;
}
