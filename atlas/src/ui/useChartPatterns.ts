import { useEffect, useState } from 'react';
import { loadChartPatterns, type ChartPatterns } from '../report/chartPatterns';

/** Undefined while loading, null when the file is unavailable. */
export function useChartPatterns(enabled: boolean, attempt: number) {
  const [result, setResult] = useState<{ attempt: number; file: ChartPatterns | null }>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void loadChartPatterns(attempt > 0).then(file => { if (active) setResult({ attempt, file }); });
    return () => { active = false; };
  }, [enabled, attempt]);
  return enabled && result?.attempt === attempt ? result.file : undefined;
}
