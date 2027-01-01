import './b46-profit-quality.scenario';
import './b45-tw-pe.scenario';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { buildReport, directory, mockSite } from './mocks';
import { readFileSync } from 'node:fs';

function fixture(market: 'TW' | 'US', count = 6) {
  const report = buildReport(20);
  const group = (report.groups as { key: string; market: string; items: unknown[] }[]).find(group => group.market === market)!;
  const symbols = Array.from({ length: count }, (_, index) => market === 'TW' ? `${5000 + index}.TW` : `PE${index}`);
  group.items = symbols.map((symbol, index) => ({ symbol, name: `本益比測試 ${index}`, status: 'matched', close: 100, changePct: 1,
    maList: [20], maValues: { 20: 90 }, asOf: report.reportDate, metrics: { volumeAvg20: index === 1 ? 50000 : 100000 } }));
  const valuation = { version: 1, market, items: Object.fromEntries(symbols.filter((_, index) => index !== 4).map(symbol => {
    const slot = symbols.indexOf(symbol);
    const multiple = slot === 0 ? 10 : slot === 1 ? 20 : slot === 5 || slot === count - 1 ? 15 : 50;
    return [symbol, market === 'TW'
      ? { epsTtm: slot === 3 ? null : 100 / multiple, epsAnnual: 20, exchangePeTtm: slot === 3 ? null : multiple, source: 'TWSE' }
      : { epsTtm: slot === 3 ? -1 : slot === 5 ? null : 100 / multiple, epsAnnual: slot === 5 ? 100 / multiple : 20, source: 'Yahoo Finance' }];
  })) };
  return { report, group, symbols, valuation };
}

async function setup(page: Page, data: ReturnType<typeof fixture>) {
  await mockSite(page, { report: data.report });
  await page.route(`**/atlas/valuation/${data.valuation.market.toLowerCase()}.json`, route => route.fulfill({ json: data.valuation }));
}

test('a visible row distinguishes pending P/E from a confirmed missing value', async ({ page }) => {
  const data = fixture('US');
  await mockSite(page, { report: data.report });
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/atlas/valuation/us.json', async route => {
    await pending;
    return route.fulfill({ json: data.valuation });
  });
  await page.goto(`./?page=screener&group=${data.group.key}`);
  const available = page.locator('.screener-row', { hasText: 'PE0' }).locator('.row-pe');
  const missing = page.locator('.screener-row', { hasText: 'PE4' }).locator('.row-pe');
  try {
    await expect(available).toHaveAttribute('title', '本益比載入中');
    await expect(available.locator('.row-pe-none')).toHaveText('…');
    await expect(available).toContainText('本益比載入中');
  } finally {
    release();
  }
  await expect(available.locator('.pe-value')).toHaveText('10.0');
  await expect(missing).toHaveAttribute('title', '暫無 EPS 資料');
  await expect(missing.locator('.row-pe-none')).toHaveText('—');
});
test('[VALUATION-BASIS] labels positive TTM beside an annual loss without changing P/E filtering', async ({ page }) => {
  await mockDeviceAccount(page);
  const data = fixture('US', 3);
  const [annualLoss, annualFallback, ttmLoss] = data.group.items as { symbol: string }[];
  annualLoss!.symbol = 'AAME';
  const items = {
    AAME: { epsTtm: 100 / 4.4, epsAnnual: -1, fiscalYear: 2024, source: 'Yahoo Finance' },
    [annualFallback!.symbol]: { epsTtm: null, epsAnnual: 20, fiscalYear: 2024, source: 'Yahoo Finance' },
    [ttmLoss!.symbol]: { epsTtm: -1, epsAnnual: 20, fiscalYear: 2024, source: 'Yahoo Finance' },
  };
  await setup(page, { ...data, valuation: { ...data.valuation, items } });
  await page.goto(`./?page=screener&group=${data.group.key}`);
  const aame = page.locator('.screener-row', { hasText: 'AAME' });
  const aamePe = aame.locator('.row-pe');
  const description = '近四季本益比：4.4；2024 年度本益比：虧損，不適用';
  await expect(aamePe).toHaveAttribute('title', description);
  await expect(aamePe.locator('.pe-value')).toHaveText('4.4');
  await expect(aamePe.locator('.pe-basis')).toBeVisible();
  await expect(aamePe.locator('.pe-basis')).toHaveText('近四季');
  await expect(aamePe.locator('.pe-other-basis')).toBeVisible();
  await expect(aamePe.locator('.pe-other-basis')).toHaveText('年度虧損');
  await expect(aame).toHaveAccessibleName(new RegExp(description));

  const annualPe = page.locator('.screener-row', { hasText: annualFallback!.symbol }).locator('.row-pe');
  await expect(annualPe.locator('.pe-basis')).toHaveText('年度');
  await expect(annualPe).toHaveAttribute('title', '近四季本益比：暫無資料；2024 年度本益比：5.0');
  const negativeTtm = page.locator('.screener-row', { hasText: ttmLoss!.symbol }).locator('.row-pe');
  await expect(negativeTtm.locator('.pe-basis')).toHaveText('近四季');
  await expect(negativeTtm.locator('.pe-loss')).toHaveText('虧損');
  await expect(negativeTtm).toHaveAttribute('title', '近四季本益比：虧損，不適用；2024 年度本益比：5.0');

  await page.goto(`./?page=screener&group=${data.group.key}&f=pe::5`);
  await expect(page.locator('.screener-row')).toHaveCount(2);
  await expect(aamePe.locator('.pe-value')).toHaveText('4.4');
  await expect(annualPe.locator('.pe-value')).toHaveText('5.0');
  await expect(negativeTtm).toHaveCount(0);
});

