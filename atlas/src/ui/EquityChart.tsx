import { useEffect, useRef } from 'react';
import { createChart, LineSeries, ColorType, type UTCTimestamp } from 'lightweight-charts';
import type { StrategyResult } from '../strategy/types';
import { palette } from '../app/palette';
import { marketTimeFormatter, marketTimeOptions } from '../chart/MarketTimeLabels';
import type { MarketProfile } from '../market-data/MarketProfile';
import { keepRangeOnResize } from './keepRangeOnResize';

const money = new Intl.NumberFormat('zh-TW', { maximumFractionDigits: 2 });
export function EquityChart({ result, market }: { result: StrategyResult; market: MarketProfile }) {
  const host = useRef<HTMLDivElement>(null),
    legend = useRef<HTMLOutputElement>(null);
  useEffect(() => {
    if (!host.current || !result.hold) return;
    const { timeframe } = result.config;
    const timeOptions = marketTimeOptions(market, timeframe);
    const timeLabel = marketTimeFormatter(market, timeframe);
    const chart = createChart(host.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: palette.text },
      crosshair: {
        vertLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
        horzLine: { color: palette.crosshair, labelBackgroundColor: palette.label },
      },
      grid: { vertLines: { visible: false }, horzLines: { color: '#879ab322' } },
      timeScale: { ...timeOptions.timeScale, minBarSpacing: 0.01 },
      localization: { ...timeOptions.localization, timeFormatter: timeLabel },
    });
    const initial = result.assumptions.initialCapital;
    const start = result.equity[0].time - 1;
    const points = [result.equity, result.hold.equity].map((line, i) => {
      const data = [
        { time: start as UTCTimestamp, value: initial },
        ...line.map((p) => ({ time: p.time as UTCTimestamp, value: p.equity })),
      ];
      chart
        .addSeries(LineSeries, {
          color: i ? palette.warn : palette.accent,
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        })
        .setData(data);
      return data;
    });
    function show(index: number) {
      const a = points[0][index],
        b = points[1][index];
      if (legend.current && a && b)
        legend.current.textContent =
          (index ? timeLabel(a.time) : '期初') +
          ' · 策略 ' +
          money.format(a.value) +
          ' · 持有 ' +
          money.format(b.value);
    }
    show(result.equity.length);
    chart.subscribeClick((e) => {
      if (e.logical != null) show(Math.round(e.logical));
    });
    // Pressing and holding (or hovering) reads that day; without a cursor it is the last one again.
    chart.subscribeCrosshairMove((e) => {
      const reading = !!e.point && e.logical != null;
      show(reading ? Math.max(0, Math.min(result.equity.length, Math.round(e.logical!))) : result.equity.length);
    });
    const view = keepRangeOnResize(chart);
    view.show(() => chart.timeScale().fitContent());
    return () => {
      view.stop();
      chart.remove();
    };
  }, [result, market]);
  return (
    <section>
      <h3>資金曲線</h3>
      <span style={{ color: palette.accent }}>━ 策略</span> <span style={{ color: palette.warn }}>━ 買進持有</span>
      <div ref={host} role="img" aria-label="策略與買進持有資金曲線" style={{ height: 160 }} />
      <output ref={legend} className="small" aria-live="off" />
    </section>
  );
}
