import { readFileSync } from 'node:fs';
import { describe, expect, it, vi } from 'vitest';
import { companyIndustry } from '../src/fundamentals/companyOverview';
import { COMPANY_OVERVIEW_MAX_BYTES, createCompanyBriefLoader } from '../src/fundamentals/companyBriefLoader';
import { parseUniverse } from '../src/report/universe';

const parsed = parseUniverse({
  fields: ['symbol', 'name', 'close', 'sector', 'industry'],
  markets: {
    TW: { rows: [['6488.TWO', '環球晶', 325, null, '半導體業']] },
    US: { rows: [['AAPL', 'Apple', 200, 'Technology', 'Consumer Electronics'], ['JPM', 'JPMorgan', 200, 'Finance', null]] },
  },
});

describe('company overview', () => {
  it('uses the exact listed symbol and market and distinguishes sector-only data', () => {
    expect(parsed.status).toBe('ok');
    if (parsed.status !== 'ok') throw new Error('Invalid fixture');
    expect(companyIndustry(parsed.universe, '6488.TWO', 'TW')).toEqual({ value: '半導體業', source: '櫃買中心', sectorOnly: false });
    expect(companyIndustry(parsed.universe, '6488.TW', 'TW')).toBeNull();
    expect(companyIndustry(parsed.universe, 'AAPL', 'TW')).toBeNull();
    expect(companyIndustry(parsed.universe, 'JPM', 'US')).toEqual({ value: 'Finance', source: 'Nasdaq', sectorOnly: true });
  });

  const source = readFileSync(new URL('../public/company-overview/us.json', import.meta.url), 'utf8');
  const directory = JSON.parse(source);
  const response = (data: unknown) => new Response(JSON.stringify(data));
  const mock = (data: unknown) => vi.fn(async () => response(data));

  it('keeps all ten editorial entries and shares SEC issuer evidence across aliases', async () => {
    expect(Buffer.byteLength(source)).toBeLessThanOrEqual(COMPANY_OVERVIEW_MAX_BYTES);
    expect(Object.keys(directory.issuers).length + Object.keys(directory.legacyTaiwan).length).toBe(10);
    const fetcher = mock(directory);
    const load = createCompanyBriefLoader(fetcher, '/my-stock-screener/atlas/');
    const [adr, local, apple] = await Promise.all([load('TSM'), load('2330.TW'), load('AAPL')]);
    expect(adr).toEqual(local);
    expect(adr?.source.label).toBe('台積電 2025 年報');
    expect(apple?.summary).toContain('iPhone');
    expect(apple?.source.label).toBe('年報（Form 10-K，2026-11-03）');
    expect((await load('6488.TWO'))?.source.label).toBe('環球晶圓公司簡介');
    for (const symbol of ['SPY', '^TWII', '6488.TW', 'UNKNOWN', 'constructor']) expect(await load(symbol)).toBeUndefined();
    expect(fetcher).toHaveBeenCalledExactlyOnceWith('/my-stock-screener/atlas/company-overview/us.json');
  });

  it('uses an exact issuer-reviewed Taiwan filing and no SEC or Taiwan alias guess', async () => {
    const fetcher = mock(directory);
    const load = createCompanyBriefLoader(fetcher);
    expect((await load('9933.TW'))?.summary).toContain('建造工廠');
    expect((await load('9933.TW'))?.source.href).toBe('https://www.ctci.com/www/ctci2022/upload/page/PG1304-F1.pdf#page=107');
    expect(await load('9933.TWO')).toBeUndefined();
    const swapped = { ...directory, taiwan: { '9933.TW': { ...directory.taiwan['9933.TW'], href: directory.issuers['320193'].href } } };
    expect(await createCompanyBriefLoader(mock(swapped))('9933.TW')).toBeUndefined();
  });

  it('fetches only the matching CIK shard and rejects a mismatched SEC source', async () => {
    const wrong = { ...directory.issuers['320193'], href: directory.issuers['1065280'].href };
    const fetcher = vi.fn(async (url: RequestInfo | URL) => String(url).endsWith('us.json')
      ? response({ version: 1, sharded: true, symbols: { AAPL: '320193' } })
      : response({ version: 1, issuers: { '320193': wrong } }));
    const load = createCompanyBriefLoader(fetcher, '/');
    expect(await load('UNKNOWN')).toBeUndefined();
    expect(await load('AAPL')).toBeUndefined();
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(['/company-overview/us.json', '/company-overview/us-93.json']);
  });

  it('returns no brief for bad responses and rejects oversized UTF-8 even without a length header', async () => {
    const large = { ...directory, padding: '字'.repeat(110_000) };
    expect(JSON.stringify(large).length).toBeLessThan(COMPANY_OVERVIEW_MAX_BYTES);
    expect(await createCompanyBriefLoader(mock(large))('AAPL')).toBeUndefined();
    expect(await createCompanyBriefLoader(async () => new Response('', { status: 503 }))('AAPL')).toBeUndefined();
    expect(await createCompanyBriefLoader(async () => new Response('not json'))('AAPL')).toBeUndefined();
  });
});
