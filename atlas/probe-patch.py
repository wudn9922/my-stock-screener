D='node_modules/lightweight-charts/dist/'
s=open(D+'lightweight-charts.development.mjs').read()
def ins(a,c):
    global s
    assert a in s,a
    i=s.index(a)+len(a); s=s[:i]+c+s[i:]
L="(window.lw??=[]).push([Math.round(performance.now()),"
ins("    _private__touchMoveHandler(moveEvent) {\n",L+"'tm',this._private__activeTouchId,!!this._private__startPinchMiddlePoint,this._private__preventTouchDragProcess]);\n")
ins("    _private__longTapHandler(event) {\n",L+"'long']);\n")
ins("    _internal_touchMoveEvent(event) {\n        if (this._private__state === null) {\n            return;\n        }\n        const x = event.localX;","\n"+L+"'move',x,!!this._private__startTrackPoint,this._private__startTrackPoint?.x,this._private__initCrosshairPosition?.x]);")
ins("    _private__setCrosshairPosition(x, y, event) {\n        x = Math.max(0, Math.min(x, this._private__size.width - 1));","\n"+L+"'set',x,y,event?._internal_isTouch]);")
ins("    _private__clearCrosshairPosition() {\n",L+"'clear']);\n")
ins("    _private__onMouseEvent() {\n",L+"'mouse',new Error().stack.split('\\n').slice(0,3).map(x=>x.slice(0,60)).join('|')]);\n")
open(D+'lightweight-charts.production.mjs','w').write(s)
p='src/chart/ChartEngine.ts'; t=open(p).read()
import re
for m in ['  private endInspection() {','  private applyPin() {','  private restoreLatestReadout(keepMaReturn = false) {']:
    assert m in t,m
    t=t.replace(m,m+"\n    ((window as any).lw ??= []).push([Math.round(performance.now()), '%s']);"%m.split()[1].split('(')[0],1)
t=re.sub(r"(\n  load\([\s\S]*?\) \{)",lambda m:m[1]+"\n    ((window as any).lw ??= []).push([Math.round(performance.now()), 'load', result.bars.length]);",t,count=1)
assert "'load'" in t
open(p,'w').write(t)
p='e2e-site/batch23-chart-legend.spec.ts'; t=open(p).read()
a="    await holding(press.x + 28);\n    await expect(header).not"
assert a in t
t=t.replace(a,"""    try { await expect.poll(async () => Math.abs(((await candlePaint(page)).crossX ?? 1e4) - press.x - 28), { timeout: 3000 }).toBeLessThan(5); console.log('PROBE ok'); }
    catch { console.log('PROBE FAIL'); }
    { const c = await candlePaint(page); console.log('PROBE', JSON.stringify({ p, press, start, crossX: c.crossX, w: c.plot.width, held, now: await header.textContent(), before: bars.map(b => b.x).slice(20, 60), after: c.bars.map(b => b.x).slice(20, 60), ev: (await page.evaluate(() => (window as any).ev))?.slice(-25), lw: (await page.evaluate(() => (window as any).lw))?.slice(-30) })); }
"""+a,1)
b="    await send('touchStart', [point(press, 1)]);\n    await holding(press.x);"
assert b in t
t=t.replace(b,"""    await page.evaluate(() => { const w = window as any; w.ev = []; for (const t of ['touchstart','touchmove','touchend','mousemove','mouseenter','mouseover','mouseleave','mouseout','mousedown','mouseup','click','pointermove','blur','resize','scroll']) window.addEventListener(t, e => { const x = e as MouseEvent; if ((t === 'mouseenter' || t === 'mouseleave') && (e.target as Element).tagName !== 'TD') return; w.ev.push([Math.round(performance.now()), t, (e.target as Element)?.tagName, x.clientX, x.clientY]); }, true); });
"""+b,1)
open(p,'w').write(t)
