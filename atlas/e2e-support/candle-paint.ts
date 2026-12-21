import type { Page } from '@playwright/test';

/** Read the two real v5 price canvases; never move the crosshair or introspect
 * chart internals. Solid directional ink is the wick/body; translucent volume
 * is excluded. The cursor is independently detected on the transparent layer. */
export async function candlePaint(page: Page) {
  const cell = page.locator('.chart-host tr:first-child td:nth-child(2)');
  return cell.evaluate(node => {
    const [base, cursor] = node.querySelectorAll('canvas');
    if (!base || !cursor) throw Error('No price/crosshair canvas');
    const bounds = base.getBoundingClientRect(), dpr = base.width / bounds.width;
    const image = (canvas: HTMLCanvasElement) => canvas.getContext('2d')!.getImageData(0, 0, canvas.width, canvas.height).data;
    const p = image(base), c = image(cursor);
    type Bar = { x: number; endX: number; top: number; bottom: number; };
    const wicks: Bar[] = [];
    let active: Bar | null = null;
    let lastX = -2, lastTop = -1, lastBottom = -1;
    let crossX: number | null = null, mostInk = 0;
    for (let x = 2; x < base.width - 2; x++) {
      let top = Infinity, bottom = -1, ink = 0;
      for (let y = 2; y < base.height-2; y++) {
        const i = (y * base.width+x)*4;
        if ((p[i] === 255 && p[i+1] === 149 && p[i+2] === 158)
            || (p[i] === 91 && p[i+1] === 229 && p[i+2] === 191)) {
          top = Math.min(y,top); bottom = y;
        }
        if (c[i+3]! > 60 && Math.abs(c[i]!-128) < 6 && Math.abs(c[i+1]!-150) < 6 && Math.abs(c[i+2]!-185) < 6) ink++;
      }
      if (ink > mostInk) { mostInk = ink; crossX = bounds.x + x/dpr; }
      if (bottom < 0) continue;
      if (active === null || x > lastX+1 || top !== lastTop || bottom !== lastBottom) {
        active = {x, endX:x, top, bottom}; wicks.push(active);
      } else { active.endX=x; active.top = Math.min(active.top,top); active.bottom = Math.max(active.bottom,bottom); }
      lastX = x; lastTop = top; lastBottom = bottom;
    }
    const bars = wicks.filter(b => b.bottom - b.top >= 2 && b.x > 3*dpr && b.x < base.width-3*dpr)
      .map(b => ({x: Math.round(bounds.x+(b.x+b.endX)/(2*dpr)), top: bounds.y+b.top/dpr, bottom: bounds.y+b.bottom/dpr}));
    const axis = node.nextElementSibling!.getBoundingClientRect();
    return { bars, crossX: mostInk > base.height/8 ? crossX : null, axis:axis.width, plot: { x:bounds.x, y:bounds.y, width:bounds.width, height:bounds.height } };
  });
}
