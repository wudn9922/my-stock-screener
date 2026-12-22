import { afterEach, describe, expect, it, vi } from 'vitest';
import { ChartEngine } from '../src/chart/ChartEngine';
import { inspectionCorner, inspectionDate, inspectionVolume, renderInspectionHeader } from '../src/chart/InspectionReadout';

afterEach(() => vi.unstubAllGlobals());
describe('inspection readout', () => {
  it('only shortens same-year dates, retaining the market date and intraday clock', () => {
    expect(inspectionDate('2026/09/08', '2026')).toBe('09/08');
    expect(inspectionDate('2025-09-08 日K','2026')).toBe('2025/09/08 日K');
    expect(inspectionDate('2026/12/11 13:25','2026')).toBe('12/11 13:25');
  });
  it('abbreviates shares and lots after (not before) lot conversion without changing source units', () => {
    expect(inspectionVolume(29_398_000,'AMZN',false)).toBe('2,940萬股');
    expect(inspectionVolume(19_826_000,'2330.TW',false)).toBe('1.98萬張');
    expect(inspectionVolume(234_000_000,'AMZN',true)).toBe('2.34億股');
    expect(inspectionVolume(9_555_000,'2330.TW',false)).toBe('9,555 張');
    expect(inspectionVolume(876,'2330.TW',false)).toBe('876 股');
    expect(inspectionVolume(82_881_111,'^TWII',false)).toBe('82,881,111 單位');
    expect(inspectionVolume(991_841_000,'^TWOII',false)).toBe('991,841 張');
  });
  it('avoids the full high/low wick and does not move for unrelated bars', () => {
    const wick = { x: 55, halfBar: 3, top: 18, bottom: 55 };
    expect(inspectionCorner(317,305,285,30,wick)).toEqual({x:3,y:272});
    expect(inspectionCorner(317,305,285,30,{...wick,top:80,bottom:84})).toEqual({x:3,y:3});
    expect(inspectionCorner(317,305,150,30,{...wick,top:8,bottom:303})).toEqual({x:164,y:3});
  });
  it('measures mounted pane gutters while native axis widgets change asynchronously', () => {
    const style = new Map([['--chart-inspect-left', '0px'], ['--chart-inspect-right', '62px']]);
    const priceScale = vi.fn(() => ({ width: () => { throw new Error('Value is null'); } }));
    const mounted = { tagName: 'TR', cells: [{ offsetWidth: 0 }, { offsetWidth: 0 }, { offsetWidth: 0 }] };
    const getHTMLElement = vi.fn(() => null as typeof mounted | null);
    const engine = Object.assign(Object.create(ChartEngine.prototype), {
      host: { parentElement: { classList: { contains: () => true },
        style: { getPropertyValue: style.get.bind(style), setProperty: style.set.bind(style) } } },
      chart: { panes: () => [{ getHTMLElement }], priceScale },
    });
    engine.syncInspectionBounds();
    getHTMLElement.mockReturnValue(mounted);
    engine.syncInspectionBounds();
    expect([...style.values()]).toEqual(['0px', '62px']); // keep last paint during the pending reflow
    mounted.cells[0]!.offsetWidth = 55;
    mounted.cells[1]!.offsetWidth = 329;
    mounted.cells[2]!.offsetWidth = 66;
    engine.syncInspectionBounds();
    expect([...style.values()]).toEqual(['55px', '66px']);
    expect(priceScale).not.toHaveBeenCalled();
  });
  it('reuses stable price/change rows, wraps only between whole value tokens and never parses markup', () => {
    // Vitest is intentionally run in Node across Atlas. Keep a strict DOM adapter
    // for the small set of operations this renderer needs: accidentally using
    // innerHTML or allocating new rows each frame must fail this test.
    class TextElement {
      className = ''; title = ''; own = '';
      children: TextElement[] = [];
      constructor(readonly tagName: string) {}
      get textContent(): string { return this.children.length ? this.children.map(n => n.textContent).join('') : this.own; }
      set textContent(value: string) { this.children = []; this.own = value; }
      removeAttribute(name: string) { if (name === 'title') this.title = ''; }
      get firstElementChild(): TextElement | null { return this.children.find(n => n.tagName !== '#text') ?? null; }
      querySelector(selector: string): TextElement | null {
        for (const n of this.children) {
          if (selector[0] === '.' ? n.className === selector.slice(1) : n.tagName === selector) return n;
          const deep = n.querySelector(selector); if (deep) return deep;
        }
        return null;
      }
      replaceChildren(...nodes: TextElement[]) { this.children = nodes; }
      set innerHTML(_html: string) { throw Error('Provider strings must be assigned as text'); }
    }
    vi.stubGlobal('document', {
      createElement: (name: string) => new TextElement(name),
      createTextNode: (text: string) => Object.assign(new TextElement('#text'), { textContent: text }),
    });
    const header = document.createElement('div');
    renderInspectionHeader(header,'09/08',['O 92.00','H 93.00','L 91.00','C 92.50'],'+0.50 (+0.54%)','','2026/09/08');
    const row = header.firstElementChild as unknown as TextElement;
    expect(row.textContent).toBe('09/08 · O 92.00   H 93.00   L 91.00   C 92.50');
    // Each "label value" pair is one no-wrap token; the browser may only break between them.
    expect(row.children.filter(n => n.tagName !== '#text').map(n => [n.className, n.textContent])).toEqual([
      ['inspection-token','09/08 ·'], ['inspection-token','O 92.00'], ['inspection-token','H 93.00'],
      ['inspection-token','L 91.00'], ['inspection-token','C 92.50']]);
    renderInspectionHeader(header,'09/09',['O <tag>'],'0.00 (0.00%)','來源異常','2026/09/09 · 來源異常');
    expect(header.firstElementChild).toBe(row);
    expect(row?.textContent).toBe('09/09 · O <tag>');
    expect(header.querySelector('tag')).toBeNull();
    expect(header.title).toContain('2026/09/09 · 來源異常');
  });
});
