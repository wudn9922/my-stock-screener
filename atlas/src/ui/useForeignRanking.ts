import { useEffect, useState } from 'react';
import { loadForeignRanking, type ForeignRankingFile } from '../report/foreignRanking';

/** Undefined while loading, null when the file is missing or unreadable. */
export function useForeignRanking(enabled: boolean, attempt: number) {
  const [result, setResult] = useState<{ attempt: number; file: ForeignRankingFile | null }>();
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void loadForeignRanking().then(loaded => { if (active) setResult({ attempt, file: loaded.status === 'ok' ? loaded.file : null }); });
    return () => { active = false; };
  }, [enabled, attempt]);
  return enabled && result?.attempt === attempt ? result.file : undefined;
}
