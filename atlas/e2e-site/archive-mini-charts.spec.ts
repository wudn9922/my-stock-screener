import { test } from '../e2e-support/test';
import { expect } from '@playwright/test';
import { clock, archives, manualList, live } from './archive-fixture';
import { mockSite } from './mocks';
import { mockDeviceAccount } from './account-fixture';

test('C5 chart review subscribes only visible charts, reuses quotes on return, and refreshes after five minutes',async({page},info)=>{
  await page.clock.install({time:new Date(+clock-60_000)});
  await page.clock.pauseAt(clock);
  await mockDeviceAccount(page);await mockSite(page);
  const symbols=Array.from({length:12},(_,i)=>`M${i}`);
  await archives(page,symbols);const {batches,dailyFiveYears}=await live(page);
  await page.goto('./?page=watchlist');
  // The initial shell uses animation frames for hydration. Drive only virtual
  // time until it has mounted; do not let wall time advance the quote clock.
  await expect.poll(async()=>{
    await page.clock.fastForward(100);
    return page.getByRole('region',{name:'自選行情'}).isVisible();
  }).toBe(true);
  await manualList(page,symbols);await expect(page.locator('.wb-row')).toHaveCount(12);
  // The board registers its quote batch on a short timer after the viewport observer fires.
  await expect.poll(async()=>{
    await page.clock.fastForward(250);
    // A request alone does not prime the cache. Drive pending UI callbacks until
    // the board reports consuming the fixture, before switching subscribers.
    return batches.some(batch=>batch.includes('M0')) && await page.getByTestId('board-live-time').isVisible();
  }).toBe(true);
  const chartBatchesStart=batches.length;
  await page.getByRole('button',{name:/連續看全部股票圖表/}).click();
  const cards=page.locator('.stock-chart-card');await expect(cards).toHaveCount(12);
  await expect(cards.first().locator('.mini-chart')).toHaveAttribute('data-status','ready');
  await page.clock.fastForward(61_000);
  const countFirst=()=>batches.filter(batch=>batch.includes('M0')).length;
  expect(countFirst()).toBe(1);
  await cards.last().evaluate(card=>card.scrollIntoView({block:'end',behavior:'instant'}));
  await expect(cards.last()).toBeInViewport();
  await expect(cards.last().locator('.mini-chart')).toHaveAttribute('data-status','ready');
  await expect(cards.first()).not.toBeInViewport();
  await cards.first().evaluate(card=>card.scrollIntoView({block:'start',behavior:'instant'}));
  await expect(cards.first()).toBeInViewport();
  await expect(cards.first().locator('.mini-chart')).toHaveAttribute('data-status','ready');
  // History can already be ready while the viewport observer is re-subscribing.
  // Let the immediate subscription timer run, and verify that it reused the first quote.
  await page.clock.fastForward(1_000);
  // Keep the browser clock frozen. Observe the whole real-time interval so an async
  // early request cannot slip through an immediately successful count assertion.
  const started = performance.now();
  await expect.poll(()=>({count:countFirst(), observed:performance.now()-started>=500}))
    .toEqual({count:1,observed:true});
  // One advance takes the already-armed periodic poll across the five-minute boundary.
  await page.clock.fastForward(240_000);
  await expect.poll(countFirst).toBe(2);
  expect(batches.slice(chartBatchesStart).every(batch=>batch.length<8)).toBe(true); // only viewport charts, never all twelve
  expect(dailyFiveYears).toEqual([]);
  await page.screenshot({path:info.outputPath('live-chart-review.png')});
});
