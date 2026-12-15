import { createFugleIntraday } from '../../supabase/functions/market-chart/fugle';
import { readFileSync } from 'node:fs';
import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { mockMarketLogin } from './account-fixture';
import { mockSite, yahooChart } from './mocks';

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
    await expect(price).not.toContainText('251.50');
    await expect(page.getByTestId('live-time')).toHaveCount(0);
    if (info.project.name === 'desktop-chromium') await page.screenshot({path:info.outputPath('pwa-b15-04-tw-close-loading-600.png')});
  } finally { release(); }
  await expect(price).toContainText('247.00');
  await expect(page.locator('[data-legacy-volume] [data-volume-value]')).toHaveAttribute('title', /未驗證是否包含零股/);
  await expect(page.getByTestId('stock-close-pending')).toHaveCount(0);
  await expect(page.getByTestId('valuation')).toContainText('TTM6.7');
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByText(/EPS 36.72.*股價資料日 2026-12-15/)).toBeVisible();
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
  await expect(chartReadout).toContainText('C 247.00');
  await expect(chartReadout).toContainText('+2.00 (+0.82%)');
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
    payload.chart.result[0]!.meta.regularMarketTime=Date.parse(`${before}T16:00:00-05:00`)/1000;
    payload.chart.result[0]!.meta.regularMarketPrice=332.87;
    return route.fulfill({json:payload});
  });
  await page.goto('./?page=chart&symbol=AAPL&tf=1D');
  await expect(page.getByTestId('valuation').locator('dd')).toHaveText(['37.1','37.1']);
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByText(/稀釋 EPS \$8\.98，基本 \$9\.01/)).toContainText('加總 $8.97');
});

test('Batch 17: ORCL 5m chart separates a newer regular quote from an untraded zero-volume row', async ({ page }) => {
  const ticker = 'ORCL', open = Date.parse('2026-12-16T14:30:00Z') / 1000;
  const tail = Date.parse('2026-12-16T16:15:00Z') / 1000;
  const tradeStamp = tail + 75;
  const now = new Date((tradeStamp + 15) * 1000);
  await page.clock.install({ time: now });
  await mockMarketLogin(page);
  await mockSite(page);
  const daily = yahooChart(ticker, '1d');
  const dailyResult = daily.chart.result[0]!;
  dailyResult.timestamp = [open - 86400, open];
  dailyResult.meta.regularMarketTime = tradeStamp;
  dailyResult.meta.regularMarketPrice = 109.14;
  dailyResult.indicators.quote[0] = { open: [109,109.13], high: [110,109.14], low: [108,109.09], close: [109.01,109.14], volume: [100000,9850] };
  const bars = yahooChart(ticker, '5m');
  const series = bars.chart.result[0]!;
  series.timestamp = [tail - 600, tail - 300, tail];
  series.meta.regularMarketTime = tradeStamp;
  series.meta.regularMarketPrice = 109.14;
  series.indicators.quote[0] = { open: [109.07,109.11,109.05], high: [109.09,109.12,109.05], low: [109.00,109.09,109.05], close: [109.08,109.1,109.05], volume: [350,450,0] };
  await page.route('**/functions/v1/market-chart**', route => {
    const args = new URL(route.request().url()).searchParams;
    if (args.get('quotes')?.split(',').includes(ticker))
      return route.fulfill({ json: { asOf: now.getTime()/1000, results: { [ticker]: daily }, errors: {} } });
    if (args.get('symbol') === ticker) return route.fulfill({ json: args.get('interval') === '5m' ? bars : daily });
    return route.fallback();
  });
  await page.goto(`./?page=chart&symbol=${ticker}&tf=5m`);
  const legend = page.getByTestId('ohlc-header');
  await expect(page.getByTestId('header-quote')).toContainText('109.14');
  await expect(legend).toContainText(/最近成交 K 棒 .*台北.*C 109\.10/);
  await expect(legend).toContainText('盤中報價 109.14（非 K 棒）');
  await expect(legend).not.toContainText('C 109.05');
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
