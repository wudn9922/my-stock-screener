import { useEffect, useState } from 'react';
import { loadMonthlyRevenue, type MonthlyRevenueFile } from '../report/monthlyRevenue';

export function useMonthlyRevenue(wanted: boolean, attempt = 0): MonthlyRevenueFile | null | undefined {
  const [loaded, setLoaded] = useState<{ attempt: number; file: MonthlyRevenueFile | null }>();
  useEffect(() => {
    if (!wanted) return;
    let active = true;
    void loadMonthlyRevenue().then(value => { if (active) setLoaded({ attempt, file: value }); });
    return () => { active = false; };
  }, [wanted, attempt]);
  return wanted && loaded?.attempt === attempt ? loaded.file : undefined;
}
