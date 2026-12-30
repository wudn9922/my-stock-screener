import { expect, type Locator } from '@playwright/test';
import { test } from '../e2e-support/test';
import { chartExamples, settleTaiwanInspectionHeader } from '../e2e-support/chart-inspection-fixture';
import { settleLayout } from './layout';
import { holdChart } from '../e2e-support/candle-touch';

async function height(price: Locator) { return Math.round((await price.boundingBox())!.height); }

async function inspectionFit(overlay: Locator) {
  return overlay.evaluate(el => {
    const bounds = el.getBoundingClientRect();
    const plot = el.parentElement!.querySelector('.chart-host tr:first-child td:nth-child(2) canvas')!.getBoundingClientRect();
    const headline = el.querySelector<HTMLElement>('.ohlc-header')!;
    const volume = el.querySelector<HTMLElement>('.mexc-inspect-volume');
    const fits = (node: HTMLElement) => {
      const range = document.createRange();
      range.selectNodeContents(node);
      return node.scrollWidth <= node.clientWidth + 1 && node.scrollHeight <= node.clientHeight + 1
        && [...range.getClientRects()].every(rect => rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1
          && rect.top >= bounds.top - 1 && rect.bottom <= bounds.bottom + 1);
    };
    // The heading is a two-row subgrid. Its empty second-column space is
    // deliberately occupied by volume; check the *rendered glyphs*, not
    // the transparent grid container, against the volume glyphs.
    const glyphs = (node: Element) => {
      const range = document.createRange();
      range.selectNodeContents(node);
      return Array.from(range.getClientRects()).filter(rect => rect.width > 0 && rect.height > 0);
    };
    const prices = headline.querySelector('.inspection-prices')!, change = headline.querySelector('.inspection-change')!;
    const words = [...glyphs(prices), ...glyphs(change)];
    const volumes = volume ? glyphs(volume) : [];
    return {
      inPricePlot: bounds.left >= plot.left - 1 && bounds.right <= plot.right + 1
        && bounds.top >= plot.top - 1 && bounds.bottom <= plot.bottom + 1,
      headlineFits: fits(headline),
      volumeFits: !volume || fits(volume),
      separateVolume: !volume || (words.length >= 2 && volumes.length > 0
        && words.every(a => volumes.every(b => a.right <= b.left + 1 || a.left >= b.right - 1
          || a.bottom <= b.top + 1 || a.top >= b.bottom - 1))),
    };
  });
}

for (const [market, url] of [
  ['tw', '?page=chart&symbol=2330.TW&tf=1D'], ['us', '?page=chart&symbol=AMZN&tf=1D'],
  ['mexc', '?page=mexc&market=futures&pair=BTC_USDT'],
] as const) {
  test(`C5: ${market} candle legend occupies no layout space and inspecting leaves the price pane unchanged`, async ({ page, isMobile, browserName }, info) => {
    await page.setViewportSize(isMobile ? { width:390,height:844 } : { width:1440,height:900 });
    await chartExamples(page);
    await page.goto('./' + url);
    const host = page.locator('.chart-host'), overlay = page.locator('.chart-stage .chart-overlay');
    await expect(overlay.locator('.ohlc-header,.candle-ohlc').first()).toContainText('O ');
    const price = host.locator('tr').first().locator('td').nth(1).locator('canvas').first();
    await expect(price).toBeVisible();
    const screenshot = async (name: string) => {
      const file = info.outputPath('batch21-chart-' + market + '-' + name + '.png');
      await page.screenshot({ path: file }); await info.attach(market + '-' + name,{path:file,contentType:'image/png'});
    };
    // Batch 23: the legend is always on the plot (latest candle), as an overlay.
    await expect(overlay).toBeVisible();
    await expect(host).not.toHaveAttribute('data-inspecting', '');
    if (market === 'tw') await settleTaiwanInspectionHeader(page);
    else await settleLayout(page);
    await screenshot('idle');
    expect(await overlay.evaluate(e => getComputedStyle(e).position)).toBe('absolute');
    expect(Math.abs((await host.boundingBox())!.y - (await page.locator('.chart-plot-frame').boundingBox())!.y)).toBeLessThanOrEqual(1);
    if (market === 'us') {
      const rail = page.locator('.chart-plot-frame .corporate-event-rail');
      await expect(rail).toHaveCount(1);
      await expect(rail).toBeHidden();
      await expect(page.locator('.chart-pe-history')).toHaveCount(0);
    }
    // Measure the painted, font-settled chart, not the placeholder laid out
    // before the offscreen study/price-axis fonts were available. Neither
    // showing nor clearing a crosshair may change this height by even 1px.
    await settleLayout(page);
    const idle = await height(price);
    console.log('price-pane',info.project.name,market,idle);
    await info.attach('price-pane-height',{body:String(idle)+' CSS px',contentType:'text/plain'});
    const box = (await price.boundingBox())!, x = box.x + box.width * .64, y = box.y + box.height * .45;
    const held = isMobile ? await holdChart(page, browserName === 'chromium', { x, y }) : undefined;
    if (!isMobile) await page.mouse.move(x,y);
    await expect(host).toHaveAttribute('data-inspecting', '');
    await expect(overlay.locator('.ohlc-header,.candle-ohlc').first()).toContainText('C ');
    await expect.poll(() => height(price)).toBe(idle);
    if (market === 'mexc') await expect(overlay.locator('.mexc-inspect-volume')).toHaveText('成交量 25 · MA20 量 25');
    await expect.poll(() => inspectionFit(overlay)).toEqual({
      inPricePlot: true, headlineFits: true, volumeFits: true, separateVolume: true,
    });
    await screenshot('inspection');
    if (held) {
      await held.finish();
    } else {
      await page.mouse.click(x,y);
      await expect(host).toHaveAttribute('data-inspecting', '');
      await page.mouse.move(1,1);
    }
    await expect(host).not.toHaveAttribute('data-inspecting', '');
    await expect(overlay).toBeVisible();
    await expect.poll(() => height(price)).toBe(idle);
    const manage = page.locator('.chart-toolbar').getByRole('button', { name:'管理指標', exact:true });
    await expect(manage).toBeVisible();
    if (market === 'mexc') {
      const panes = host.locator('.tv-lightweight-charts tr:has(td:nth-child(2) canvas)');
      const initialPanes = await panes.count();
      const panel = page.getByRole('dialog', { name: '管理指標' });
      const volume = panel.getByRole('checkbox', { name: '成交量與 MA20 量副圖' });
      await manage.click();
      await expect(volume).not.toBeChecked();
      await volume.check();
      await expect(panes).toHaveCount(initialPanes + 1);
      await expect(panes.nth(1).locator('td:nth-child(2) canvas').first()).toBeVisible();
      await panel.getByRole('button', { name: '回圖表' }).click();
      await expect(panel).toBeHidden();
      await manage.click();
      await expect(volume).toBeChecked();
      await volume.uncheck();
      await expect(panes).toHaveCount(initialPanes);
      await panel.getByRole('button', { name: '回圖表' }).click();
      await expect.poll(() => height(price)).toBe(idle);
    }
  });
}
