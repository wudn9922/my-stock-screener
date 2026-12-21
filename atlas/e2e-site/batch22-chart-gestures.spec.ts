import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { chartExamples } from '../e2e-support/chart-inspection-fixture';
import { candlePaint } from '../e2e-support/candle-paint';
import { touchSequence } from '../e2e-support/candle-touch';

const scenarios = [
  ['tw','?page=chart&symbol=2330.TW&tf=1D'],['us','?page=chart&symbol=AMZN&tf=1D'],
  ['mexc','?page=mexc&market=futures&pair=BTC_USDT'],
] as const;
const frames = (p:Page) => p.evaluate(()=>new Promise<void>(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
const position = (bar:{x:number;top:number;bottom:number})=>({x:bar.x,y:Math.round((bar.top+bar.bottom)/2)});

for (const [market,url] of scenarios) {
  test('B22 '+market+': cursor, pinned candle and overlay stay synchronized without stealing touch navigation',async ({page,isMobile,browserName},info)=>{
    await page.setViewportSize(isMobile ? {width:390,height:844}:{width:1440,height:900});
    await chartExamples(page);
    await page.goto('./'+url);
    const overlay=page.locator('.chart-stage .chart-overlay'), header=overlay.locator('.ohlc-header').first();
    const host=page.locator('.chart-host');
    await expect(header).toContainText('O ');
    await expect.poll(async()=>(await candlePaint(page)).bars.length).toBeGreaterThan(8);
    const latest=await header.textContent();
    const base=await candlePaint(page);
    const bar=base.bars[Math.floor(base.bars.length*.46)]!;
    const p=position(bar);
    const shot=async (state:string)=>{
      const file=info.outputPath('pwa-batch22-'+market+'-'+state+'.png');
      await page.screenshot({path:file}); await info.attach(state,{path:file,contentType:'image/png'});
    };
    const unselected=async()=>{
      await expect(overlay).toBeHidden();
      await expect.poll(async()=>(await candlePaint(page)).crossX).toBeNull();
      expect((await candlePaint(page)).plot.height).toBe(base.plot.height);
    };
    const selected=async(x:number)=>{
      await expect(overlay).toBeVisible();
      await expect(header).toContainText('C ');
      await expect.poll(async()=>{const c=(await candlePaint(page)).crossX;return c===null?1e4:Math.abs(c-x);}).toBeLessThan(5);
      expect((await candlePaint(page)).plot.height).toBe(base.plot.height);
    };
    await unselected(); await shot('idle');
    await info.attach('idle-axis-and-pane-css-px',{body:JSON.stringify({axis:base.axis,plot:base.plot}),contentType:'application/json'});
    if (isMobile) await page.touchscreen.tap(p.x,p.y); else await page.mouse.move(p.x,p.y);
    await selected(p.x);
    if (!isMobile) { await page.mouse.click(p.x,p.y); await selected(p.x); }
    await shot('tap-released');
    const tap = async(x:number,y:number)=>{if(isMobile)await page.touchscreen.tap(x,y);else await page.mouse.click(x,y);};
    // A cursor badge can change the price-axis width. Select the actual
    // visible high of the *current* projected frame, not its old X coordinate.
    const current=await candlePaint(page);
    const high=current.bars.reduce((a,b)=>b.top<a.top?b:a), h=position(high);
    await tap(h.x,h.y); await selected(h.x);
    const box=(await overlay.boundingBox())!;
    const expectHighUncovered = () => expect(
      box.x+box.width<h.x || box.x>h.x || box.y+box.height<high.top || box.y>high.bottom,
      'the inspected highest visible candle, including BOTH wicks, remains readable').toBe(true);
    await shot('highest');
    if(!isMobile) { await page.mouse.move(1,1); await unselected(); expectHighUncovered(); return; }
    const currentPlot=(await candlePaint(page)).plot;
    const blankX=currentPlot.x+currentPlot.width-2, mid=currentPlot.y+currentPlot.height*.43;
    await tap(blankX,mid); await unselected();
    // Catch even a transient (same-frame) data-inspecting flip during navigation.
    await host.evaluate(node=>{
      (node as HTMLElement).dataset.gestureFlashes='0';
      new MutationObserver(items=>{
        if(items.some(i=>i.oldValue===null)) (node as HTMLElement).dataset.gestureFlashes=String(+((node as HTMLElement).dataset.gestureFlashes||'0')+1);
      }).observe(node,{attributes:true,attributeFilter:['data-inspecting'],attributeOldValue:true});
    });
    const gesture=await touchSequence(page,browserName==='chromium'), {point,send}=gesture;
    const start={x:base.plot.x+base.plot.width*.45,y:mid};
    await send('touchStart',[point(start,1)]);
    // Exceed device touch slop on the *first* move; do not turn a physical
    // swipe into the library's 240ms long press by waiting for renders.
    for(const dx of [32,43,60]) await send('touchMove',[point({...start,x:start.x+dx},1)]);
    await send('touchEnd',[],[point({...start,x:start.x+60},1)]);
    await unselected(); await expect(host).toHaveAttribute('data-gesture-flashes','0');
    await expect(header).toHaveText(latest!);
    const afterPan=await candlePaint(page);
    expect(afterPan.bars.map(b=>Math.round(b.top))).not.toEqual(base.bars.map(b=>Math.round(b.top)));
    const left=point({...start,x:start.x-20},1), right=point({...start,x:start.x+20},2);
    await send('touchStart',[left]);await send('touchStart',[left,right],[right]);
    for(const d of [10,16,20]) await send('touchMove',[{...left,x:left.x-d},{...right,x:right.x+d}]);
    await send('touchEnd',[],[left,right]);await unselected();await expect(host).toHaveAttribute('data-gesture-flashes','0');
    const a=(await candlePaint(page)).bars, press=position(a[Math.floor(a.length*.4)]!);
    await send('touchStart',[point(press,1)]);
    // Wait for the library's actual long-press recognition, not an artificial pointerdown readout.
    await selected(press.x);
    const before=await header.textContent();
    await send('touchMove',[point({...press,x:press.x+28},1)]);await frames(page);
    await selected(press.x+28);const dragged=await header.textContent(); expect(dragged).not.toBe(before);
    await send('touchEnd',[],[point({...press,x:press.x+28},1)]);
    if(market==='tw')await unselected();else {await selected(press.x+28);await expect(header).toHaveText(dragged!);}
    // A new, immediate swipe after a retained overseas long press must pan;
    // it is not a continuation of the previous finger's inspection.
    if (market !== 'tw') {
      const signature=async()=>(await candlePaint(page)).bars.map(b=>[b.x,Math.round(b.top)]);
      const atRest=await signature();
      await send('touchStart',[point(start,1)]);
      for(const dx of [-34,-49,-67,-85]) await send('touchMove',[point({...start,x:start.x+dx},1)]);
      await send('touchEnd',[],[point({...start,x:start.x-85},1)]);
      await unselected();
      await expect.poll(signature, { message:'the next fresh drag must move the actual candle canvas' }).not.toEqual(atRest);
    }
    await gesture.close();
    expectHighUncovered();
  });
}
