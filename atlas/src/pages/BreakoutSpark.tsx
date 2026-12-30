import { useEffect, useRef, useState } from 'react';
import { loadSparkCloses } from './ScreenerSparkline';

const WIDTH = 96, HEIGHT = 36, PAD = 3;

/** The closes and the breakout price on one scale, so the gap that is left can be seen. */
export function breakoutSparkGeometry(closes: readonly number[], level: number) {
  const low = Math.min(...closes, level), high = Math.max(...closes, level);
  const x = (index: number) => Number((PAD + index / (closes.length - 1) * (WIDTH - PAD * 2)).toFixed(1));
  const y = (value: number) => Number((PAD + (1 - (value - low) / (high - low || 1)) * (HEIGHT - PAD * 2)).toFixed(1));
  return {
    line: closes.map((close, index) => `${index ? 'L' : 'M'}${x(index)} ${y(close)}`).join(''),
    level: y(level),
    last: { x: x(closes.length - 1), y: y(closes.at(-1)!) },
  };
}

export function BreakoutSpark({ symbol, level }: { symbol: string; level: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [closes, setCloses] = useState<number[] | null>(null);
  useEffect(() => {
    const target = ref.current;
    if (!target || typeof IntersectionObserver === 'undefined') return;
    const request = new AbortController();
    const observer = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer.disconnect();
      // The picture is optional: without a complete archive the row keeps its numbers.
      void loadSparkCloses(symbol, request.signal).then(value => { if (!request.signal.aborted) setCloses(value); }, () => {});
    }, { rootMargin: '240px 0px' });
    observer.observe(target);
    return () => { observer.disconnect(); request.abort(); };
  }, [symbol]);
  const picture = closes && breakoutSparkGeometry(closes, level);
  return <span ref={ref} className="near-spark" aria-hidden="true">
    {picture && <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} width="100%" height="100%">
      <line x1="0" x2={WIDTH} y1={picture.level} y2={picture.level} className="near-spark-level" />
      <path d={picture.line} className="near-spark-line" />
      <circle cx={picture.last.x} cy={picture.last.y} r="2.4" className="near-spark-last" />
    </svg>}
  </span>;
}
