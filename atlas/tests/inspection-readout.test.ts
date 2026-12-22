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
  it('stays in its corner while a press moves along candles and only leaves one it would cover',()=>{
    const wick={x:55,halfBar:3,top:18,bottom:55}, low={...wick,top:120,bottom:180}, atBottom={x:3,y:272};
    expect(inspectionCorner(317,305,285,30,low)).toEqual({x:3,y:3});
    expect(inspectionCorner(317,305,285,30,low,atBottom)).toEqual(atBottom);
    // A taller box (one more wrapped row) is still the same corner.
    expect(inspectionCorner(317,305,285,45,low,atBottom)).toEqual({x:3,y:257});
    expect(inspectionCorner(317,305,285,30,{...wick,top:270,bottom:300},atBottom)).toEqual({x:3,y:3});
  });
  it('keeps the resting legend at the top left even over the latest candle, and moves it only for an inspected one', () => {
    const style = new Map<string, string>();
    let inspecting = false;
    const frame = { classList: { contains: () => false }, style: { getPropertyValue: (k: string) => style.get(k) ?? '', setProperty: style.set.bind(style) } };
    const overlay = { parentElement: frame, offsetWidth: 285, offsetHeight: 45 };
    const engine = Object.assign(Object.create(ChartEngine.prototype), {
      host: { parentElement: frame, hasAttribute: () => inspecting }, header: { closest: () => overlay }, dailyVolumePane: {},
      candles: { priceToCoordinate: (v: number) => v },
      chart: { panes: () => [{ getHeight: () => 305 }], timeScale: () => ({ timeToCoordinate: () => 250, width: () => 317, options: () => ({ barSpacing: 6 }) }) },
      inspectionSpot: null,
    });
    const top = { time: 1, open: 20, high: 18, low: 40, close: 30, volume: 1 }; // identity scale: smaller is higher
    engine.placeInspection(top);
    expect([...style]).toEqual([['--inspect-x', '3px'], ['--inspect-y', '3px']]);
    inspecting = true; engine.placeInspection(top);
    expect(style.get('--inspect-y')).toBe('257px');
    engine.placeInspection({ ...top, high: 120, low: 180 }); // dragged on to a clear candle: no bounce
    expect(style.get('--inspect-y')).toBe('257px');
    inspecting = false; engine.placeInspection(top);
    expect(style.get('--inspect-y')).toBe('3px');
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
    expect(header.querySelector('.inspection-cents')).toBeNull();
    // Four whole prices keep their full text; only the zeros are marked for phones to hide.
    renderInspectionHeader(header,'09/08',['O 1,465.00','H 1,480.00','L 1,460.00','C 1,475.00'],'+10.00 (+0.68%)','','2026/09/08');
    expect(row.textContent).toBe('09/08 · O 1,465.00   H 1,480.00   L 1,460.00   C 1,475.00');
    expect(header.querySelector('.inspection-cents')?.textContent).toBe('.00');
    renderInspectionHeader(header,'09/09',['O <tag>'],'0.00 (0.00%)','來源異常','2026/09/09 · 來源異常');
    expect(header.firstElementChild).toBe(row);
    expect(row?.textContent).toBe('09/09 · O <tag>');
    expect(header.querySelector('tag')).toBeNull();
    expect(header.title).toContain('2026/09/09 · 來源異常');
  });
});
