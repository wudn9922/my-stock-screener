import { useEffect, useState } from 'react';
import { loadMonthlyRevenue, loadStockMonthlyRevenue, type MonthlyRevenueFile } from '../report/monthlyRevenue';

/** `symbol` limits the result to what one stock's page needs; full-market lists omit it. */
export function useMonthlyRevenue(wanted: boolean, attempt = 0, symbol?: string): MonthlyRevenueFile | null | undefined {
  const [loaded, setLoaded] = useState<{ attempt: number; file: MonthlyRevenueFile | null }>();
  useEffect(() => {
    if (!wanted) return;
    let active = true;
    void (symbol ? loadStockMonthlyRevenue(symbol) : loadMonthlyRevenue()).then(value => { if (active) setLoaded({ attempt, file: value }); });
    return () => { active = false; };
  }, [wanted, attempt, symbol]);
  return wanted && loaded?.attempt === attempt ? loaded.file : undefined;
}
