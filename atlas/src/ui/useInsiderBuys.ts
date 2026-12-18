import { useEffect, useState } from 'react';
import { loadInsiderBuys, type InsiderBuys } from '../report/insiderBuys';

export function useInsiderBuys(enabled: boolean, attempt: number) {
  const [result, setResult] = useState<{ attempt: number; file: InsiderBuys | null }>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void loadInsiderBuys(attempt > 0).then(file => { if (active) setResult({ attempt, file }); });
    return () => { active = false; };
  }, [enabled, attempt]);
  return enabled && result?.attempt === attempt ? result.file : undefined;
}
