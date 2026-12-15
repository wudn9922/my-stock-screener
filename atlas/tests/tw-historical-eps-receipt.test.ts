import { describe, expect, it } from 'vitest';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { buildEpsPeriods, epsAt } from '../src/fundamentals/peRiver';
import { periodSourceText, provenanceText } from '../src/ui/financials/financialsView';

const end = ['2024-03-31', '2024-06-30', '2024-09-30', '2024-12-31', '2025-03-31'];
const filed = '2024-11-16';
const sec = (value: string) => Date.parse(value) / 1000;
const copy = (filled: boolean) => ({
  symbol: '7717.TWO', market: 'TW', currency: 'TWD',
  annual: { end: ['2023-12-31'], fy: [2023], src: ['finmind'], values: { epsBasic: [3], epsDiluted: [3] } },
  quarterly: {
    end, src: end.map(() => 'finmind'), fy: [2024, 2024, 2024, 2024, 2025], fq: [1, 2, 3, 4, 1],
    values: {
      epsBasic: [null, filled ? .85 : null, 1, 1, 1], epsDiluted: [null, filled ? .83 : null, 1, 1, 1],
      revenue: [1e6, 2e6, 3e6, 4e6, 5e6],
    },
    fieldSrc: filled ? [null, { epsBasic: 'issuer', epsDiluted: 'issuer', revenue: 'issuer' }, null, null, null] : [],
    epsQuality: filled ? [null, { epsBasicFiled: filed, epsDilutedFiled: filed }, null, null, null] : [],
  },
});

describe('reviewed Taiwanese quarterly EPS at the Atlas financials entry point', () => {
  it('keeps issuer provenance separate from row sources and time-gates the chart', () => {
    const original = parseFinancials(copy(false));
    const repaired = parseFinancials(copy(true));
    expect(original.status).toBe('ok');
    expect(repaired.status).toBe('ok');
    if (original.status !== 'ok' || repaired.status !== 'ok') return;
    expect(repaired.data.quarterly.values.epsBasic[1]).toBe(.85);
    expect(repaired.data.quarterly.values.epsDiluted[1]).toBe(.83);
    expect(repaired.data.quarterly.fieldSrc?.[1]).toEqual({ epsBasic: 'issuer', epsDiluted: 'issuer' });
    expect(periodSourceText(repaired.data.quarterly, 1)).toBe('FinMind ＋ 發行人財報 欄位回補');
    expect(provenanceText(repaired.data, 'quarterly')).toContain('發行人合併財報');
    const before = buildEpsPeriods(original.data);
    const after = buildEpsPeriods(repaired.data);
    expect(after.quarters.find(q => q.end === end[1])).toMatchObject({ availSec: sec(filed), eps: .83 });
    for (let stamp = sec('2024-01-01'); stamp < sec(filed); stamp += 86_400) {
      expect(epsAt(stamp, after)).toEqual(epsAt(stamp, before));
    }
    expect(epsAt(sec('2025-06-15'), after)).toMatchObject({ basis: 'ttm', eps: 3.83 });
  });
});
