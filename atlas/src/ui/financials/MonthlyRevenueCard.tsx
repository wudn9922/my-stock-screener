import { useState } from 'react';
import { offsetMonth, monthlyRevenueCoverageNotice, latestMonthlyRevenueReport } from '../../report/monthlyRevenue';
import { useMonthlyRevenue } from '../useMonthlyRevenue';
import { BarChart } from './BarChart';

export function MonthlyRevenueCard({ symbol }: { symbol: string }) {
  const file = useMonthlyRevenue(true);
  const [selected, setSelected] = useState<number | null>(null);
  const item = file?.items[symbol];
  const notice = monthlyRevenueCoverageNotice(file);
  if (!file || (!item && !notice)) return null;
  const months = Array.from({ length: 24 }, (_, i) => offsetMonth(file.asOf, i - 23));
  const rows = months.map(month => item?.rows.find(row => row.month === month));
  const values = rows.map(row => row ? row.revenue / 1e8 : null);
  const yoy = rows.map(row => row?.yoy ?? null);
  const format = (value: number | null | undefined) => value == null ? '—' : value.toLocaleString('zh-TW', { maximumFractionDigits: 2 });
  const active = selected ?? 23;
  const selectedRow = rows[active];
  const lastReported = item?.asOf ?? latestMonthlyRevenueReport(item?.rows ?? []);
  return <section className="card" aria-label="台股月營收">
    <h2>月營收（億元）</h2>
    {notice && <p>{notice}</p>}
    <p>{months[active]}：{format(values[active])} 億元 · 月增 {format(selectedRow?.mom)}% · 年增 {format(yoy[active])}%</p>
    <p>{selectedRow?.reported ? `${months[active]} 已公布${selectedRow.source === 'MOPS' ? '（公開資訊觀測站）' : ''}`
      : `${months[active]} 尚未取得公司公告${selectedRow ? '（只有比較值）' : ''}${lastReported ? `，最近公告月份 ${lastReported}` : ''}`}</p>
    <p>近三月累計年增：{format(item?.yoy3)}%</p>
    <BarChart title="月營收與年增率" values={values} texts={values.map(value => value === null ? null : format(value))}
      axis={months.map(month => ({ main: month.slice(5), sub: month.endsWith('-01') ? month.slice(0, 4) : undefined, startSub: month.slice(0, 4) }))}
      ariaLabels={months.map((month, i) => `${month} 營收 ${format(values[i])} 億元，年增 ${format(yoy[i])}%`)}
      labelMode="extremes" selected={active} onSelect={setSelected} overlay={{ values: yoy, label: '年增率' }}
      initialVisibleCount={12} periodLabels={months} periodUnit="月" />
    <p>來源：公開資訊觀測站／TWSE／TPEx 官方月營收。未取得月份留空，歷史逐月累積。</p>
  </section>;
}
