import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { inspectCandle } from '../e2e-support/inspect-candle';
import { candlePaint } from '../e2e-support/candle-paint';
import { touchSequence } from '../e2e-support/candle-touch';
import { chartExamples } from '../e2e-support/chart-inspection-fixture';
import { closePanel, openPanel } from '../e2e/site-helpers';
import { yahooChart } from './mocks';

/** Measure text glyphs, not just their containing flex/grid item. Walk ancestors
 * to catch a number clipped by a nested cell even when it fits the overlay. */
async function typography(readout: Locator) {
  return readout.evaluate(el => {
    const box = el.getBoundingClientRect();
    const bad: string[] = [], rows: number[] = [];
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node.textContent?.trim(), owner = node.parentElement;
      if (!owner || !text) continue;
      const range = document.createRange(); range.selectNodeContents(node);
      for (const ink of range.getClientRects()) {
        if (ink.width <= 0 || ink.height <= 0) continue;
        const style = getComputedStyle(owner);
        if (style.visibility !== 'visible') continue;
        if (parseFloat(style.fontSize) < 11 || text.includes('…')) bad.push('size/text: '+text);
        const cy = (ink.top+ink.bottom)/2;
        if (!rows.some(old => Math.abs(old-cy)<4)) rows.push(cy);
        if (ink.left<box.left-1 || ink.right>box.right+1 || ink.top<box.top-1 || ink.bottom>box.bottom+1) bad.push('overlay: '+text);
        for (let ancestor: HTMLElement | null = owner; ancestor && ancestor !== el; ancestor=ancestor.parentElement) {
          const s=getComputedStyle(ancestor), clip=ancestor.getBoundingClientRect();
          if (s.overflowX !== 'visible' && (ink.left<clip.left-1 || ink.right>clip.right+1)) bad.push('clipped: '+text);
        }
      }
    }
    // Values are never horizontally scrolled out of view either.
    for (const node of [el, ...el.querySelectorAll<HTMLElement>('*')])
      if (getComputedStyle(node).visibility === 'visible' && node.scrollWidth > node.clientWidth + 1 && node.clientWidth > 0) bad.push('overflow: '+node.className);
    return { bad, lines:rows.length, height:box.height, width:box.width, description:el.textContent };
  });
}

for (const [name, query] of [['2330.TW','?page=chart&symbol=2330.TW&tf=1D'], ['AMZN','?page=chart&symbol=AMZN&tf=1D'],
  ['BTC_USDT','?page=mexc&market=futures&pair=BTC_USDT']]) {
  test('B23: 390px legend prints every value completely, idle and inspected ('+name+')', async ({page},info)=>{
    await page.setViewportSize({width:390,height:844}); await chartExamples(page); await page.goto('./'+query);
    const readout=page.locator('.chart-plot-frame > .chart-overlay');
    // Idle: TradingView-style legend of the latest candle, no cursor.
    await expect(readout).toBeVisible();
    await expect(readout.locator('.ohlc-header')).toContainText('C ');
    const idle=await typography(readout);
    await info.attach('390px-idle-text-measurements',{body:JSON.stringify(idle),contentType:'application/json'});
    expect(idle.bad).toEqual([]);
    await inspectCandle(page);
    const details=await typography(readout);
    await info.attach('390px-text-measurements',{body:JSON.stringify(details),contentType:'application/json'});
    expect(details.bad).toEqual([]);
    // Wrapping between whole values may add rows; it must still leave most of the plot visible.
    expect(details.lines).toBeLessThanOrEqual(4);
    if (name === 'BTC_USDT') {
      await expect(readout.locator('.mexc-inspect-volume')).toContainText('MA20');
      await expect(readout.locator('.mexc-inspect-ma')).toContainText('EMA');
    } else {
      await expect(readout.locator('[data-volume-average]')).toBeVisible();
      await expect(readout.locator('[data-default-indicator-id] [data-indicator-value]')).toBeVisible();
    }
  });
}

