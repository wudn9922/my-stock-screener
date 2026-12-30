import { useEffect, useRef, useState } from 'react';
import { klineArchive } from '../market-data/KlineArchive';
import { toneClass } from '../ui/format';
import { sparkGeometry } from './themesView';

const SESSIONS = 60;
const WIDTH = 78, HEIGHT = 36;

/** The archive's last 60 closes, or null when there is no complete history. */
export async function loadSparkCloses(symbol: string, signal: AbortSignal): Promise<number[] | null> {
  // A bounded window crosses New Year but never asks for the whole listing history.
  // Unlike full charts, a missing archive must not fall back to a quote provider.
  const to = Math.floor(Date.now() / 1000);
  const data = await klineArchive().getDaily(symbol, { from: to - 180 * 86400, to }, signal);
  if (!data || data.archive?.incomplete) return null;
  const closes = data.bars.slice(-SESSIONS).map(bar => bar.close);
  return closes.length < 2 ? null : closes;
}

export async function loadScreenerSpark(symbol: string, signal: AbortSignal) {
  const closes = await loadSparkCloses(symbol, signal);
  if (!closes) return null;
  const change = closes.at(-1)! - closes[0]!;
  const stroke = change > 0 ? 'var(--up)' : change < 0 ? 'var(--down)' : 'var(--text-2)';
  const { line } = sparkGeometry(closes, WIDTH, HEIGHT);
  return { symbol, line, stroke, sessions: closes.length };
}

/** A zero daily change is known (neutral); only an unavailable change falls back to the archive trend. */
export function screenerSparkStroke(changePct: number | null | undefined, archiveStroke: string) {
  if (changePct == null || !Number.isFinite(changePct)) return archiveStroke;
  const tone = toneClass(changePct);
  return tone === 'flat' ? 'var(--text-2)' : `var(--${tone})`;
}

export function ScreenerSparkline({ symbol, changePct }: { symbol: string; changePct?: number | null }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [spark, setSpark] = useState<Awaited<ReturnType<typeof loadScreenerSpark>>>(null);
  useEffect(() => {
    const target = ref.current;
    if (!target || typeof IntersectionObserver === 'undefined') return;
    const request = new AbortController();
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      void loadScreenerSpark(symbol, request.signal).then(result => {
        if (!request.signal.aborted) setSpark(result);
      }).catch(() => {
        // The preview is optional. Never replace an unavailable history with live quotes.
        if (!request.signal.aborted) setSpark(null);
      });
    }, { rootMargin: '160px 0px' });
    observer.observe(target);
    return () => { observer.disconnect(); request.abort(); };
  }, [symbol]);
  return (
    <span ref={ref} className="screener-sparkline">
      {spark?.symbol === symbol && (
        <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} width="100%" height="100%"
          role="img" aria-label={`封存近 ${spark.sessions} 個交易日收盤走勢`}>
          <path d={spark.line} stroke={screenerSparkStroke(changePct, spark.stroke)} strokeWidth="1.6" strokeLinejoin="round" fill="none" />
        </svg>
      )}
    </span>
  );
}
