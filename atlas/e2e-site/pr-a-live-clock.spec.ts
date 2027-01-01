import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockSite, buildReport, yahooChart } from './mocks';
import { mockDeviceAccount, accountPreference } from './account-fixture';
import { createWatchlist, visitWatchlist } from '../src/watchlists/model';

test('A1 receive time stays above the list without adding toolbar height and advances via the batch feed', async ({ page }, info) => {
  await page.clock.install({ time: new Date('2026-11-04T04:20:00Z') });
  await mockDeviceAccount(page);
  const report = buildReport(35) as ReturnType<typeof buildReport> & { reportDate: string; groups: { key: string; items: { symbol: string; name: string }[] }[] };
  const members = report.groups.find(g => g.key === 'tw_all')!.items.slice(0, 30);
  const list = visitWatchlist(createWatchlist({ name: 'A1 即時清單', market: 'TW', kind: 'manual', group: 'tw_all', filters: '', symbols: members.map(x => x.symbol) }), members, report.reportDate).list;
  await page.addInitScript(({ key, list }) => localStorage.setItem(key, JSON.stringify({ version: 1, lists: [list] })), { key: accountPreference('atlas-saved-watchlists-v1'), list });
  await mockSite(page, { report });
  let release!: () => void;
  const first = new Promise<void>(resolve => { release = resolve; });
  let requests = 0;
  await page.route('https://edge.test/functions/v1/market-chart**', async route => {
    const symbols = new URL(route.request().url()).searchParams.get('quotes');
    if (!symbols) return route.fallback();
    requests++;
    if (requests === 1) await first;
    return route.fulfill({ json: { results: Object.fromEntries(symbols.split(',').map(s => [s, yahooChart(s, '1d')])), errors: {} } });
  });
  await page.goto('./?page=watchlist');
  const toolbar = page.locator('.wb-list-toolbar');
  await expect(page.locator('.wb-row').first()).toBeVisible();
  // clientHeight compares actual CSS pixels, without subtracting two fractional viewport positions.
  const before = await toolbar.evaluate(element => element.clientHeight);
  expect(before).toBe(await page.locator('.site-tabbar').isVisible() ? 52 : 45); // Phone shell: 44px picker/toggle with 4px padding; desktop: 45px.
  release();
  const time = toolbar.getByTestId('board-live-time');
  await expect(time).toHaveText(/^延遲報價 · 更新於 12:20:\d{2} 台北$/);
  const firstTime = await time.textContent();
  expect(await toolbar.evaluate(element => element.clientHeight)).toBe(before);
  expect(await page.locator('.site-data-footer').getByTestId('board-live-time').count()).toBe(0);
  await settleLayout(page);
  const layout = await page.locator('#main').evaluate(main => ({
    proportion: (main.getBoundingClientRect().bottom - document.querySelector('.wb-rows')!.getBoundingClientRect().top) / main.getBoundingClientRect().height,
    overflow: main.scrollWidth - main.clientWidth,
  }));
  expect(layout.proportion).toBeGreaterThanOrEqual(.8);
  expect(layout.overflow).toBe(0);
  await page.clock.fastForward(61000);
  await expect(time).toHaveText(/^延遲報價 · 更新於 12:21:\d{2} 台北$/);
  expect(await time.textContent()).not.toBe(firstTime);
  expect(requests).toBeGreaterThanOrEqual(2);
  await page.screenshot({ path: info.outputPath('a1-live-clock.png') });
});