test('B23: multiple configured averages wrap as whole values at 390px, none folded or ellipsized', async ({page})=>{
  await page.setViewportSize({width:390,height:844}); await chartExamples(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D'); await openPanel(page,'indicators');
  const panel=page.locator('.indicator-panel:visible');
  for (const period of [11,22,44,89]) {
    await panel.getByRole('spinbutton',{name:'SMA 週期'}).fill(String(period));
    await panel.getByRole('button',{name:'新增 SMA',exact:true}).click();
  }
  await closePanel(page); await inspectCandle(page);
  const overlay=page.locator('.chart-plot-frame > .chart-overlay'), more=overlay.locator('.inspection-more');
  expect((await typography(overlay)).bad).toEqual([]);
  await expect(overlay.locator('[data-inspection-folded]')).toHaveCount(0);
  await expect(more).toBeHidden();
  await expect(overlay.locator('[data-volume-average]')).toBeVisible();
  for (const period of [11,22,44,89]) {
    const chip=overlay.locator('.indicator-chip').filter({hasText:'SMA '+period});
    await expect(chip.locator('.indicator-name')).toBeVisible();
    await expect(chip.locator('[data-indicator-value]')).toHaveText(/^(?:[\d,]+\.\d+|N\/A)$/);
  }
  // Leaving restores the latest candle; the legend stays, the cursor goes.
  await page.mouse.move(0,0);
  await expect(overlay).toBeVisible();
  await expect(page.locator('.chart-host')).not.toHaveAttribute('data-inspecting','');
  await expect.poll(async () => (await candlePaint(page)).crossX).toBeNull();
  expect((await typography(overlay)).bad).toEqual([]);
});

test('375px: a usual stock with two averages prints everything in two rows', async ({page},info)=>{
  await page.setViewportSize({width:375,height:812}); await chartExamples(page);
  await page.route(url=>url.pathname.endsWith('/market-chart'), route=>{
    const q=new URL(route.request().url()).searchParams;
    if(q.get('symbol')!=='1618.TW' || q.get('interval')!=='1d') return route.fallback();
    const data=yahooChart('1618.TW','1d'), quote=data.chart.result[0]!.indicators.quote[0]!;
    const close=quote.close.map((_,i)=>30.45+(i%7)*.1);
    Object.assign(quote,{close,open:close.map(v=>v-.45),high:close.map(v=>v+.45),low:close.map(v=>v-.55),volume:close.map(()=>346_000)});
    return route.fulfill({json:data});
  });
  await page.goto('./?page=chart&symbol=1618.TW&tf=1D'); await openPanel(page,'indicators');
  const panel=page.locator('.indicator-panel:visible');
  for (const period of [32,70]) {
    await panel.getByRole('spinbutton',{name:'SMA 週期'}).fill(String(period));
    await panel.getByRole('button',{name:'新增 SMA',exact:true}).click();
  }
  await closePanel(page);
  const overlay=page.locator('.chart-plot-frame > .chart-overlay');
  for (const label of ['SMA 32','SMA 70']) await expect(overlay).toContainText(label);
  const legend=await typography(overlay);
  await info.attach('375px-two-rows',{body:JSON.stringify(legend),contentType:'application/json'});
  await page.screenshot({path:info.outputPath('pwa-two-row-legend-375.png')});
  console.log('LEGEND', JSON.stringify(legend), JSON.stringify(await overlay.evaluate(el => [...el.querySelectorAll<HTMLElement>('*')].filter(n => n.getBoundingClientRect().width).map(n => { const b = n.getBoundingClientRect(); return [n.className, n.children.length ? '' : n.textContent, +b.x.toFixed(1), +b.y.toFixed(1), +b.width.toFixed(1), +b.height.toFixed(1)]; }))));
  expect(legend.bad).toEqual([]);
  expect(legend.lines).toBeLessThanOrEqual(2);
});

test('B22: a compact number exposes the original share and lot count on long-press', async ({page, browserName})=>{
  await page.setViewportSize({width:390,height:844}); await chartExamples(page);
  await page.route(url=>url.pathname.endsWith('/market-chart'), route=>{
    const q=new URL(route.request().url()).searchParams;
    if(q.get('symbol')!=='2330.TW' || q.get('interval')!=='1d') return route.fallback();
    const data=yahooChart('2330.TW','1d'), quotes=data.chart.result[0]!.indicators.quote[0]!;
    quotes.volume=quotes.volume.map(()=>37_534_000);
    return route.fulfill({json:data});
  });
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D');
  // Batch 23: the idle legend already shows the latest volume; hold it to read the exact count.
  const value=page.locator('.chart-overlay [data-volume-value]'), detail=page.locator('.inspection-field-detail');
  await expect(value).toHaveText('3.75萬張'); await expect(value).toHaveAttribute('title',/37,534,000 股/);
  const b=(await value.boundingBox())!, x=b.x+b.width/2, y=b.y+b.height/2;
  if(browserName==='chromium') {
    const cdp=await page.context().newCDPSession(page);
    try {
      await cdp.send('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:1});
      await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y,id:1}]});
      await expect(detail).toContainText('37,534,000 股');
      await expect(detail).toContainText('37,534 張');
      await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
      // The cursor stays after lifting; a tap lower on the plot puts it away.
      await expect(page.locator('.chart-host')).toHaveAttribute('data-inspecting', '');
      await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y:y+150,id:2}]});
      await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    } finally { await cdp.detach(); }
  } else {
    // WebKit exposes trusted tap() but not a held contact in Playwright.
    // Dispatch its native PointerEvent at the actual hit-tested canvas field.
    await page.evaluate(({x,y})=>{
      document.elementFromPoint(x,y)!.dispatchEvent(new PointerEvent('pointerdown',{
        clientX:x,clientY:y,pointerType:'touch',pointerId:5,buttons:1,bubbles:true,composed:true}));
    },{x,y});
    const touch=await touchSequence(page,false), contact=touch.point({x,y},5);
    await touch.send('touchStart',[contact]);
    await expect(detail).toContainText('37,534,000 股');
    await expect(detail).toContainText('37,534 張');
    await page.evaluate(({x,y})=>{
      window.dispatchEvent(new PointerEvent('pointerup',{
        clientX:x,clientY:y,pointerType:'touch',pointerId:5,bubbles:true,composed:true}));
    },{x,y});
    await touch.send('touchEnd',[],[contact]);
    await expect(page.locator('.chart-host')).toHaveAttribute('data-inspecting', '');
    const away=touch.point({x,y:y+150},6);
    await touch.send('touchStart',[away]); await touch.send('touchEnd',[],[away]); await touch.close();
  }
  // The tap clears the cursor. Both precise units were visible while held; none can linger.
  await expect(page.locator('.chart-host')).not.toHaveAttribute('data-inspecting', '');
  await expect.poll(async () => (await candlePaint(page)).crossX).toBeNull();
  await expect(detail).toHaveCount(0);
});

