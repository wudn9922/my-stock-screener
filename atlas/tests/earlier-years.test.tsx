import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { parseFinancials } from '../src/fundamentals/FinancialHistory';
import { buildView } from '../src/ui/financials/financialsView';
import { EarlierYearsSections, earlierNote } from '../src/ui/financials/EarlierYearsSections';

const section = (years: number[], revenue: (year: number) => number) => ({
  end: years.map((year) => `${year}-12-31`), fy: years, src: years.map(() => 'sec'),
  values: { revenue: years.map(revenue), netIncome: years.map((year) => revenue(year) / 10), epsBasic: years.map(() => null) },
});
const cad = { changed: ['currency'], standard: 'us-gaap', currency: 'CAD', annual: section([2013, 2014, 2015], (year) => (year - 2000) * 1e9) };
const file = (earlier?: unknown, extra: object = {}) => {
  const parsed = parseFinancials({
    version: 1, symbol: 'AQN', market: 'US', currency: 'USD', foreignReporter: true,
    annual: section([2016, 2017, 2018], (year) => (year - 1990) * 1e8), quarterly: { end: [], fy: [], fq: [], values: {} },
    split: { adjusted: false, events: [] }, quality: { level: 'good', issues: ['foreign-gaap'] }, ...(earlier ? { earlier } : {}), ...extra,
  });
  if (!('data' in parsed)) throw new Error('fixture');
  return parsed.data;
};
const text = (html: string) => html.replace(/<[^>]+>/g, '');
const render = (history: ReturnType<typeof file>, mode: string) => renderToStaticMarkup(<EarlierYearsSections history={history} mode={mode} />);

describe('older years under another accounting standard or currency', () => {
  it('leaves the series of the file and everything computed from it as it was', () => {
    const plain = file(), withBlock = file([cad]);
    expect(withBlock.annual).toEqual(plain.annual);
    expect(buildView(withBlock, 'annual')).toEqual(buildView(plain, 'annual'));
    expect(plain.earlier).toBeUndefined();
    expect(render(plain, 'table')).toBe('');
  });

  it('compares the older years with each other only', () => {
    const [years] = file([cad]).earlier!;
    expect(years!.history).toMatchObject({ currency: 'CAD', split: { adjusted: true, events: [] } });
    const { revenue } = buildView(years!.history, 'annual').metrics;
    expect(revenue.changes[0]!.value).toBeNull();
    expect(revenue.changes[2]!.value).toBeCloseTo((15 / 14 - 1) * 100, 1);
  });

  it('shows them in their own table and chart with a note and the filed currency', () => {
    const table = text(render(file([cad]), 'table'));
    expect(table).toContain('較早年度 2013–2015');
    expect(table).toContain('2015 年（含）以前以加幣（CAD）申報，不能和之後的年度直接比較；金額照原幣顯示，沒有換算。');
    expect(table).toContain('CAD');
    expect(table).not.toContain('FY2016');
    expect(text(render(file([cad]), 'chart'))).toContain('營收（億 CAD）');      // EPS is blank: the chart opens on revenue
  });

  it('names a change of standard, alone or with the currency', () => {
    const block = (changed: string[], currency: string) => file([{ ...cad, changed, currency }]).earlier![0]!;
    expect(earlierNote(block(['standard'], 'USD'), 2015)).toBe('2015 年（含）以前是美國會計準則（US GAAP），不能和之後的年度直接比較。');
    expect(earlierNote(block(['standard', 'currency'], 'EUR'), 2015)).toContain('是美國會計準則（US GAAP），並以歐元（EUR）申報，');
  });

  it('drops a block that no longer fits the file', () => {
    expect(file([{ ...cad, currency: 'USD' }]).earlier).toBeUndefined();
    expect(file([{ ...cad, changed: ['standard'] }]).earlier).toBeUndefined();
    expect(file([{ ...cad, changed: [] }]).earlier).toBeUndefined();
    expect(file([{ ...cad, annual: section([2015, 2016], () => 1) }]).earlier).toBeUndefined();
    expect(file([cad], { foreignReporter: false }).earlier).toBeUndefined();
    expect(file('x').earlier).toBeUndefined();
  });
});
