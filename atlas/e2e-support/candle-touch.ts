import type { Page } from '@playwright/test';
type XY = { x: number; y: number; };
type Contact = XY & { id: number; };
/** Chromium sends trusted multi-point hardware input through CDP. WebKit's
 * public Playwright API only exposes trusted tap(); use its TouchEvent factory
 * for held contact/multi-touch sequence, still exercising its actual canvas and
 * the native v5 handlers/timers rather than calling a chart method. */
export async function touchSequence(page: Page, chromium: boolean) {
  const cdp = chromium ? await page.context().newCDPSession(page) : null;
  const point = (v: XY, id: number): Contact => ({...v,id});
  const target = page.locator('.chart-host tr:first-child td:nth-child(2) canvas').last();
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
