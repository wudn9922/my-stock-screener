import { createFugleIntraday } from '../../supabase/functions/market-chart/fugle';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';

const symbol = '2603.TW', date = '2026-12-15', before = '2026-12-14';
const wall = new Date(`${date}T14:00:00+08:00`);
const stamp = (day: string, time: string) => Date.parse(`${day}T${time}:00+08:00`) / 1000;
const calendar = readFileSync(new URL('../tests/fixtures/market-calendar.json', import.meta.url),'utf8');
function daily(today: boolean) {
  const data = yahooChart(symbol, '1d');
  const r = data.chart.result[0]!;
  r.timestamp = today ? [stamp(before,'09:00'),stamp(date,'09:00')] : [stamp('2026-12-11','09:00'),stamp(before,'09:00')];
  r.meta.regularMarketTime = stamp(today ? date : before,'13:30');
  r.meta.regularMarketPrice = today ? 247 : 251.5;
  r.meta.chartPreviousClose = 251.5;
  const values = today ? [251.5,247] : [250,251.5];
  r.indicators.quote = [{ open:values,high:values,low:values,close:values,volume:[100000,110000] }];
  return data;
}

test('Batch 15: waits for the current Taiwan close, then prices both P/Es on the current day', async ({page},info) => {
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({width:600,height:900});
  await page.clock.install({time:wall});
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json',r=>r.fulfill({status:200,contentType:'application/json',body:calendar}));
  await page.route('**/valuation/tw.json',r=>r.fulfill({json:{version:1,market:'TW',items:{[symbol]:{
    epsAnnual:31.68,epsTtm:36.72,exchangePeTtm:6.85,asOf:before,source:'TWSE',fiscalYear:2025,basis:'basic',
  }}}}));
  await page.route(`**/report/financials/${symbol}.json`,r=>r.fulfill({json:{version:1,symbol,market:'TW',currency:'TWD',
    quarterly:{ end:['2025-12-31','2026-03-31','2026-06-30','2026-09-30'],fy:[2025,2026,2026,2026],fq:[4,1,2,3],
      src:Array(4).fill('finmind'),values:{epsBasic:[3.94,3.84,7.41,21.53]} },
  }}));
  let release!:()=>void;
  const current = new Promise<void>(resolve=> { release=resolve; });
  await page.route('**/functions/v1/market-chart**', async route => {
    const args=new URL(route.request().url()).searchParams;
    if (args.get('quotes')?.split(',').includes(symbol)) {
      await current;
      return route.fulfill({json:{asOf:wall.getTime()/1000,results:{[symbol]:daily(true)},errors:{}}});
    }
    return args.get('symbol')===symbol && args.get('interval')==='1d' ? route.fulfill({json:daily(false)}) : route.fallback();
  });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const price=page.getByTestId('header-quote');
  try {
    await expect(page.getByTestId('stock-close-pending')).toHaveText('收盤資料更新中…');
    await expect(price.locator('b')).not.toHaveText('251.5');
    await expect(page.getByTestId('live-time')).toHaveCount(0);
    if (info.project.name === 'desktop-chromium') await page.screenshot({path:info.outputPath('pwa-b15-04-tw-close-loading-600.png')});
  } finally { release(); }
  await expect(price.locator('b')).toHaveText('247.0');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveAttribute('title', /未驗證是否包含零股/);
  await expect(page.getByTestId('stock-close-pending')).toHaveCount(0);
  await expect(page.getByTestId('valuation')).toContainText('TTM6.7');
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByText(/EPS 36.72.*股價資料日 2026-12-15/)).toBeVisible();
});

