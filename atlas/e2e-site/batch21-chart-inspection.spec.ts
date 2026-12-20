import { expect, type Locator, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';

async function examples(page: Page) {
  await page.route(/^https:\/\//, route => route.abort());
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route(url => url.pathname.endsWith('/market-chart'), route => {
    const q = new URL(route.request().url()).searchParams;
    if (q.has('mexcMarket')) {
      const time = Array.from({ length: 100 }, (_, i) => 1772323200 + i * 86400);
      const open = time.map((_, i) => 100 + (i % 7)), high = open.map(v => v + 2);
      const low = open.map(v => v - 1), close = open.map(v => v + 1), vol = time.map(() => 25);
      return route.fulfill({ json: { success: true, code: 0, data: { time, open, high, low, close, vol } } });
    }
    if (q.get('symbol') === 'AMZN' && q.get('interval') === '1d') {
      const data = yahooChart('AMZN', '1d'), r = data.chart.result[0]!;
      // Loaded history has an old split but the visible window does not.
      const date = r.timestamp[0]!;
      Object.assign(r, { events: { splits: { [date]: { date, numerator: 2, denominator: 1, splitRatio: '2:1' } } } });
      return route.fulfill({ json: data });
    }
    return route.fallback();
  });
}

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
    const a = headline.getBoundingClientRect(), b = volume?.getBoundingClientRect();
    return {
      inPricePlot: bounds.left >= plot.left - 1 && bounds.right <= plot.right + 1
        && bounds.top >= plot.top - 1 && bounds.bottom <= plot.bottom + 1,
      headlineFits: fits(headline),
      volumeFits: !volume || fits(volume),
      separateVolume: !b || a.right <= b.left + 1 || a.bottom <= b.top + 1,
    };
  });
}

for (const [market, url] of [
  ['tw', '?page=chart&symbol=2330.TW&tf=1D'], ['us', '?page=chart&symbol=AMZN&tf=1D'],
  ['mexc', '?page=mexc&market=futures&pair=BTC_USDT'],
] as const) {
  test(`C5: ${market} candle readout occupies no idle space and inspecting leaves the price pane unchanged`, async ({ page, isMobile }, info) => {
    await page.setViewportSize(isMobile ? { width:390,height:844 } : { width:1440,height:900 });
    await examples(page);
    await page.goto('./' + url);
    const host = page.locator('.chart-host'), overlay = page.locator('.chart-stage .chart-overlay');
    await expect(overlay.locator('.ohlc-header,.candle-ohlc').first()).toContainText('O ');
    const price = host.locator('tr').first().locator('td').nth(1).locator('canvas').first();
    await expect(price).toBeVisible();
    const screenshot = async (name: string) => {
      const file = info.outputPath('batch21-chart-' + market + '-' + name + '.png');
      await page.screenshot({ path: file }); await info.attach(market + '-' + name,{path:file,contentType:'image/png'});
    };
    const idle = await height(price);
    console.log('price-pane',info.project.name,market,idle);
    await info.attach('price-pane-height',{body:String(idle)+' CSS px',contentType:'text/plain'});
    await screenshot('idle');
    await expect(overlay).toBeHidden();
    expect(await overlay.evaluate(e => getComputedStyle(e).position)).toBe('absolute');
    expect(Math.abs((await host.boundingBox())!.y - (await page.locator('.chart-plot-frame').boundingBox())!.y)).toBeLessThanOrEqual(1);
    if (market === 'us') {
      const rail = page.locator('.chart-plot-frame .corporate-event-rail');
      await expect(rail).toHaveCount(1);
      await expect(rail).toBeHidden();
      await expect(page.locator('.chart-pe-history')).toHaveCount(0);
    }
    const box = (await price.boundingBox())!, x = box.x + box.width * .64, y = box.y + box.height * .45;
    if (isMobile) {
      // Playwright WebKit exposes taps but not held contacts. Exercise its native
      // PointerEvent API for a held finger, then separately exercise a real tap below.
      await price.locator('..').dispatchEvent('pointerdown',{pointerType:'touch',pointerId:41,clientX:x,clientY:y,buttons:1,bubbles:true});
    } else await page.mouse.move(x,y);
    await expect(overlay).toBeVisible();
    await expect(overlay.locator('.ohlc-header,.candle-ohlc').first()).toContainText('C ');
    await expect.poll(() => height(price)).toBe(idle);
    if (market === 'mexc') await expect(overlay.locator('.mexc-inspect-volume')).toHaveText('成交量 25 · MA20 量 25');
    await expect.poll(() => inspectionFit(overlay)).toEqual({
      inPricePlot: true, headlineFits: true, volumeFits: true, separateVolume: true,
    });
    await screenshot('inspection');
    if (isMobile) {
      await price.locator('..').dispatchEvent('pointerup',{pointerType:'touch',pointerId:41,clientX:x,clientY:y,bubbles:true});
      await expect(overlay).toBeHidden();
      await page.touchscreen.tap(x,y);
    } else { await page.mouse.click(x,y); await expect(overlay).toBeHidden(); await page.mouse.move(1,1); }
    await expect(overlay).toBeHidden();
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
