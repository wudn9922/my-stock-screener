import { expect, type Locator, type Page } from '@playwright/test';
type XY = { x: number; y: number; };
type Contact = XY & { id: number; };
/** Chromium sends trusted multi-point hardware input through CDP. WebKit's
 * public Playwright API only exposes trusted tap(); use its TouchEvent factory
 * for held contact/multi-touch sequence, still exercising its actual canvas and
 * the native v5 handlers/timers rather than calling a chart method. */
export async function touchSequence(page: Page, chromium: boolean,
  target: Locator = page.locator('.chart-host tr:first-child td:nth-child(2) canvas').last()) {
  const cdp = chromium ? await page.context().newCDPSession(page) : null;
  const point = (v: XY, id: number): Contact => ({...v,id});
  async function send(type:'touchStart'|'touchMove'|'touchEnd', pts:Contact[], changed:Contact[]=pts) {
    if (cdp) {
      await cdp.send('Input.dispatchTouchEvent',{ type, touchPoints:pts.map(p=>({x:p.x,y:p.y,id:p.id,radiusX:3,radiusY:3})) });
      return;
    }
    await target.evaluate((node,{type,pts,changed})=>{
      const d = document as Document & { createTouch?: (w:Window,t:Element,id:number,px:number,py:number,sx:number,sy:number)=>Touch };
      const make = (p:Contact) => d.createTouch?.(window,node,p.id,p.x+scrollX,p.y+scrollY,p.x,p.y)
        ?? new Touch({identifier:p.id,target:node,clientX:p.x,clientY:p.y,screenX:p.x,screenY:p.y});
      const e = new TouchEvent(type.toLowerCase(),{bubbles:true,cancelable:true,composed:true});
      Object.defineProperties(e,{touches:{value:pts.map(make)},targetTouches:{value:pts.map(make)},changedTouches:{value:changed.map(make)}});
      node.dispatchEvent(e);
    },{type,pts,changed});
  }
  return {point, send, close: async () => { await cdp?.detach(); }};
}

/** Press and hold one finger like a TradingView user: wait for the chart's own
 * long-press recognition (crosshair + data-inspecting), then move or lift it.
 * Lifting leaves the cursor on its candle; a tap on the chart puts it away. */
export async function holdChart(page: Page, chromium: boolean, at: XY, id = 11) {
  const gesture = await touchSequence(page, chromium);
  let last = gesture.point(at, id);
  await gesture.send('touchStart', [last]);
  await expect(page.locator('.chart-host').first()).toHaveAttribute('data-inspecting', '');
  return {
    move: async (to: XY) => { last = gesture.point(to, id); await gesture.send('touchMove', [last]); },
    release: async () => { await gesture.send('touchEnd', [], [last]); await gesture.close(); },
    /** Lift, see the cursor stay, then tap it away (elsewhere when a card covers the finger's spot). */
    finish: async (away?: XY) => {
      const tap = away ? gesture.point(away, id) : last;
      const host = page.locator('.chart-host').first();
      await gesture.send('touchEnd', [], [last]);
      await page.evaluate(() => new Promise<void>(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
      await expect(host).toHaveAttribute('data-inspecting', '');
      await gesture.send('touchStart', [tap]);
      await gesture.send('touchEnd', [], [tap]);
      await gesture.close();
      await expect(host).not.toHaveAttribute('data-inspecting', '');
    },
  };
}