test('[VALUATION-BASIS] US TTM sign evidence agrees across filtering, chart and financials', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-10-08T18:00:00Z')); // Regular session of the mocked market bars.
  await mockDeviceAccount(page);
  await mockMarketLogin(page);
  const data = fixture('US', 3);
  const rows = data.group.items as { symbol: string }[];
  rows[0]!.symbol = 'FLY';
  rows[1]!.symbol = 'AMBQ';
  rows[2]!.symbol = 'NVDA';
  const sign = { periodEnd: '2026-09-30', status: 'unavailable', reason: 'source-quality', yahooEps: .69 };
  const quote = { source: 'Yahoo Finance', epsAnnual: 20, fiscalYear: 2025, asOf: '2026-10-08' };
  const items = {
    FLY: { ...quote, epsTtm: null, ttmSign: sign },
    AMBQ: { ...quote, epsTtm: -1.69, ttmSign: { ...sign, status: 'verified', reason: 'opposite-sign', yahooEps: .06 } },
    NVDA: { ...quote, epsTtm: 20 },
  };
  await setup(page, { ...data, valuation: { ...data.valuation, items } });
  await page.route('**/atlas/symbols/directory.json', route => route.fulfill({ json: {
    ...directory, items: [...directory.items, ['FLY', 'Firefly Aerospace', 'NASDAQ'], ['AMBQ', 'Ambiq Micro', 'NYSE']],
  } }));
  const history = JSON.parse(readFileSync(new URL('../tests/fixtures/financials/us-full.json', import.meta.url), 'utf8'));
  // The financials fixture alone can show a positive historical current point.
  // Its current headline must respect the same sign decision as the chart header.
  await page.route('**/report/financials/FLY.json', route => route.fulfill({ json: { ...history, symbol: 'FLY' } }));
  await page.goto(`./?page=screener&group=${data.group.key}`);
  const fly = page.locator('.screener-row', { hasText: 'FLY' }).locator('.row-pe');
  await expect(fly).toHaveAttribute('title', '近四季 EPS 來源不一致');
  await expect(fly.locator('.row-pe-none')).toHaveText('—');
  await expect(page.locator('.screener-row', { hasText: 'AMBQ' }).locator('.row-pe .pe-loss')).toHaveText('虧損');
  await page.goto(`./?page=screener&group=${data.group.key}&f=pe::20`);
  await expect(page.locator('.screener-row')).toHaveCount(1);
  await expect(page.locator('.screener-row')).toContainText('NVDA');

  await page.goto('./?page=chart&symbol=FLY&tf=1D');
  await expect(page.getByTestId('header-quote').locator('b')).not.toHaveText('—');
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByRole('region', { name: '本益比說明', exact: true })).toContainText('近四季 EPS 來源不一致');
  await expect(page.getByTestId('valuation').locator('div').filter({ hasText: 'TTM' }).locator('dd')).toHaveText('—');

  await page.goto('./?page=financials&symbol=FLY&part=valuation');
  const river = page.locator('details[data-group="pe-river"] > summary');
  await expect(river).toContainText('近四季本益比：—（近四季 EPS 來源不一致）');
});