test('2382: 13:46 shows the 13:12 print and provisional candle until the confirmed closing batch', async ({page}) => {
  const ticker = '2382.TW', day = '2026-12-28', previous = '2026-12-24';
  const time = new Date(day+'T13:46:00+08:00');
  await page.clock.install({time});
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json',r=>r.fulfill({contentType:'application/json',body:calendar}));
  type Phase = 'no-print-time' | 'stale' | 'price-only' | 'range';
  function sample(phase: Phase) {
    const payload = yahooChart(ticker, '1d'), r = payload.chart.result[0]!;
    const final = phase === 'range', close = final ? 295.5 : 286;
    r.timestamp = [stamp(previous,'09:00'),stamp(day,'09:00')];
    Object.assign(r.meta, {symbol:ticker,currency:'TWD',exchangeTimezoneName:'Asia/Taipei',
      regularMarketTime: stamp(day, phase === 'stale' ? '13:12' : '13:30'), regularMarketPrice:phase === 'stale' ? 286 : 295.5,chartPreviousClose:296,
      ...(final ? {atlasLiveSource:'twse-mis'} : {})});
    if (phase === 'no-print-time') Reflect.deleteProperty(r.meta, 'regularMarketTime');
    r.indicators.quote = [{open:[297,290.5],high:[298,final?295.5:294],low:[295,284.5],close:[296,close],volume:[10000,30000]}];
    return payload;
  }
  let phase: Phase = 'no-print-time', closeReads = 0;
  await page.route('**/functions/v1/market-chart**',async route => {
    const q = new URL(route.request().url()).searchParams;
    if (q.has('volumeProfile')) return route.fulfill({status:503,json:{status:'unavailable'}});
    if (q.get('quotes')?.split(',').includes(ticker)) {
      if(q.get('twClose')?.split(',').includes(ticker)) closeReads++;
      return route.fulfill({json:{results:{[ticker]:sample(phase)},errors:{}}});
    }
    return q.get('symbol')===ticker && q.get('interval')==='1d' ? route.fulfill({json:sample('no-print-time')}) : route.fallback();
  });
  await page.goto('./?page=chart&symbol=2382.TW&tf=1D');
  const quote = page.getByTestId('header-quote'), provisional = page.getByTestId('provisional-tw-daily');
  await expect(quote.locator('b')).toHaveText('286.0');
  const compactHeader = await page.locator('.ws-header-compact').isVisible();
  await expect(page.getByTestId('live-time').filter({hasText:'收盤價尚未取得 · 12/28 日線，成交時間未確認'}).last()).toBeAttached();
  if (compactHeader) await expect(page.locator('.ws-live-short:visible')).toHaveText('待收盤價 · 12/28 時間未明');
  else await expect(page.getByText('收盤價尚未取得 · 12/28 日線，成交時間未確認', {exact:true}).filter({visible:true}).last()).toBeVisible();
  await expect.poll(()=>closeReads).toBeGreaterThan(0);
  phase = 'stale';
  await page.clock.fastForward(61_000);
  await expect(page.getByText('收盤價尚未取得 · 13:12 報價', {exact:true}).filter({visible:true}).last()).toBeVisible();
  if (compactHeader) await expect(page.locator('.ws-live-short:visible')).toHaveText('收盤價尚未取得 · 13:12 報價');
  await expect(provisional).toContainText('今日 K 棒暫定');
  const volume = page.getByTestId('stock-volume-forecast').filter({visible:true});
  await expect(volume).toContainText('今日量尚未取得');
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C 286.0');
  await expect.poll(()=>closeReads).toBeGreaterThan(0);
  phase = 'price-only';
  await page.clock.fastForward(61_000);
  await expect(quote.locator('b')).toHaveText('295.5');
  await expect(provisional).toContainText('尚待完整日線（開高低收）');
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C 286.0');
  phase = 'range';
  await page.clock.fastForward(61_000);
  await expect(quote.locator('b')).toHaveText('295.5');
  await expect(provisional).toHaveCount(0);
  await expect(page.getByTestId('ohlc-header').locator('.inspection-token').last()).toHaveText('C 295.5');
  // The drawn series refreshes independently of the frozen backtest snapshot.
  await expect(volume).toContainText('收盤量 30 張');
  const finished = closeReads;
  await page.clock.fastForward(62_000);
  expect(closeReads).toBe(finished);
});