test('visible session spark advances with real print timestamps and detailed watchlist preserves chart navigation',async({page})=>{
  const instant='2026-11-04T04:20:00Z', now=Date.parse(instant)/1000, dayOpen=Date.parse('2026-11-04T01:00:00Z')/1000;
  await page.clock.install({time:new Date(instant)});
  await mockDeviceAccount(page);
  const member={symbol:'2330.TW',name:'台灣積體電路製造股份有限公司'};
  const list=visitWatchlist(createWatchlist({name:'分時驗收',market:'TW',kind:'manual',group:'tw_all',filters:'',symbols:[member.symbol]}),[member],'2026-11-04').list;
  await page.addInitScript(({key,list})=>localStorage.setItem(key,JSON.stringify({version:1,lists:[list]})),{key:accountPreference('atlas-saved-watchlists-v1'),list});
  await mockSite(page,{fundamentals:true});
  await page.route('**/valuation/pe-river-tw.json',r=>r.fulfill({json:{version:1,market:'TW',generatedAt:instant,priceThrough:'2026-11-03',basis:'fixture',items:{'2330.TW':[0,1]}}}));
  let calls=0,seeds=0;
  let releaseSeed!: () => void;
  const seedGate = new Promise<void>(resolve => { releaseSeed = resolve; });
  await page.route('https://edge.test/functions/v1/market-chart**',async route=>{
    const params=new URL(route.request().url()).searchParams, batch=params.has('quotes'), min=params.get('interval')==='5m';
    if(!batch&&!min) return route.fallback();
    if(batch) calls++; else { seeds++; await seedGate; }
    const p=calls>1?103:101, raw=yahooChart(member.symbol,min?'5m':'1d'), rec=raw.chart.result[0]!;
    rec.timestamp=min ? [dayOpen,dayOpen+300] : [dayOpen-86400,dayOpen];
    rec.indicators.quote=[{open:[100,100],high:[102,104],low:[98,98],close:min?[99,100]:[100,p],volume:[1050,2200]}];
    Object.assign(rec.meta,{regularMarketTime:now+(calls-1)*60,regularMarketPrice:p,chartPreviousClose:100,...(batch?{atlasLiveSource:'twse-mis'}:{})});
    return route.fulfill({json:batch?{results:{[member.symbol]:raw},errors:{}}:raw});
  });
  await page.goto('./?page=watchlist');
  const row=page.locator('.wb-row').first(),spark=row.locator('.wb-spark-cell');
  await expect.poll(() => seeds).toBe(1);
  await expect(spark).toHaveAttribute('title', /分時成交點不足；(近半年日線|載入中)/);
  await expect(spark.locator('circle')).toHaveCount(0);
  await expect(spark).not.toContainText('分時走勢');
  releaseSeed();
  await expect(spark).toContainText('11/04 12:20');
  await expect.poll(async()=> (await spark.locator('polyline').getAttribute('points'))?.split(' ').length).toBe(3);
  const initial=await spark.locator('polyline').getAttribute('points');
  await page.clock.fastForward(61_000);
  await expect(spark).toContainText('11/04 12:21'); await expect(spark.locator('polyline')).not.toHaveAttribute('points',initial!);
  expect(seeds).toBe(1);
  const boxes=await Promise.all(['.wb-name','.wb-spark-cell','.wb-quote'].map(k=>row.locator(k).boundingBox()));
  expect(boxes[0]!.x+boxes[0]!.width).toBeLessThanOrEqual(boxes[1]!.x+.5);
  expect(boxes[1]!.x+boxes[1]!.width).toBeLessThanOrEqual(boxes[2]!.x+.5);
  await page.getByRole('button',{name:'開啟行情明細'}).click();
  const table=page.getByRole('table',{name:'自選行情明細'});
  await expect(table.getByRole('columnheader')).toHaveCount(7);
  await expect(table.getByRole('row').nth(1)).toContainText('+3.00%');
  await expect(table.getByRole('cell').first()).toContainText('103.00');
  if (page.viewportSize()!.width <= 420) {
    const sticky = await table.getByRole('rowheader').boundingBox();
    expect(sticky!.width).toBeLessThan(page.viewportSize()!.width / 3);
  }
  await expect(table.getByRole('cell',{name:'P0歷史偏短'}).or(table.getByRole('cell',{name:/P0.*歷史偏短/}))).toBeVisible();
  await expect(table.getByRole('row').nth(1)).toContainText('90');
  const link=table.getByRole('link',{name:/2330/}); await link.click();
  await expect(page).toHaveURL(/page=chart.*symbol=2330.TW/);
});
