import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { eligibleLegacySymbol, parseLegacyIncome, TwLegacyIncomeTable } from '../src/ui/financials/TwLegacyIncome';

const row = { scope: 'consolidated-parent', revenueLabel: '淨收益', incomeLabel: '合併總損益歸屬予母公司股東',
  revenue: 3000000, netIncome: -2000000, epsBasic: null };
const d = { version: 1, symbol: '2882.TW', basis: 'ROC_GAAP', currency: 'TWD',
  filedYtd: { '2012Q4': row }, providerQuarter: {} };

describe('isolated TW historical filing', () => {
  it('does not offer legacy company accounts on US, foreign and fund symbols', () => {
    expect(eligibleLegacySymbol('2330.TW', '台積電')).toBe(true);
    for (const [code, name] of [['AAPL','Apple'],['1234.TWO','公司-KY'],['9151.TW','存託憑證'],['0050.TW','台灣50']])
      expect(eligibleLegacySymbol(code!, name!)).toBe(false);
  });
  it('never accepts a different issue, reporting standard, currency, period or nonfinite number', () => {
    expect(parseLegacyIncome(d, '2330.TW')).toBeNull();
    for (const change of [{ basis: 'IFRS' }, { currency: 'USD' }, { filedYtd: { '2013Q1': row } },
      { providerQuarter: { '2011Q2': row } }, { filedYtd: { '2012Q4': { ...row, netIncome: Infinity } } }])
      expect(parseLegacyIncome({ ...d, ...change }, '2882.TW')).toBeNull();
  });
  it('shows the actual filing scope, units, basis and missing EPS; not a PE or a synthetic quarter', () => {
    const html = renderToStaticMarkup(<TwLegacyIncomeTable data={parseLegacyIncome(d, '2882.TW')!} />);
    for (const text of ['2012 全年', '合併／歸屬母公司', '新台幣百萬元', '基本 EPS 為元', '—', '>3<', '>-2<', '金控', '不與 IFRS 混算'])
      expect(html).toContain(text);
    expect(html).not.toContain('2012Q4 單季');
  });
});