for (const [name, printed] of [['auction stamped 13:30:06', '13:30:06'], ['no auction trade, last trade 13:07', '13:07:00']] as const)
test(`1618 in the evening: ${name} is the closing price once the official row is published`, async ({page}) => {
  const ticker = '1618.TW', day = '2026-12-28', previous = '2026-12-24';
  await page.clock.install({time:new Date(day+'T19:30:00+08:00')});
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json',r=>r.fulfill({contentType:'application/json',body:calendar}));
  // This browser first receives the index it read before the evening publication.
  const older = `Date,Open,High,Low,Close,Volume\n2026-12-23,30.6,31,30.4,30.8,90000\n${previous},30.5,31.1,30.5,30.95,134134\n`;
  const full = older + `${day},30.75,32.8,30.75,32.15,382856\n`;
  await page.route('**/kline-archive/**', r => {
    const url = r.request().url(), rows = url.includes('archive-reload') ? full : older;
    if (!url.includes('/tw/' + ticker)) return r.fulfill({status:404});
    return r.fulfill(url.includes('.json') ? {json:archiveIndexFixture(ticker,{2026:rows})} : {contentType:'text/csv',body:rows});
  });
  const payload = yahooChart(ticker,'1d'), row = payload.chart.result[0]!;
  row.timestamp = [stamp(previous,'09:00'),stamp(day,'09:00')];
  Object.assign(row.meta,{symbol:ticker,currency:'TWD',exchangeTimezoneName:'Asia/Taipei',chartPreviousClose:30.95,
    regularMarketTime:Date.parse(`${day}T${printed}+08:00`)/1000,regularMarketPrice:32.15});
  row.indicators.quote = [{open:[30.5,30.75],high:[31.1,32.8],low:[30.5,30.75],close:[30.95,32.15],volume:[134134,382000]}];
  await page.route('**/functions/v1/market-chart**', r => {
    const q = new URL(r.request().url()).searchParams;
    if (q.get('quotes')?.split(',').includes(ticker)) return r.fulfill({json:{results:{[ticker]:payload},errors:{}}});
    return q.has('volumeProfile') ? r.fulfill({status:503,json:{status:'unavailable'}}) : r.fallback();
  });
  await page.goto(`./?page=chart&symbol=${ticker}&tf=1D`);
  const quote = page.getByTestId('header-quote');
  await expect(quote).toContainText('32.15');
  await expect(quote).toContainText('+3.88%');
  const compactHeader = await page.locator('.ws-header-compact').isVisible();
  if (compactHeader) await expect(page.locator('.ws-live-short:visible')).toHaveText('12/28 收盤');
  else await expect(page.getByText(`已收盤 · 最後成交 12/28 ${printed.slice(0,5)} 台北`,{exact:true}).filter({visible:true}).last()).toBeVisible();
  await expect(page.getByTestId('stock-volume-forecast').filter({visible:true})).toContainText('收盤量 383 張');
  await expect(page.getByText(/收盤價尚未取得|尚待收盤價|待收盤價/)).toHaveCount(0);
  await expect(page.getByTestId('provisional-tw-daily')).toHaveCount(0);
  await expect(page.getByTestId('ohlc-header')).toContainText('C 32.15');
});

test('^TWOII after hours: no quote warning once the archive holds the latest close', async ({page}) => {
  const ticker = '^TWOII', csv = 'Date,Open,High,Low,Close,Volume\n2026-12-23,295,300,293,298,700000\n2026-12-24,298,301,296,299.96,760000\n2026-12-28,299.12,304.45,297.03,302.22,814000\n';
  const open = async (time: string) => {
    await page.clock.install({time:new Date(time)});
    await mockMarketLogin(page);
    await mockSite(page);
    await page.route('**/report/market-calendar.json',r=>r.fulfill({contentType:'application/json',body:calendar}));
    await page.route('**/kline-archive/**', r => r.fulfill(!decodeURIComponent(decodeURIComponent(r.request().url())).includes('/tw/' + ticker) ? {status:404}
      : r.request().url().includes('.json') ? {json:archiveIndexFixture(ticker,{2026:csv})} : {contentType:'text/csv',body:csv}));
    await page.route('**/functions/v1/market-chart**', r => new URL(r.request().url()).searchParams.has('quotes')
      ? r.fulfill({json:{results:{},errors:{}}}) : r.fulfill({status:404,json:{}}));
    await page.goto('./?page=chart&symbol=%5ETWOII&tf=1D');
    await expect(page.getByTestId('header-quote')).toContainText('302.22');
    await expect(page.getByTestId('source-label')).toContainText('即時報價暫時無法取得');
  };
  await open('2026-12-28T20:50:00+08:00');
  await expect(page.getByTestId('archive-availability')).toHaveCount(0);
  await page.clock.setFixedTime(new Date('2026-12-29T10:00:00+08:00'));
  await page.reload();
  await expect(page.getByTestId('archive-availability')).toContainText('顯示至 2026-12-28 收盤');
});

