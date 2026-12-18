import { beforeEach, expect, it, vi } from 'vitest';
import sessionsFixture from './fixtures/market-calendar.json';
import type { BarResult } from '../src/market-data/MarketDataProvider';
const provider = vi.hoisted(()=>({getBars:vi.fn(),getOlderBars:vi.fn()}));
vi.mock('../src/app/dataSources',()=>({marketProvider:()=>provider}));
vi.mock('../src/market-data/MarketCalendar', async (importOriginal) => {
  const real = await importOriginal<typeof import('../src/market-data/MarketCalendar')>();
  return { ...real, marketCalendar: new real.MarketCalendarStore({ fetcher: async () => Response.json(sessionsFixture) }) };
});
import { loadWeeklyPrices } from '../src/ui/financials/PeRiverCard';
const current: BarResult = {bars:[{time:1767571200,open:100,high:101,low:99,close:100,volume:1000}],
  archive:{lastDate:'2026-01-05',status:'archive'},source:'archive',session:'regular',delayed:true,adjusted:true,priceBasis:'split-adjusted'};
beforeEach(()=>{vi.resetAllMocks();provider.getBars.mockResolvedValue(current);});
it('preserves the existing longer P/E history when archived weekly prices are available',async()=>{
  provider.getOlderBars.mockResolvedValue({...current,bars:[{...current.bars[0]!,time:1736121600},...current.bars]});
  const result=await loadWeeklyPrices('AAPL',new AbortController().signal);
  expect(result.status).toBe('ok');if(result.status==='ok')expect(result.bars).toHaveLength(2);
  expect(provider.getOlderBars).toHaveBeenCalledTimes(1);
});
it('a failed older-period supplement retains the available archived P/E prices',async()=>{
  provider.getOlderBars.mockRejectedValue(new Error('Yahoo 502'));
  const result=await loadWeeklyPrices('AAPL',new AbortController().signal);
  expect(result.status).toBe('ok');if(result.status==='ok')expect(result.bars).toHaveLength(1);
});
it('leaves the original non-archive P/E provider flow unchanged',async()=>{
  provider.getBars.mockResolvedValue({...current,archive:undefined});
  expect((await loadWeeklyPrices('AAPL',new AbortController().signal)).status).toBe('ok');
  expect(provider.getOlderBars).not.toHaveBeenCalled();
});

it('binds the weekly price loader to the actual holiday-week close, not the retrieval or bucket time', async () => {
  const time = Date.parse('2026-12-21T00:00:00Z') / 1000;
  const asOf = Date.parse('2026-12-28T21:00:00Z') / 1000;
  provider.getBars.mockResolvedValue({ ...current, archive: undefined, asOf, bars: [{ ...current.bars[0]!, time }] });
  const result = await loadWeeklyPrices('AAPL', new AbortController().signal);
  expect(result).toMatchObject({ status: 'ok', asOfSec: asOf, bars: [
    { time, close: 100, observedAt: Date.parse('2026-12-24T18:00:00Z') / 1000 },
  ] });
});