for (const market of ['TW', 'US'] as const) {
  test(`${market}: P/E range previews, validates, shares, combines, persists and saves as a watchlist`, async ({ page }, info) => {
    await mockDeviceAccount(page);
    const data = fixture(market);
    await setup(page, data);
    await page.goto(`./?page=screener&group=${data.group.key}`);
    await expect(page.locator('.screener-row')).toHaveCount(6);
    if (market === 'TW') {
      const missingPe = page.locator('.screener-row', { hasText: '5003' }).locator('.row-pe');
      await expect(missingPe).toHaveAttribute('title', '近四季 EPS 資料不足');
      await expect(missingPe).toContainText('—');
      await expect(missingPe).not.toContainText('虧損');
    }
    await page.getByRole('button', { name: '篩選條件', exact: true }).click();
    const sheet = page.getByRole('dialog', { name: '篩選條件' });
    await sheet.getByRole('navigation', { name: '篩選分類' }).getByRole('button', { name: '基本面', exact: true }).click();
    const pe = sheet.getByRole('region', { name: '本益比', exact: true });
    await expect(pe.getByRole('button', { name: '不限', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await pe.getByRole('button', { name: '≤20 倍', exact: true }).click();
    const lower = pe.getByRole('textbox', { name: '本益比下限（倍）' });
    const upper = pe.getByRole('textbox', { name: '本益比上限（倍）' });
    await lower.fill('10');
    await expect(sheet.getByRole('button', { name: '套用（3 檔）' })).toBeEnabled();
    await upper.fill('5');
    await expect(pe.getByRole('alert')).toContainText('下限不可大於上限');
    await expect(sheet.getByRole('button', { name: '套用（請修正條件）', exact: true })).toBeDisabled();
    await expect(sheet.getByRole('button', { name: /套用.*檔/ })).toHaveCount(0);
    await expect(sheet.locator('.fs-selection')).toContainText('上一次有效條件');
    await upper.fill('20');
    await expect(sheet.locator('.fs-selection')).not.toContainText('上一次有效條件');
    const original = page.viewportSize()!;
    for (const width of [320, 390]) {
      await page.setViewportSize({ width, height: 844 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    }
    await page.screenshot({ path: info.outputPath(`pe-${market.toLowerCase()}-390.png`) });
    await page.setViewportSize(original);
    await sheet.getByRole('button', { name: '套用（3 檔）' }).click();
    expect(new URL(page.url()).searchParams.get('f')).toBe('pe:10:20');
    await expect(page.locator('.screener-row')).toHaveCount(3);
    for (const index of [0, 1, 5]) await expect(page.locator('.screener-row', { hasText: data.symbols[index]!.replace(/\.TW$/, '') })).toBeVisible();
    await page.reload();
    await expect(page.locator('.screener-row')).toHaveCount(3);
    await page.getByRole('button', { name: /篩選條件/ }).click();
    await expect(lower).toHaveValue('10');
    await expect(upper).toHaveValue('20');
    await lower.fill('15');
    await sheet.getByRole('button', { name: '關閉篩選', exact: true }).click();
    expect(new URL(page.url()).searchParams.get('f')).toBe('pe:10:20');
    await page.getByRole('button', { name: /篩選條件/ }).click();
    await expect(lower).toHaveValue('10');
    await sheet.getByRole('navigation', { name: '篩選分類' }).getByRole('button', { name: /^全部條件/ }).click();
    await sheet.getByRole('region', { name: /20 日平均成交量/ }).getByRole('button', { name: market === 'TW' ? '≥100 張' : '≥100,000 股', exact: true }).click();
    await sheet.getByRole('button', { name: '套用（2 檔）' }).click();
    expect(new URL(page.url()).searchParams.get('f')).toBe('vol:100000;pe:10:20');
    const filteredUrl = page.url();
    await page.getByRole('button', { name: '存成自選清單', exact: true }).click();
    await page.getByRole('textbox', { name: '自選清單名稱' }).fill(`本益比 ${market}`);
    await page.getByRole('button', { name: '儲存並追蹤清單' }).click();
    await expect(page).toHaveURL(/page=watchlist&list=/);
    // The tracked names render before the daily rows and quote batch. Leaving
    // immediately can cancel their HTTPS fixtures before requestfinished.
    const expectSavedQuotes = async () => {
      await expect(page.locator('.wb-rows .wb-quote-date')).toHaveCount(2);
      await expect(page.getByTestId('board-live-time')).toBeVisible();
    };
    await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText('本益比 10～20 倍');
    await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText(data.symbols[0]!.replace(/\.TW$/, ''));
    await expectSavedQuotes();
    await page.reload();
    await expect(page.getByRole('region', { name: '清單追蹤結果' })).toContainText(data.symbols[5]!.replace(/\.TW$/, ''));
    await expectSavedQuotes();
    await page.goto(`./?page=screener&group=${data.group.key}`);
    await expect(page.locator('.screener-row')).toHaveCount(6);
    expect(new URL(page.url()).searchParams.get('f')).toBeNull();
    await page.goto(filteredUrl);
    await expect(page.locator('.screener-row')).toHaveCount(2);
    await page.getByRole('button', { name: /移除條件：本益比/ }).click();
    expect(new URL(page.url()).searchParams.get('f')).toBe('vol:100000');
    await page.getByRole('button', { name: /篩選條件/ }).click();
    await expect(lower).toHaveValue(''); await expect(upper).toHaveValue('');
    await pe.getByRole('button', { name: '≤10 倍', exact: true }).click();
    await sheet.getByRole('button', { name: '重設', exact: true }).click();
    await expect(lower).toHaveValue(''); await expect(upper).toHaveValue('');
    await sheet.getByRole('button', { name: '套用（6 檔）' }).click();
    await expect(page.locator('.screener-row')).toHaveCount(6);
    expect(new URL(page.url()).searchParams.has('f')).toBe(false);
  });
}

test('P/E filters every source row, including a match outside the virtualized viewport', async ({ page }) => {
  const data = fixture('US', 90);
  await setup(page, data);
  await page.goto(`./?page=screener&group=${data.group.key}`);
  await expect(page.locator('.result-count')).toHaveText('90 檔');
  await expect(page.locator('.screener-row', { hasText: 'PE89' })).toHaveCount(0);
  await page.goto(`./?page=screener&group=${data.group.key}&f=pe:10:20`);
  await expect(page.locator('.screener-row', { hasText: 'PE89' })).toBeVisible();
  await expect(page.locator('.result-count')).toHaveText('4 / 90 檔');
});

test('missing P/E file shows an explicit error, never an unfiltered result; removing the condition recovers', async ({ page }) => {
  const data = fixture('US');
  await setup(page, data);
  await page.route('**/atlas/valuation/us.json', route => route.fulfill({ status: 404, body: '' }));
  await page.goto(`./?page=screener&group=${data.group.key}&f=pe::20`);
  await expect(page.getByRole('alert').filter({ hasText: '本益比資料尚未產生或暫時無法取得' })).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await page.getByRole('button', { name: /移除條件：本益比/ }).click();
  await expect(page.locator('.screener-row')).toHaveCount(6);
});

test('a delayed US valuation never leaks into Taiwan results after switching markets', async ({ page }) => {
  const us = fixture('US'), tw = fixture('TW');
  (us.report.groups as { key: string; items: unknown[] }[]).find(group => group.key === tw.group.key)!.items = tw.group.items;
  await setup(page, us);
  await page.route('**/atlas/valuation/tw.json', route => route.fulfill({ json: tw.valuation }));
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/atlas/valuation/us.json', async route => { await pending; await route.fulfill({ json: us.valuation }); });
  try {
    await page.goto(`./?page=screener&group=${us.group.key}&f=pe::20`);
    await expect(page.getByText('載入本益比資料…', { exact: true })).toBeVisible();
    await expect(page.locator('.screener-row')).toHaveCount(0);
    // Phone and tablet show one market's chips at a time; the 台股｜美股 switch brings up the Taiwan row.
    if (page.viewportSize()!.width < 1100) await page.getByRole('group', { name: '市場', exact: true }).getByRole('button', { name: '台股', exact: true }).click();
    await page.locator('.chip-row').first().getByRole('button', { name: /^全市場潛伏/ }).click();
    await expect(page.locator('.screener-row')).toHaveCount(6);
    await page.getByRole('button', { name: /篩選條件/ }).click();
    const sheet = page.getByRole('dialog', { name: '篩選條件' });
    await sheet.getByRole('region', { name: '本益比', exact: true }).getByRole('button', { name: '≤10 倍', exact: true }).click();
    await sheet.getByRole('button', { name: '套用（1 檔）' }).click();
    const response = page.waitForResponse('**/atlas/valuation/us.json');
    release(); await response;
    await expect(page.locator('.screener-row')).toHaveCount(1);
    await expect(page.locator('.screener-row')).toContainText('5000');
    await expect(page.locator('.screener-row .row-pe')).toContainText('10.0');
    expect(new URL(page.url()).searchParams.get('f')).toBe('pe::10');
  } finally { release(); }
});

const valuationCases = [
  { token: 'pe::20', path: 'us.json', region: '本益比', preset: '≤20 倍', upper: '本益比上限（倍）',
    pending: '本益比載入中…', error: '本益比資料無法取得', loadingTitle: '載入本益比資料…',
    errorTitle: '本益比資料尚未產生或暫時無法取得', chip: '本益比' },
  { token: 'per::30', path: 'pe-river-us.json', region: '本益比河流分位', preset: '低於 P30', upper: '河流分位上限',
    pending: '河流分位載入中…', error: '河流分位資料無法取得', loadingTitle: '載入本益比河流資料…',
    errorTitle: '本益比河流資料尚未產生或暫時無法取得', chip: '河流分位' },
] as const;

function deferredResponse() {
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  return { pending, release };
}

async function valuationFailsafeFixture(page: Page, source: typeof valuationCases[number]) {
  await mockDeviceAccount(page);
  const data = fixture('US');
  await setup(page, data);
  const river = { version: 1, market: 'US', generatedAt: '2026-11-07T00:00:00Z',
    priceThrough: data.report.reportDate, basis: 'test',
    items: Object.fromEntries(data.symbols.flatMap((symbol, index) =>
      index === 4 ? [] : [[symbol, [[5, 25, 50, 80, 0, 15][index], 0]]])) };
  await page.route('**/atlas/valuation/pe-river-us.json', route => route.fulfill({ json: river }));
  const first = deferredResponse(), retry = deferredResponse();
  let phase: 'first' | 'error' | 'retry' | 'valid' = 'first';
  await page.route(`**/atlas/valuation/${source.path}`, async route => {
    const current = phase;
    if (current === 'first') await first.pending;
    if (current === 'retry') await retry.pending;
    if (current === 'first' || current === 'error') return route.fulfill({ status: 404, body: '' });
    return route.fulfill({ json: source.token.startsWith('pe:') ? data.valuation : river });
  });
  return {
    url: `./?page=screener&group=${data.group.key}`,
    fail: () => { phase = 'error'; first.release(); },
    startRetry: () => { phase = 'retry'; },
    recover: () => { phase = 'valid'; retry.release(); },
    releaseAll: () => { first.release(); retry.release(); },
  };
}

const saveButton = (page: Page) => page.getByRole('button', { name: '存成自選清單', exact: true, includeHidden: true });
const csvButton = (page: Page) => page.getByRole('button', { name: '匯出 CSV', exact: true, includeHidden: true });
const saveSubmit = (page: Page) => page.getByRole('button', { name: '儲存並追蹤清單', includeHidden: true });
const chartToggle = (page: Page) => page.locator('.screener-page .screener-chart-toggle');

async function expectValuationActionsBlocked(page: Page) {
  await expect(saveButton(page)).toBeDisabled();
  await expect(csvButton(page)).toBeDisabled();
  await expect(saveSubmit(page)).toHaveCount(0);
  await expect(chartToggle(page)).toHaveCount(0);
}

async function expectValuationActionsReady(page: Page) {
  await expect(saveButton(page)).toBeEnabled();
  await expect(csvButton(page)).toBeEnabled();
  await expect(chartToggle(page)).toBeVisible();
}

async function expectAppliedValuationBlocked(page: Page, status: string, title: string) {
  await expect(page.locator('.result-count')).toHaveText(status);
  const chips = page.getByRole('group', { name: '已套用的篩選條件' });
  await expect(chips.locator('.active-filters-count')).toHaveText('估值條件尚未驗證');
  await expect(chips).not.toContainText('符合 0');
  await expect(page.getByText(title, { exact: true }).first()).toBeVisible();
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(page.locator('.screener-charts')).toHaveCount(0);
  await expectValuationActionsBlocked(page);
}

/** Simulate same-page history navigation, without remounting an already-open form. */
async function applyValuationUrl(page: Page, token: string) {
  await page.evaluate(f => {
    const url = new URL(window.location.href);
    url.searchParams.set('f', f);
    window.history.pushState(null, '', url);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }, token);
}

for (const source of valuationCases) {
  test(`[VALUATION-FAILSAFE] ${source.token}: applied pending, 404, removal, retry and verified zero`, async ({ page }) => {
    const data = await valuationFailsafeFixture(page, source);
    try {
      await page.goto(data.url);
      await expect(page.locator('.screener-row')).toHaveCount(6);
      await saveButton(page).click();
      await expect(saveSubmit(page)).toBeVisible();
      await chartToggle(page).click();
      await expect(page.locator('.screener-charts')).toBeVisible();
      await applyValuationUrl(page, source.token);
      await expectAppliedValuationBlocked(page, source.pending, source.loadingTitle);
      data.fail();
      await expectAppliedValuationBlocked(page, source.error, source.errorTitle);

      await page.getByRole('button', { name: new RegExp('移除條件：' + source.chip) }).click();
      await expect(page.locator('.screener-row')).toHaveCount(6);
      await expectValuationActionsReady(page);
      await expect(saveSubmit(page)).toBeVisible();

      await applyValuationUrl(page, source.token);
      await expectAppliedValuationBlocked(page, source.error, source.errorTitle);
      data.startRetry();
      await page.locator('.screener-body .page-state.error').getByRole('button', { name: '重新載入', exact: true }).click();
      await expectAppliedValuationBlocked(page, source.pending, source.loadingTitle);
      data.recover();
      await expect(page.locator('.screener-row')).toHaveCount(3);
      await expect(page.locator('.result-count')).toHaveText('3 / 6 檔');
      await expect(page.locator('.active-filters-count')).toHaveText('符合 3 / 6');
      await expectValuationActionsReady(page);
      await expect(chartToggle(page)).not.toContainText('返回篩選結果');
      await expect(saveSubmit(page)).toBeVisible();

      // Genuine zero uses a valid file and a bound below every known value.
      await page.getByRole('button', { name: /篩選條件/ }).click();
      const sheet = page.getByRole('dialog', { name: '篩選條件' });
      await sheet.getByRole('navigation', { name: '篩選分類' }).getByRole('button', { name: /^基本面(?:\s+\d+)?$/ }).click();
      await sheet.getByRole('region', { name: source.region, exact: true }).getByRole('textbox', { name: source.upper, exact: true }).fill('1');
      await sheet.getByRole('button', { name: '套用（0 檔）', exact: true }).click();
      await expect(page.locator('.result-count')).toHaveText('0 / 6 檔');
      await expect(page.locator('.active-filters-count')).toHaveText('符合 0 / 6');
      await expect(page.locator('.list-empty')).toContainText('沒有符合篩選條件的股票');
      await expect(saveButton(page)).toBeEnabled();
      await expect(csvButton(page)).toBeDisabled();
      await expect(chartToggle(page)).toHaveCount(0);
    } finally { data.releaseAll(); }
  });

  test(`[VALUATION-FAILSAFE] ${source.token}: draft never previews false zero and retries without losing the draft`, async ({ page }) => {
    const data = await valuationFailsafeFixture(page, source);
    try {
      await page.goto(data.url);
      await expect(page.locator('.screener-row')).toHaveCount(6);
      await saveButton(page).click();
      await expect(saveSubmit(page)).toBeVisible();
      await page.getByRole('button', { name: '篩選條件', exact: true }).click();
      const sheet = page.getByRole('dialog', { name: '篩選條件' });
      await sheet.getByRole('navigation', { name: '篩選分類' }).getByRole('button', { name: '基本面', exact: true }).click();
      const region = sheet.getByRole('region', { name: source.region, exact: true });
      await region.getByRole('button', { name: source.preset, exact: true }).click();
      await expect(sheet.getByRole('button', { name: `套用（${source.pending}）`, exact: true })).toBeDisabled();
      await expect(sheet.getByRole('button', { name: '套用（0 檔）', exact: true })).toHaveCount(0);
      await expectValuationActionsBlocked(page);
      await expect(page.locator('.screener-row')).toHaveCount(6); // The draft does not change the applied list.
      data.fail();
      await expect(sheet.getByRole('button', { name: `套用（${source.error}）`, exact: true })).toBeDisabled();
      await expectValuationActionsBlocked(page);
      await region.getByRole('button', { name: '不限', exact: true }).click();
      await expect(sheet.getByRole('button', { name: '套用（6 檔）', exact: true })).toBeEnabled();
      await region.getByRole('button', { name: source.preset, exact: true }).click();
      await expect(sheet.getByRole('button', { name: `套用（${source.error}）`, exact: true })).toBeDisabled();

      data.startRetry();
      await region.getByRole('button', { name: '重新載入', exact: true }).click();
      await expect(sheet.getByRole('button', { name: `套用（${source.pending}）`, exact: true })).toBeDisabled();
      data.recover();
      await expect(sheet.getByRole('button', { name: '套用（3 檔）', exact: true })).toBeEnabled();
      await expect(region.getByRole('button', { name: source.preset, exact: true })).toHaveAttribute('aria-pressed', 'true');
      await sheet.getByRole('button', { name: '套用（3 檔）', exact: true }).click();
      await expect(page.locator('.screener-row')).toHaveCount(3);
      await expectValuationActionsReady(page);
      await expect(saveSubmit(page)).toBeVisible();
      expect(new URL(page.url()).searchParams.get('f')).toBe(source.token);
    } finally { data.releaseAll(); }
  });
}

async function fixedScopeFixture(page: Page, withUnmatched = false, options: {
  configuredCount?: number | null; failedRow?: boolean;
} = {}) {
  await mockDeviceAccount(page);
  const report = buildReport(20);
  report.reportDate = '2026-10-07';
  const group = (report.groups as { key: string; items: unknown[]; configuredCount?: number }[]).find(group => group.key === 'us_g2')!;
  group.items = withUnmatched ? [{ symbol: 'MSFT', name: 'Microsoft', status: 'unmatched', close: 100,
    maList: [20], maValues: { 20: 90 }, asOf: '2026-10-06' }] : [];
  if (options.failedRow) group.items.push({ symbol: 'AMD', name: 'AMD', status: 'failed' });
  if (options.configuredCount !== null) group.configuredCount = options.configuredCount ?? group.items.length;
  const universe = {
    version: 1, reportDate: '2026-10-08', fields: ['symbol', 'name', 'close', 'changePct', 'volume', 'asOf'],
    markets: { US: { benchmark: 'SPY', scope: 'full', asOf: '2026-10-08', universe: '測試美股名單',
      rows: [['AAPL', 'Apple', 100, 1, 100000, '2026-10-08'], ['MSFT', 'Microsoft', 100, 1, 100000, '2026-10-08']] } },
  };
  await mockSite(page, { report, universe });
  await page.route('**/atlas/valuation/us.json', route => route.fulfill({ json: { version: 1, market: 'US',
    items: { AAPL: { epsTtm: 10, epsAnnual: 10, source: 'SEC frames' }, MSFT: { epsTtm: 2, epsAnnual: 2, source: 'SEC frames' } } } }));
}

test('the US full-market filter and daily ambush buttons identify their distinct sources', async ({ page }) => {
  await fixedScopeFixture(page);
  await page.goto('./?page=screener&group=universe-us');
  const groups = page.getByRole('group', { name: '選股群組', exact: true });
  const all = groups.getByRole('button', { name: '美股全市場篩選', exact: true });
  const daily = groups.getByRole('group', { name: '美股選股群組', exact: true }).getByRole('button', { name: /^標普 500 成分股潛伏/ });
  await expect(daily).not.toContainText('全市場');
  await expect(daily).not.toContainText('（日報）');
  await expect(all).toContainText('全市場篩選');
  await expect(all).toHaveAttribute('aria-pressed', 'true');
  await expect(all.locator('.chip-count')).toHaveText('2');
  await daily.click();
  await expect(page).toHaveURL(/group=us_all/);
  await expect(daily).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.screener-row').first()).toBeVisible();
  await all.click();
  await expect(page).toHaveURL(/group=universe-us/);
  await expect(all).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.screener-row')).toHaveCount(2);
});

test('zero in the fixed low-P/E daily group is not a zero for the US full-market screener', async ({ page }, info) => {
  await fixedScopeFixture(page);
  await page.goto('./?page=screener&group=us_g2&f=pe::20');
  const groups = page.getByRole('group', { name: '選股群組', exact: true });
  const lowPe = groups.getByRole('button', { name: /^低本益比/ });
  const scope = page.getByRole('group', { name: '目前篩選範圍', exact: true });
  const result = page.getByRole('group', { name: '結果範圍與計數', exact: true });
  await expect(lowPe).toHaveAttribute('aria-pressed', 'true');
  await expect(lowPe.locator('.chip-count')).toHaveText('0');
  await expect(scope).toContainText('目前範圍：固定日報分組 · 美股-低本益比');
  await expect(scope).toContainText('日報日期 2026/10/07');
  await expect(scope).toContainText('分組主要數字為符合當日條件的檔數，範圍限於本分組');
  await expect(scope).toContainText('切換後請重新套用篩選條件');
  await expect(result).toBeVisible();
  await expect(result).toContainText('目前列表（僅本分組，非全市場）');
  await expect(result).toContainText('日報符合 0 檔 · 日報日期 2026/10/07');
  await expect(result.locator('.result-count')).toBeVisible();
  await expect(result.locator('.result-count')).toHaveText('0 檔');
  await expect(page.locator('.active-filters-count')).toHaveText('符合 0 / 0');
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(page.locator('.list-empty')).toContainText('沒有符合篩選條件的股票');
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  if (info.project.name === 'iphone-webkit') await page.screenshot({ path: info.outputPath('screener-fixed-scope-390.png') });

  await scope.getByRole('button', { name: '改用美股全市場篩選', exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get('group')).toBe('universe-us');
  // Keep the existing scope-switch behavior: temporary conditions are not carried across groups.
  expect(new URL(page.url()).searchParams.get('f')).toBeNull();
  await expect(scope).toContainText('目前範圍：美股全市場篩選');
  await expect(scope).toContainText('全市場數字為來源名單總檔數');
  await expect(scope.getByRole('button', { name: '改用美股全市場篩選', exact: true })).toHaveCount(0);
  await expect(groups.getByRole('button', { name: '美股全市場篩選', exact: true }).locator('.chip-count')).toHaveText('2');
  await expect(result).toContainText('目前列表（全市場名單內）');
  await expect(result.locator('.result-count')).toHaveText('2 檔');
  await expect(page.locator('.screener-meta').filter({ hasText: '測試美股名單' })).toContainText('資料日 2026/10/08');
  await expect(page.locator('.screener-row')).toHaveCount(2);

  // Apply the identical numeric condition in the full-market source using the existing filter sheet.
  await page.getByRole('button', { name: '篩選條件', exact: true }).click();
  const sheet = page.getByRole('dialog', { name: '篩選條件' });
  await sheet.getByRole('navigation', { name: '篩選分類' }).getByRole('button', { name: '基本面', exact: true }).click();
  await sheet.getByRole('region', { name: '本益比', exact: true }).getByRole('button', { name: '≤20 倍', exact: true }).click();
  await sheet.getByRole('button', { name: '套用（1 檔）', exact: true }).click();
  await expect.poll(() => new URL(page.url()).searchParams.get('f')).toBe('pe::20');
  await expect(result.locator('.result-count')).toHaveText('1 / 2 檔');
  await expect(page.locator('.active-filters-count')).toHaveText('符合 1 / 2');
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['AAPL']);
  await expect(lowPe.locator('.chip-count')).toHaveText('0');
  await expect(result).not.toContainText('日報日期 2026/10/07');
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
});

test('verified empty fixed group offers list management, not a zero-matches claim', async ({ page }) => {
  await fixedScopeFixture(page);
  await page.goto('./?page=screener&group=us_g2');
  const empty = page.locator('.list-empty');
  await expect(empty).toHaveText('這個群組還沒有股票，可以到「管理自選清單」加入。');
  await expect(empty).not.toContainText('未符合');
  await empty.getByRole('button', { name: '管理自選清單', exact: true }).click();
  await expect(page).toHaveURL(/view=lists/);
});

for (const configuredCount of [null, 2] as const) {
  test(`fixed group without results does not infer empty or unmatched (configuredCount=${configuredCount})`, async ({ page }) => {
    await fixedScopeFixture(page, false, { configuredCount });
    await page.goto('./?page=screener&group=us_g2');
    const empty = page.locator('.list-empty');
    await expect(empty).toHaveText(configuredCount === null ? '此群組今日沒有結果，日報未提供可核實的設定檔數。'
      : '群組已設定 2 檔股票，今日日報沒有可判定的結果。');
    await expect(empty.getByRole('button', { name: '管理自選清單' })).toHaveCount(0);
    await expect(empty).not.toContainText('未符合');
  });
}

test('failed fixed stock is not counted as unmatched even when no stocks qualify', async ({ page }) => {
  await fixedScopeFixture(page, true, { failedRow: true });
  await page.goto('./?page=screener&group=us_g2');
  const chip = page.getByRole('group', { name: '選股群組', exact: true }).getByRole('button', { name: /^低本益比/ });
  await expect(chip.locator('.chip-unmatched')).toHaveText('未符合 1');
  await expect(chip.locator('.chip-unavailable')).toHaveText('資料無法判定 1');
  await page.getByRole('group', { name: '依分組判定篩選', exact: true }).getByRole('button', { name: /^符合/ }).click();
  await expect(page.locator('.list-empty')).toHaveText('此群組今日沒有符合的股票 · 未符合 1 檔 · 資料無法判定 1 檔');
});

test('fixed daily chip zero still distinguishes unmatched rows and the daily report date', async ({ page }) => {
  await fixedScopeFixture(page, true);
  await page.goto('./?page=screener&group=us_g2');
  const chip = page.getByRole('group', { name: '選股群組', exact: true }).getByRole('button', { name: /^低本益比/ });
  const result = page.getByRole('group', { name: '結果範圍與計數', exact: true });
  await expect(chip.locator('.chip-count')).toHaveText('0');
  await expect(chip.locator('.chip-unmatched')).toHaveText('未符合 1');
  await expect(page.getByRole('group', { name: '目前篩選範圍', exact: true })).toContainText('日報日期 2026/10/07');
  await expect(result).toContainText('日報符合 0 檔 · 日報日期 2026/10/07');
  await expect(result.locator('.result-count')).toHaveText('符合 0 檔 · 未符合 1 檔 · 資料無法判定 0 檔');
  await expect(page.locator('.screener-row .row-id b')).toHaveText(['MSFT']);
  await page.getByRole('group', { name: '依分組判定篩選', exact: true }).getByRole('button', { name: /^符合/ }).click();
  await expect(page.locator('.screener-row')).toHaveCount(0);
  await expect(result.locator('.result-count')).toHaveText('0 檔');
  await expect(result).toContainText('日報符合 0 檔');
  await expect(page.locator('.list-empty')).toHaveText('此群組今日沒有符合的股票 · 未符合 1 檔');
  await expect(chip.locator('.chip-unmatched')).toHaveText('未符合 1');
});

test('WNW shows the newer filed full-year loss and explains the withheld TTM share basis', async ({page}) => {
  await page.clock.setFixedTime(new Date('2027-01-01T02:00:00Z'));
  await mockMarketLogin(page);
  await mockSite(page);
  await page.route('**/symbols/directory.json', r => r.fulfill({json: {...directory, items: [...directory.items, ['WNW', 'Wunong', 'NASDAQ']]}}));
  await page.route('**/valuation/us.json', r => r.fulfill({json: {version: 1, market: 'US', items: {
    WNW: {epsTtm: null, ttmRangeEps: -1555.09, epsAnnual: null, fiscalYear: 2025, asOf: '2027-01-01',
      annualPeriodEnd: '2025-12-31', annualAssessment: {status: 'loss', reason: 'filed-loss'}, source: 'Yahoo Finance'},
  }}}));
  await page.goto('./?page=chart&symbol=WNW&tf=1D');
  const pe = page.getByTestId('valuation');
  await expect(pe.locator('dt').first().locator('[title]')).toHaveAttribute('title','上個完整年度（FY2025）本益比');
  await expect(pe.locator('dd').first()).toHaveText('虧損');
  await page.getByTestId('valuation-help-toggle').click();
  await expect(page.getByRole('region',{name:'本益比說明'})).toContainText('最新完整年報為淨損，未推算每股盈餘');
});