test('Batch 15: verified five-minute closing auction has volume and prior-candle change', async ({page},info) => {
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({width:600,height:900});
  await page.clock.install({time:wall});
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/report/market-calendar.json',r=>r.fulfill({status:200,contentType:'application/json',body:calendar}));
  const feed = {date,symbol:'2603',type:'EQUITY',exchange:'TWSE',market:'TSE'};
  const bars = [[stamp(date,'13:15'),245,9],[stamp(date,'13:20'),245,6],[stamp(date,'13:30'),247,3660]];
  const auction = createFugleIntraday({ claim: async () => true, key: () => 'chart-unit-fixture', now: () => wall.getTime(),
    fetcher: async url => new URL(String(url)).pathname.includes('/ticker/') ? Response.json({ ...feed,
      tradingCurrency:'TWD',securityStatus:'NORMAL',securityType:'01',boardLot:1000 }) : Response.json({ ...feed,timeframe:'5',data:bars.map(([time,price,volume])=>({
        date:new Date(time! * 1000).toISOString(),open:price,high:price,low:price,close:price,volume,
      })) }) });
  await page.route('**/functions/v1/market-chart**',async route=>{
    const q = new URL(route.request().url()).searchParams;
    if (q.get('quotes')?.split(',').includes(symbol)) return route.fulfill({json:{asOf:wall.getTime()/1000,results:{[symbol]:daily(true)},errors:{}}});
    if (q.get('symbol') !== symbol || q.get('interval') !== '5m') return route.fallback();
    const data = yahooChart(symbol,'5m');
    const row=data.chart.result[0]!;
    row.timestamp=[stamp(date,'13:15'),stamp(date,'13:20'),stamp(date,'13:30')];
    row.indicators.quote=[{ open:[245,245,247], high:[245,245,247], low:[245,245,247],close:[245,245,247],volume:[9000,6000,0]}];
    Object.assign(row.meta,{regularMarketTime:stamp(date,'13:30'),regularMarketPrice:247, currentTradingPeriod:{regular:{start:stamp(date,'09:00'),end:stamp(date,'13:30')}}});
    const witnessed = await auction(data,symbol,'5m',{isAdmin:true});
    expect(witnessed.live).toBe(true);
    return route.fulfill({json:witnessed.payload});
  });
  await page.goto(`./?page=chart&symbol=${symbol}&tf=5m`);
  await expect(page.getByTestId('tw-candle-coverage')).toContainText('收盤集合競價 12/15 13:30 台北');
  const chartReadout=page.getByTestId('ohlc-header');
  await expect(chartReadout.locator('.inspection-token').last()).toHaveText('C 247.0');
  await expect(chartReadout.locator('.inspection-change')).toHaveText('+2.0 (+0.82%)');
  const auctionVolume=page.locator('[data-legacy-volume] [data-volume-value]');
  await expect(auctionVolume).toHaveText('3,660 張');
  await expect(auctionVolume).toHaveAttribute('title', /3,660,000 股.*一般整股交易，不含零股/);
  await expect(page.getByTestId('same-time-volume')).toHaveCount(0);
  if (info.project.name === 'desktop-chromium') await page.screenshot({path:info.outputPath('pwa-b15-11-tw-auction-600.png')});
});

test('Batch 15: AAPL same-period ratios share diluted annual EPS and disclose the quarter sum', async ({page}) => {
  await page.clock.install({time:wall});
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/valuation/us.json',r=>r.fulfill({json:{version:1,market:'US',items:{AAPL:{
    epsAnnual:8.99,epsTtm:8.82,annualPeriodEnd:'2026-09-30',asOf:before,source:'Yahoo Finance',fiscalYear:2026,
  }}}}));
  await page.route('**/report/financials/AAPL.json',r=>r.fulfill({json:{version:1,symbol:'AAPL',market:'US',currency:'USD',
    quarterly:{end:['2025-12-27','2026-03-28','2026-06-27','2026-09-30'],fy:[2026,2026,2026,2026],fq:[1,2,3,4],
      src:['sec','sec','sec','yahoo'],values:{epsDiluted:[2.84,2.01,2.02,2.10]},epsQuality:[null,null,null,
        {epsDiluted:'C',epsDilutedEnd:'2026-09-26',epsDilutedFiled:'2026-11-02',epsDilutedSource:'SEC 8-K EX-99.1'}]},
  }}));
  await page.route('**/functions/v1/market-chart**',route=>{
    const q=new URL(route.request().url()).searchParams;
    if (q.get('symbol')!=='AAPL' || q.get('interval')!=='1d') return route.fallback();
    const payload=yahooChart('AAPL','1d');
    const result=payload.chart.result[0]!;
    // The generic fixture ends 10/08. The EPS test uses a 12/14 New York
    // regular close, so provide its actual test candle, not a quote-only gap.
    const prices = result.indicators.quote[0]!;
    result.timestamp.push(Date.parse(`${before}T09:30:00-05:00`)/1000);
    prices.open.push(331); prices.high.push(334); prices.low.push(330);
    prices.close.push(332.87); prices.volume.push(31000000);
    result.meta.regularMarketTime=Date.parse(`${before}T16:00:00-05:00`)/1000;
    result.meta.regularMarketPrice=332.87;
    return route.fulfill({json:payload});
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  const headline = page.getByTestId('header-quote');
  await expect(headline).toHaveAttribute('title', '紐約交易日 2026-12-14 收盤');
  await expect(headline.locator('b')).toHaveText('332.87');
  await expect(page.getByTestId('ohlc-header')).toContainText('C 332.87');
  await expect(page.getByTestId('valuation').locator('dd')).toHaveText(['37.1','37.1']);
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByText(/稀釋 EPS \$8\.98，基本 \$9\.01/)).toContainText('加總 $8.97');
});

