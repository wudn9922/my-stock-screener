import { readFileSync } from 'node:fs';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { TimeChart } from '../src/ui/rates/TimeChart';

const props = {
  lines: [{ id: 'index', color: '#123456', points: [{ time: '2026-11-27', value: 100 }] }],
  format: (value: number) => String(value),
  ariaLabel: '測試圖表',
  zoom: true,
};

describe('TimeChart zoom readouts', () => {
  it('renders passive count and hover text without live status elements', () => {
    const html = renderToStaticMarkup(<TimeChart {...props} />);
    expect(html).toContain('aria-label="顯示資料點數"');
    expect(html).toContain('aria-label="十字線數值"');
    expect(html).not.toMatch(/<output\b|role="status"|aria-live=/);
  });
  it('leaves hover presentation to callers with onHover', () => {
    const html = renderToStaticMarkup(<TimeChart {...props} onHover={vi.fn()} />);
    expect(html).toContain('aria-label="顯示資料點數"');
    expect(html).not.toContain('aria-label="十字線數值"');
    expect(html).not.toMatch(/<output\b|role="status"|aria-live=/);
  });
});
describe('TimeChart price bands', () => {
  it('re-attaches bands after the chart is rebuilt for year labels or opt-in edge alignment', () => {
    const source = readFileSync(new URL('../src/ui/rates/TimeChart.tsx', import.meta.url), 'utf8');
    expect(source).toContain('}, [bands, zoom, fullYearTicks, firstTickDay, alignTimeAxisEdges]);');
  });
});