test('B22: a pending volume hold cannot reopen details after inspection ends', async ({page})=>{
  await page.setViewportSize({width:390,height:844}); await chartExamples(page);
  await page.goto('./?page=chart&symbol=2330.TW&tf=1D'); await inspectCandle(page);
  const overlay=page.locator('.chart-overlay'), detail=page.locator('.inspection-field-detail');
  const volume=overlay.locator('[data-volume-value]'); await expect(volume).toBeVisible();
  const b=(await volume.boundingBox())!; await page.clock.install();
  await page.evaluate(({x,y})=>{
    // A focus loss during an out-of-process touch can arrive before pointerup.
    // Dispatch it in the very same turn to test the outstanding hold timer.
    document.elementFromPoint(x,y)!.dispatchEvent(new PointerEvent('pointerdown',{
      clientX:x,clientY:y,pointerType:'touch',pointerId:42,buttons:1,bubbles:true,composed:true}));
    window.dispatchEvent(new Event('blur'));
  },{x:b.x+b.width/2,y:b.y+b.height/2});
  await expect(page.locator('.chart-host')).not.toHaveAttribute('data-inspecting', '');
  await page.clock.runFor(650);
  await expect.poll(async () => (await candlePaint(page)).crossX).toBeNull();
  await expect(detail).toHaveCount(0);
});