test('Batch 17: a loss reads horizontally beside the full company name at workstation and iPad sizes', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockMarketLogin(page);
  await mockSite(page);
  await page.goto('./?page=chart&symbol=MSFT&tf=1D');
  const ttm = page.getByTestId('valuation').locator('dd').last();
  await expect(ttm).toHaveText('虧損');
  await expect(ttm).toHaveCSS('white-space', 'nowrap');
  await expect(ttm).toBeInViewport({ ratio: 1 });
  const company = page.locator('.ws-header .ws-symbol-name');
  await expect(company).toContainText('Microsoft');
  expect(await company.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await page.setViewportSize({ width: 1194, height: 834 });
  await expect(ttm).toHaveCSS('white-space', 'nowrap');
  await expect(ttm).toBeInViewport({ ratio: 1 });
});

// Same quote and candle pair on both screens, using the reported prices.
// The TW OHLC pair is from the 2026/12/30–31 archive; ABR reproduces
// the reported low-price vendor reading, not permanent archive history.
for (const row of [
  { ticker: '2357.TW', open: [792, 792], high: [805, 804], low: [788, 792], close: [800, 801],
    time: ['09:00:00+08:00', '13:30:00+08:00'],
    after: ['801', '1', '+0.13%', 'C 801', '+1 (+0.13%)'] },
  { ticker: 'ABR', open: [.77, .76], high: [.79, .8], low: [.75, .72], close: [.78, .79],
    time: ['09:30:00-05:00', '16:00:00-05:00'],
    after: ['0.7900', '0.0100', '+1.28%', 'O 0.7600 H 0.8000 L 0.7200 C 0.7900', '+0.0100 (+1.28%)'] },
]) {
  test(`Batch 48: ${row.ticker} headline and latest day candle agree`, async ({ page, isMobile }, info) => {
    const symbol = row.ticker, day = '2026-12-31', prev = '2026-12-30';
    const [open, close] = row.time;
    const closeStamp = Date.parse(`${day}T${close}`);
    await page.clock.setFixedTime(new Date(closeStamp + 30 * 60_000));
    if (isMobile) await page.setViewportSize({ width: 390, height: 844 });
    await mockMarketLogin(page);
    await mockSite(page);
    await page.route('**/report/market-calendar.json', r => r.fulfill({ json: JSON.parse(calendar) }));
    await page.route('**/functions/v1/market-chart**', route => {
      const args = new URL(route.request().url()).searchParams;
      const batch = args.get('quotes')?.split(',').includes(symbol);
      if (!batch && (args.get('symbol') !== symbol || args.get('interval') !== '1d')) return route.fallback();
      const payload = yahooChart(symbol, '1d'), series = payload.chart.result[0]!;
      series.timestamp = [prev, day].map(date => Date.parse(`${date}T${open}`) / 1000);
      series.indicators.quote = [{ open: row.open, high: row.high, low: row.low, close: row.close, volume: [2253043, 1721272] }];
      Object.assign(series.meta, {
        regularMarketTime: closeStamp / 1000, regularMarketPrice: row.close[1], chartPreviousClose: row.close[0],
      });
      return route.fulfill({ json: batch ? { asOf: (closeStamp + 30 * 60_000) / 1000, results: { [symbol]: payload }, errors: {} } : payload });
    });
    await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
    const headline = page.getByTestId('header-quote'), legend = page.getByTestId('ohlc-header');
    const [price, change, pct, ohlc, move] = row.after;
    await expect(headline.locator('b')).toHaveText(price!);
    await expect(headline.locator('span').filter({ hasText: pct! })).toHaveText(new RegExp(`^(?:▲ |\\+)${change!.replace('.', '\\.')} \\(${pct!.replace('+', '\\+').replace('.', '\\.')}\\)$`));
    await expect(legend.locator('.inspection-prices')).toContainText(ohlc!);
    await expect(legend.locator('.inspection-change')).toHaveText(move!);
    if (info.project.name === 'mobile-chromium') await page.screenshot({ path: info.outputPath(`${symbol}-after-390.png`) });
  });
}
