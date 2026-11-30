import { useEffect, useState } from 'react';
import { loadMonthlyRevenue, type MonthlyRevenueFile } from '../report/monthlyRevenue';

export function useMonthlyRevenue(wanted: boolean): MonthlyRevenueFile | null | undefined {
  const [file, setFile] = useState<MonthlyRevenueFile | null>();
  useEffect(() => {
    if (!wanted) return;
    let active = true;
    void loadMonthlyRevenue().then(value => { if (active) setFile(value); });
    return () => { active = false; };
  }, [wanted]);
  return wanted ? file : undefined;
}
