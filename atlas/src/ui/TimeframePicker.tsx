import { useLayoutEffect, useRef, useState } from 'react';
import { timeframes, type Timeframe } from '../market-data/Timeframes';

const primaryTimeframes: readonly Timeframe[] = ['1D', '1W', '1M'];

/** Keep public day/week/month controls visible while shorter intervals scroll independently. */
export function TimeframePicker({ value, available, supported, onChange }: {
  value: Timeframe;
  available: readonly Timeframe[];
  supported: readonly Timeframe[];
  onChange: (timeframe: Timeframe) => void;
}) {
  const stripRef = useRef<HTMLDivElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = useState(false);
  const options = timeframes.filter(timeframe => available.includes(timeframe));
  const optionsKey = options.join(',');
  const centerActive = () => {
    const strip = stripRef.current;
    const button = strip?.querySelector<HTMLButtonElement>('button[aria-pressed="true"]');
    if (!strip || !button) return;
    const a = strip.getBoundingClientRect(), b = button.getBoundingClientRect();
    strip.scrollLeft += b.left - a.left + (b.width - a.width) / 2;
  };
  useLayoutEffect(() => {
    const strip = stripRef.current, wrap = wrapRef.current;
    if (!strip || !wrap) return;
    const measure = () => {
      // Measure against the whole wrapper so the hint itself cannot keep overflow alive after a resize.
      setOverflow(wrap.clientWidth > 0 && strip.scrollWidth > wrap.clientWidth + 1);
      centerActive();
    };
    const observer = new ResizeObserver(measure);
    observer.observe(wrap);
    observer.observe(strip);
    for (const button of strip.children) observer.observe(button);
    measure();
    return () => observer.disconnect();
  }, [optionsKey]);
  useLayoutEffect(centerActive, [value, optionsKey]);

  const button = (timeframe: Timeframe) => <button
    key={timeframe}
    type="button"
    disabled={!supported.includes(timeframe)}
    title={!supported.includes(timeframe) ? '此資料來源不支援' : undefined}
    className={value === timeframe ? 'active' : ''}
    aria-label={`週期 ${timeframe}`}
    aria-pressed={value === timeframe}
    onClick={() => onChange(timeframe)}
  >{timeframe}</button>;
  const intraday = options.filter(timeframe => !primaryTimeframes.includes(timeframe));
  return <div className="timeframe-buttons" role="group" aria-label="K 線週期">
    {intraday.length > 0 && <div className="timeframe-intraday-wrap" ref={wrapRef}>
      <div className="timeframe-intraday" ref={stripRef} tabIndex={overflow ? 0 : undefined}
        role="group" aria-label={overflow ? '分 K 與小時 K 週期，可左右滑動' : '分 K 與小時 K 週期'}>
        {intraday.map(button)}
      </div>
      {overflow && <span className="timeframe-scroll-hint" title="左右滑動查看更多週期" aria-hidden="true">↔</span>}
    </div>}
    <div className="timeframe-primary">
      {options.filter(timeframe => primaryTimeframes.includes(timeframe)).map(button)}
    </div>
  </div>;
}
