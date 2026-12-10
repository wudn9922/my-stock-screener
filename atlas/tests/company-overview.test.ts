import { describe, expect, it } from 'vitest';
import { companyBrief, companyIndustry } from '../src/fundamentals/companyOverview';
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

  it('shares evidence only for the verified ADR and does not invent unknown descriptions', () => {
    expect(companyBrief('TSM')).toBe(companyBrief('2330.TW'));
    expect(companyBrief('AAPL')?.summary).toContain('iPhone');
    expect(companyBrief('AAPL')?.source.href).toMatch(/^https:\/\/www\.sec\.gov\//);
    for (const symbol of ['SPY', '^TWII', '6488.TW', 'UNKNOWN', 'constructor']) expect(companyBrief(symbol)).toBeUndefined();
  });
});
