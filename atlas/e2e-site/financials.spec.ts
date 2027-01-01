import { settleLayout } from './layout';
import { accountPreference, mockDeviceAccount, mockMarketLogin } from './account-fixture';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Locator, type Page } from '@playwright/test';
import { mockSite, yahooChart } from './mocks';
import { mockMissingTaiwanArchiveIndex } from './financials-fixture';
import { mockForecastCalendar } from './volume-forecast-fixture';

/** Synthetic financials files (made-up numbers in the builder's format), keyed by file name. */
const fixtures: Record<string, string> = Object.fromEntries(
  [
    ['AAPL', 'us-full.json'],
    ['2330.TW', 'tsmc-twd.json'],
    ['JPM', 'bank.json'],
    ['ZLOS', 'loss-maker.json'],
    ['NVO', 'short-history.json'],
    ['TSM', 'adr-rescaled.json'],
  ].map(([key, file]) => [key, readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials', file!), 'utf8')]),
);
fixtures['BRK-B'] = JSON.stringify({ ...JSON.parse(fixtures.AAPL!), symbol: 'BRK-B' });
// These FY2025 layout assertions must not follow the daily-updated report file.
const stableAAPL2025 = readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/aapl-through-fy2025.json'), 'utf8');
const trackedAAPL = readFileSync(resolve(import.meta.dirname, '../../docs/report/financials/AAPL.json'), 'utf8');
const trackedNVDA = readFileSync(resolve(import.meta.dirname, '../../docs/report/financials/NVDA.json'), 'utf8');
const trackedAD = readFileSync(resolve(import.meta.dirname, '../../docs/report/financials/AD.json'), 'utf8');
const syntheticTaiwan60 = (() => {
  const fixture = JSON.parse(fixtures['2330.TW']!) as {
    quarterly: { end: string[]; fy: number[]; fq: number[]; values: Record<string, (number | null)[]> };
    quality: { quarters: number };
  };
  const quarterIndex = 2010 * 4 + 2; // 2010 Q3 through 2025 Q2: 60 fiscal quarters.
  fixture.quarterly.end = Array.from({ length: 60 }, (_, index) => {
    const fiscalQuarterIndex = quarterIndex + index;
    const year = Math.floor(fiscalQuarterIndex / 4);
    const quarter = (fiscalQuarterIndex % 4) + 1;
    return new Date(Date.UTC(year, quarter * 3, 0)).toISOString().slice(0, 10);
  });
  fixture.quarterly.fy = fixture.quarterly.end.map((end) => new Date(`${end}T00:00:00Z`).getUTCFullYear());
  fixture.quarterly.fq = Array.from({ length: 60 }, (_, index) => ((quarterIndex + index) % 4) + 1);
  for (const [field, values] of Object.entries(fixture.quarterly.values)) {
    fixture.quarterly.values[field] = Array.from({ length: 60 }, (_, index) => values[index % values.length] ?? null);
  }
  fixture.quality.quarters = 60;
  return JSON.stringify(fixture);
})();
const mutateAaplFixture = (mutate: (fixture: { annual: { end: string[]; fy: (number | null)[]; fq: (number | null)[]; src: string[]; values: Record<string, (number | null)[]> }; quality: { issues: string[] } }) => void) => {
  const fixture = JSON.parse(fixtures.AAPL!) as { annual: { end: string[]; fy: (number | null)[]; fq: (number | null)[]; src: string[]; values: Record<string, (number | null)[]> }; quality: { issues: string[] } };
  mutate(fixture);
  return JSON.stringify(fixture);
};
const annualEpsMissing = mutateAaplFixture((fixture) => {
  fixture.annual.values.epsDiluted = fixture.annual.end.map(() => null);
  fixture.annual.values.epsBasic = fixture.annual.end.map(() => null);
});
const annualEpsSummed = mutateAaplFixture((fixture) => {
  fixture.quality.issues = [...fixture.quality.issues, 'eps-annual-summed'];
});
const noAnnualRows = mutateAaplFixture((fixture) => {
  fixture.annual.end = [];
  fixture.annual.fy = [];
  fixture.annual.fq = [];
  fixture.annual.src = [];
  for (const field of Object.keys(fixture.annual.values)) fixture.annual.values[field] = [];
});

async function mockFinancials(
  page: Page,
  overrides: Record<string, 'missing' | 'garbled'> = {},
  trackedFiles: Record<string, string> = {},
) {
  await mockSite(page);
  await mockMissingTaiwanArchiveIndex(page);
  await page.route('**/my-stock-screener/report/financials/*.json', (route) => {
    const key = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop()!.replace(/\.json$/, ''));
    if (overrides[key] === 'garbled') return route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><title>x</title>' });
    const body = trackedFiles[key] ?? fixtures[key];
    if (!body || overrides[key] === 'missing') return route.fulfill({ status: 404, body: 'not found' });
    return route.fulfill({ status: 200, contentType: 'application/json', body });
  });
}

test('company overview shows sourced business, exact Taiwan industry, and no guessed text', async ({ page }) => {
  await mockFinancials(page);
  let catalogReads = 0;
  let catalogUnavailable = false;
  await page.route('**/atlas/company-overview/us.json', route => {
    catalogReads++;
    return catalogUnavailable ? route.fulfill({ status: 503 }) : route.fallback();
  });
  await page.route('**/my-stock-screener/report/universe.json', (route) => route.fulfill({
    json: {
      fields: ['symbol', 'name', 'close', 'sector', 'industry'],
      markets: {
        TW: { rows: [['6488.TWO', '環球晶', 325, null, '半導體業']] },
        US: { rows: [
          ['NVO', 'Novo Nordisk', 55, 'Health Care', 'Drug Manufacturers - General'],
          ['NFLX', 'Netflix', 59, 'Consumer Discretionary', 'Consumer Electronics/Video Chains'],
        ] },
      },
    },
  }));
  const overview = page.getByRole('region', { name: '公司概況' });
  await page.goto('./?page=chart&symbol=6488.TWO&tf=1D');
  await expect(page.getByTestId('active-symbol')).toHaveText('6488.TWO');
  expect(catalogReads).toBe(0);
  await page.getByRole('navigation', { name: '個股頁面' }).getByRole('button', { name: '財務', exact: true }).click();
  await expect(page).toHaveURL(/page=financials&symbol=6488\.TWO/);
  await expect(overview).toContainText('產業：半導體業（櫃買中心）');
  await expect(overview).toContainText('矽晶圓');
  await expect(overview.getByRole('link', { name: '環球晶圓公司簡介' })).toHaveAttribute('href', 'https://www.sas-globalwafers.com/profile-tw/');

  expect(catalogReads).toBe(1);
  const stockNavigation = page.getByRole('navigation', { name: '個股頁面' });
  await stockNavigation.getByRole('button', { name: 'K線', exact: true }).click();
  await stockNavigation.getByRole('button', { name: '財務', exact: true }).click();
  await expect(overview).toContainText('矽晶圓');
  expect(catalogReads).toBe(1);

  await page.goto('./?page=financials&symbol=9933.TW');
  await expect(overview).toContainText('主要業務：統包工程');
  await expect(overview.getByRole('link', { name: /中鼎 2025 年報/ })).toHaveAttribute('href', 'https://www.ctci.com/www/ctci2022/upload/page/PG1304-F1.pdf#page=107');

  // Nasdaq's published industry is not a substitute for the company's actual business.
  await page.goto('./?page=financials&symbol=NFLX');
  await expect(overview).toContainText('產業：電子影音零售（Nasdaq）');
  await expect(overview).toContainText('主要業務：影音串流與娛樂');
  await expect(overview.getByRole('link', { name: '年報（Form 10-K，2026-01-23）' })).toHaveAttribute('href', 'https://www.sec.gov/Archives/edgar/data/1065280/000106528026000034/nflx-20251231.htm');

  // Render the overview before the report so a sibling-key collision on the next render cannot hide behind timing.
  let releaseReport!: () => void;
  const reportReady = new Promise<void>((resolve) => { releaseReport = resolve; });
  await page.route('**/report/financials/NVO.json', async (route) => {
    await reportReady;
    return route.fallback();
  });
  await page.goto('./?page=financials&symbol=NVO');
  try {
    await expect(page.getByRole('status', { name: '載入財報中' })).toBeVisible();
    await expect(overview).toContainText('產業：製藥（Nasdaq）');
  } finally {
    releaseReport();
  }
  await expect(page.getByRole('status', { name: '載入財報中' })).toHaveCount(0);
  await expect(overview).toHaveCount(1);
  await expect(overview).toContainText('產業：製藥（Nasdaq）');
  await expect(overview).toContainText('目前沒有已核對來源的公司簡介。');
  await expect(overview).not.toContainText('矽晶圓');
  await expect(overview.getByRole('link')).toHaveCount(0);
  await expect.poll(() => noHorizontalScroll(page)).toBeLessThanOrEqual(1);

  catalogUnavailable = true;
  await page.goto('./?page=financials&symbol=NFLX');
  await expect(overview).toContainText('產業：電子影音零售（Nasdaq）');
  await expect(overview).toContainText('目前沒有已核對來源的公司簡介。');
  await expect(overview.getByRole('link')).toHaveCount(0);

  await page.goto('./?page=financials&symbol=%5ETWII');
  await expect(page.getByText('沒有個股財報', { exact: true })).toBeVisible();
  await expect(overview).toHaveCount(0);
});

const noHorizontalScroll = (page: Page) =>
  page.evaluate(() => {
    const main = document.getElementById('main')!;
    return Math.max(document.scrollingElement!.scrollWidth - innerWidth, main.scrollWidth - main.clientWidth);
  });

/** 財務 sub-pages: 總覽, 財報 and 估值 (`&part=`). */
const openPart = (page: Page, part: 'overview' | 'reports' | 'valuation') => page.getByTestId(`financials-part-${part}`).click();

/** Folded sections open on their summary line; a section that is already open is left alone. */
async function openFold(section: Locator) {
  if (!(await section.evaluate((node) => (node as HTMLDetailsElement).open))) await section.locator(':scope > summary').click();
}

test('financial stock and peer controls do not supplement the directory with Taiwan funds', async ({ page }) => {
  await mockFinancials(page);
  let fundCatalogRequests = 0;
  await page.route('**/symbols/taiwan.json', route => {
    fundCatalogRequests++;
    return route.continue();
  });
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  await page.getByRole('button', { name: '切換股票（目前 AAPL）', exact: true }).click();
  const financialSearch = page.locator('.fin-search');
  await financialSearch.getByRole('combobox').fill('0050');
  await expect(financialSearch.getByText('找不到「0050」相關的股票')).toBeVisible();

  const peers = page.locator('.fin-peers');
  await openFold(peers);
  await peers.getByRole('combobox').fill('0050');
  await expect(peers.getByText('找不到「0050」相關的股票')).toBeVisible();
  expect(fundCatalogRequests).toBe(0);
});

test('a long financial history does not badge an EPS-only latest quarter as complete', async ({ page }) => {
  const file = JSON.parse(fixtures.AAPL!);
  file.symbol = 'NVDA';
  file.quarterly.values.netIncome.fill(null); // No earlier quarter has the complete set.
  for (const values of Object.values(file.quarterly.values) as (number | null)[][]) values[values.length - 1] = null;
  file.quarterly.values.epsDiluted[file.quarterly.end.length - 1] = 2.70;
  await mockFinancials(page, {}, { NVDA: JSON.stringify(file) });
  await page.goto('./?page=financials&symbol=NVDA');
  const strip = page.getByRole('region', { name: '當季財報' });
  await expect(strip).toContainText('本季缺 3 個欄位（營收、毛利率、淨利率）');
  await expect(strip.locator('.fin-quarter-value')).toHaveText(['2.70', '—', '—', '—']);
  await strip.getByText('當季資料來源', { exact: true }).click();
  await expect(strip.locator('.fin-explanation-content p')).toHaveText('期末日 2025/06/28 · 資料來源：Yahoo');
  await openPart(page, 'reports');
  await page.getByRole('button', { name: '歷史品質佳' }).click();
  await expect(page.locator('.fin-quality-panel')).toContainText('這項評級不代表當季欄位齊全');
});

test('the strip identifies the prior full fiscal quarter when the latest contains only EPS', async ({ page }) => {
  const file = JSON.parse(fixtures.AAPL!);
  file.symbol = 'NVDA';
  for (const values of Object.values(file.quarterly.values) as (number | null)[][]) values[values.length - 1] = null;
  file.quarterly.values.epsDiluted[file.quarterly.end.length - 1] = 2.70;
  await mockFinancials(page, {}, { NVDA: JSON.stringify(file) });
  await page.goto('./?page=financials&symbol=NVDA');
  const strip = page.getByRole('region', { name: '當季財報' });
  await expect(strip).toContainText('FY2025 Q3 僅有 EPS 2.70，改列最近完整季度 FY2025 Q2');
  await expect(strip.locator('.fin-quarter-period')).toHaveText('FY2025 Q2 · 變動較去年同季');
  const key = page.locator('.fin-key');
  await expect(key.locator('.fin-fold-summary')).toContainText('FY2025 Q2：EPS 1.76');
  await expect(key).toHaveAttribute('open', '');
  await expect(key.locator('.fin-key-period')).toContainText('FY2025 Q2 最近完整季度');
  await expect(strip).not.toContainText('本季缺');
  await expect(strip.locator('.fin-quarter-value').first()).toHaveText('1.76');
  await strip.getByText('當季資料來源', { exact: true }).click();
  await expect(strip.locator('.fin-explanation-content p')).toHaveText('期末日 2025/03/29 · 資料來源：Yahoo');
  await openPart(page, 'reports');
  await page.getByRole('button', { name: '歷史品質佳' }).click();
  await expect(page.locator('.fin-quality-panel')).toContainText('這項評級不代表當季欄位齊全');
});

test('when the latest fiscal quarter contains only equity the strip shows the previous usable quarter', async ({ page }) => {
  const file = JSON.parse(fixtures.AAPL!);
  const last = file.quarterly.end.length - 1;
  const equity = file.quarterly.values.equity[last];
  for (const values of Object.values(file.quarterly.values) as (number | null)[][]) values[last] = null;
  file.quarterly.values.equity[last] = equity;
  file.quarterly.src[last - 1] = 'sec';
  file.quarterly.fieldSrc = file.quarterly.end.map((_: string, i: number) => i === last - 1 ? { revenue: 'yahoo' } : null);
  file.quarterly.secEnd = file.quarterly.end.map((_: string, i: number) => i === last - 1 ? '2025-03-30' : null);
  await mockFinancials(page, {}, { AAPL: JSON.stringify(file) });
  await page.goto('./?page=financials&symbol=AAPL');
  const strip = page.getByRole('region', { name: '當季財報' });
  await expect(strip.locator('.fin-quarter-period')).toHaveText('FY2025 Q2 · 變動較去年同季');
  await expect(strip.locator('.fin-quarter-value').first()).toHaveText('1.76');
  await expect(strip).toContainText('最新期無主要欄位，顯示最近可用季度；');
  await expect(strip).not.toContainText('本季缺');
  await strip.getByText('當季資料來源', { exact: true }).click();
  await expect(strip.locator('.fin-explanation-content p')).toHaveText('期末日 2025/03/30 · 資料來源：SEC ＋ Yahoo 欄位回補');
});

test('financial controls stay compact and the header scrolls away from the figures', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  const head = page.locator('.fin-head');
  await expect(head.locator('.fin-head-row .fin-quality')).toBeVisible();
  await expect(head.locator('.fin-head-main').getByRole('button', { name: '切換股票' })).toBeVisible();
  await settleLayout(page);
  const heights = await head.evaluate(node => {
    const parts = node.querySelector('.stock-subtabs-row')!.getBoundingClientRect().height;
    return { parts, rest: node.getBoundingClientRect().height - parts };
  });
  // On phones the title, stock tabs and period controls occupy three rows, raising the measured maximum to 149 px.
  // The 總覽／財報／估值 row comes on top of that and stays a single row of buttons.
  expect(heights.rest).toBeLessThanOrEqual(149);
  expect(heights.parts).toBeLessThanOrEqual(64);
  if (page.viewportSize()!.width <= 767) {
    const original = page.viewportSize()!;
    const toolbar = head.locator('.fin-head-row');
    for (const width of [320, 375, 390]) {
      await page.setViewportSize({ width, height: original.height });
      // Larger glyph widths reproduce the flex-wrap problem independently of
      // which CJK fallback font the current WebKit runner ships.
      await page.evaluate(() => document.documentElement.style.fontSize = '20px');
      await settleLayout(page);
      const geometry = await toolbar.evaluate(row => {
        const bounds = row.getBoundingClientRect();
        const controls = [...row.querySelectorAll(':scope > .segmented, .fin-quality, .fin-other-queries > summary')];
        return {
          rowHeight: bounds.height,
          partsHeight: row.closest('.fin-head')!.querySelector('.stock-subtabs-row')!.getBoundingClientRect().height,
          headHeight: row.closest('.fin-head')!.getBoundingClientRect().height,
          allInside: controls.every(control => {
            const box = control.getBoundingClientRect();
            return box.width > 0 && box.left >= bounds.left && box.right <= bounds.right &&
              box.top >= bounds.top && box.bottom <= bounds.bottom &&
              control.scrollHeight <= control.clientHeight;
          }),
        };
      });
      expect(geometry.rowHeight).toBeLessThanOrEqual(52);
      expect(geometry.headHeight - geometry.partsHeight).toBeLessThanOrEqual(149);
      expect(geometry.partsHeight).toBeLessThanOrEqual(64);
      expect(geometry.allInside).toBe(true);
    }
    await page.evaluate(() => document.documentElement.style.removeProperty('font-size'));
    await page.setViewportSize(original);
    await settleLayout(page);
    if (original.width >= 390) {
      const query = head.locator('.fin-other-queries > summary');
      expect(await query.evaluate((node) => {
        const label = document.createRange();
        label.selectNodeContents(node);
        return new Set([...label.getClientRects()].map((box) => Math.round(box.top))).size;
      })).toBe(1);
    }
  }
  await expect(page.locator('.fin-other-queries')).not.toHaveAttribute('open');
  await expect(page.locator('.fin-notes')).not.toHaveAttribute('open');
  const explanation = page.locator('.fin-card[data-group="growth"] .fin-detail > .fin-explanation');
  await expect(explanation).not.toHaveAttribute('open');
  await explanation.locator(':scope > summary').click();
  await expect(explanation.locator('.fin-formula')).toBeVisible();
  await explanation.locator(':scope > summary').click();
  await settleLayout(page);
  const mainTop = await page.locator('#main').evaluate((element) => element.getBoundingClientRect().top);
  await page.locator('#main').evaluate((element) => { element.scrollTop = 600; });
  await expect.poll(async () => (await head.boundingBox())!.y + (await head.boundingBox())!.height).toBeLessThan(mainTop);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('US EPS history distinguishes missing comparable periods from a reported zero', async ({ page }) => {
  const sample = JSON.parse(fixtures.AAPL!);
  sample.symbol = 'DELL';
  for (const series of [sample.annual, sample.quarterly]) {
    for (const key of ['epsBasic', 'epsDiluted']) {
      series.values[key] = series.end.map((_: string, i: number) => (i === 0 ? null : i === 1 ? 0 : 1));
    }
  }
  await mockFinancials(page, {}, { DELL: JSON.stringify(sample) });
  const growth = page.locator('.fin-card[data-group="growth"]');
  await page.goto('./?page=financials&symbol=DELL&p=a');
  await expect(growth).toContainText('1 年缺少可比 EPS，留白不代表 0');
  await expect(growth.getByRole('button', { name: /^FY2015 EPS 無資料/ })).toBeVisible();
  await expect(growth.getByRole('button', { name: /^FY2016 EPS 0\.00 美元/ })).toBeVisible();
  await growth.getByRole('button', { name: '營收', exact: true }).click();
  await expect(growth).not.toContainText('留白不代表 0');
  await page.goto('./?page=financials&symbol=DELL&p=q');
  await growth.getByRole('button', { name: 'EPS', exact: true }).click();
  await expect(growth).toContainText('1 季缺少可比 EPS，留白不代表 0');
});

test('annual cards: ten labelled bars, tap shows formula inputs, notes are honest', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await expect(page.locator('.fin-title')).toContainText('AAPL');
  const sourceSummary = page.locator('.fin-notes > summary');
  await sourceSummary.click();
  await expect(page.getByTestId('financials-currency')).toBeVisible();
  await expect(page.getByTestId('financials-currency')).toHaveText('財報幣別：USD');
  await sourceSummary.click();
  await expect(page.locator('.fin-title')).toContainText('美股');
  await expect(page.locator('.fin-card')).toHaveCount(6);
  const growth = page.locator('.fin-card[data-group="growth"]');
  // EPS leads the growth card; the revenue bars (億美元) are the amounts these checks read.
  await expect(growth.getByRole('button', { name: 'EPS', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await growth.getByRole('button', { name: '營收', exact: true }).click();
  await expect(growth.locator('.fin-bar')).toHaveCount(10);
  await expect(growth.locator('.fin-value')).toHaveCount(10);
  await expect(growth.locator('.fin-chart-title')).toContainText('億美元');
  await expect(page.locator('.fin-depth')).toContainText('之後每季自動累積');
  await expect(page.locator('.fin-notes')).toContainText('SEC EDGAR');
  await expect(page.locator('.fin-notes')).toContainText('資料更新日');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  // Labels must not overlap at phone width.
  await settleLayout(page);
  const boxes = await growth.locator('.fin-value').evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().toJSON()));
  for (let i = 1; i < boxes.length; i++) expect(boxes[i].left).toBeGreaterThanOrEqual(boxes[i - 1].right - 0.5);

  await growth.getByRole('button', { name: /^FY2016 營收/ }).click();
  const detail = growth.locator('.fin-detail');
  await expect(detail).toContainText('FY2016');
  await expect(detail).toContainText('2016/09/24');
  await expect(detail).toContainText('SEC');

  const profit = page.locator('.fin-card[data-group="profitability"]');
  await profit.getByRole('button', { name: '營業利益率', exact: true }).click();
  await expect(profit.locator('.fin-sub')).toContainText('優先採列示欄');
  await expect(profit.locator('.fin-detail')).toContainText('列示營業利益欄位 ÷ 營收');
  await profit.getByRole('button', { name: /^FY2015 營業利益率/ }).click();
  await expect(profit.locator('.fin-detail')).toContainText('營業利益欄位');
  expect(errors).toEqual([]);
});

test('US financials retain quarterly figures and safe web and app links', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=AAPL&p=q');
  await expect(page).toHaveURL(/page=financials&symbol=AAPL&p=q$/);
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  const growth = page.locator('.fin-card[data-group="growth"]');
  await expect(growth.locator('.fin-bar')).toHaveCount(15);
  await page.locator('.fin-other-queries > summary').click();
  const webLink = page.getByRole('link', { name: '在富途網頁查看財報', exact: true });
  await expect(webLink).toHaveAttribute('href', 'https://www.futunn.com/stock/AAPL-US');
  await expect(webLink).toHaveAttribute('target', '_blank');
  await expect(webLink).toHaveAttribute('rel', 'noopener noreferrer');
  const appLink = page.getByRole('link', { name: '在富途 App 開啟', exact: true });
  await expect(appLink).toHaveAttribute('href', 'ftnn://quote/2/AAPL/');
  expect(await appLink.getAttribute('target')).toBeNull();
  await expect(page.locator('.financials-page a[href^="https://www.futunn.com/"]')).toHaveCount(1);
  await expect(page.locator('.financials-page a[href^="ftnn://"]')).toHaveCount(1);
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toHaveCount(1);

  await page.goto('./?page=financials&symbol=BRK.B');
  await expect(page.locator('.fin-quarter')).toBeVisible();
  await openPart(page, 'reports');
  await page.locator('.fin-other-queries > summary').click();
  await expect(page.getByRole('link', { name: '在富途網頁查看財報', exact: true })).toHaveAttribute(
    'href',
    'https://www.futunn.com/stock/BRK.B-US',
  );
  await expect(page.getByRole('link', { name: '在富途 App 開啟', exact: true })).toHaveAttribute('href', 'ftnn://quote/2/BRK.B/');

  await page.goto('./?page=financials&symbol=BRK-B');
  await expect(page.locator('.fin-quarter')).toBeVisible();
  await openPart(page, 'reports');
  await page.locator('.fin-other-queries > summary').click();
  await expect(page.getByRole('link', { name: '在富途網頁查看財報', exact: true })).toHaveAttribute(
    'href',
    'https://www.futunn.com/stock/BRK.B-US',
  );
  await expect(page.getByRole('link', { name: '在富途 App 開啟', exact: true })).toHaveAttribute('href', 'ftnn://quote/2/BRK.B/');
});

test('Taiwan quarterly view keeps sparse labels and trailing-four-quarter ROE', async ({ page }) => {
  await mockFinancials(page, {}, { '2330.TW': syntheticTaiwan60 });
  await page.goto('./?page=financials&symbol=2330.TW&part=reports');
  await page.getByRole('group', { name: '期間' }).getByRole('button', { name: '季度' }).click();
  await expect(page).toHaveURL(/page=financials&symbol=2330\.TW&p=q/);
  const growth = page.locator('.fin-card[data-group="growth"]');
  await expect(growth.locator('.fin-bar')).toHaveCount(20);
  expect(await growth.locator('.fin-value').count()).toBeLessThanOrEqual(3);
  await expect(page.locator('.fin-depth')).toContainText('目前 60 季');
  const returns = page.locator('.fin-card[data-group="returns"]');
  await openFold(returns);
  await expect(returns.locator('.fin-detail')).toContainText('近 4 季');
});

test('missing annual EPS stays as a dash when quarterly EPS exists', async ({ page }) => {
  await mockFinancials(page, {}, { AAPL: annualEpsMissing });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const epsRow = page.locator('.fin-table tbody tr').filter({ hasText: /^EPS/ });
  await expect(epsRow.locator('.fin-cell-value')).toHaveCount(10);
  await expect(epsRow.locator('.fin-cell-value')).toHaveText(Array(10).fill('—'));
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toHaveCount(1);
  const keyMetrics = page.locator('.fin-key');
  await openFold(keyMetrics);
  await expect(keyMetrics.locator('.fin-key-tile').nth(3).locator('.fin-key-value')).toHaveText('—');
});

test('US quarterly-only files remain available when annual figures are absent', async ({ page }) => {
  await mockFinancials(page, {}, { AAPL: noAnnualRows });
  await page.goto('./?page=financials&symbol=AAPL&p=q');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  await expect(page.locator('.fin-card[data-group="growth"] .fin-bar')).toHaveCount(15);
  await expect(page.locator('.fin-depth')).toContainText('15 季');
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toBeVisible();
});

test('US annual EPS marked as quarter-summed is hidden from statements and P/E', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  await mockFinancials(page, {}, { AAPL: annualEpsSummed });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const epsRow = page.locator('.fin-table tbody tr').filter({ hasText: /^EPS/ });
  await expect(epsRow.locator('.fin-cell-value')).toHaveText(Array(10).fill('—'));
  await openPart(page, 'valuation');
  const river = page.locator('.pe-river');
  await openFold(river);
  // The annual flag cannot suppress independently usable single-quarter filings. A leaked
  // annual fallback would contribute earlier years and make the basis mixed, not TTM-only.
  await expect(river).toHaveAttribute('data-state', 'ok');
  await expect(river.locator('.pe-river-basis dd').nth(1)).toHaveText('近四季單季稀釋 EPS合計（TTM）');
});

test('US quarter-summed annual EPS cannot supply a P/E fallback without usable quarterly EPS', async ({ page }) => {
  const file = JSON.parse(annualEpsSummed);
  file.quarterly.values.epsDiluted.fill(null);
  file.quarterly.values.epsBasic.fill(null);
  await mockMarketLogin(page);
  await mockFinancials(page, {}, { AAPL: JSON.stringify(file) });
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const river = page.locator('.pe-river');
  await openFold(river);
  await expect(river).toHaveAttribute('data-state', 'unavailable');
  await expect(river.locator('.pe-river-empty')).toHaveAttribute('data-reason', 'no-eps');
  await expect(river).not.toContainText('TTM');
});

test('table mode: frozen metric column, latest period first, horizontal scroll inside the card', async ({ page }) => {
  await mockDeviceAccount(page);
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const table = page.locator('.fin-table');
  await expect(table).toBeVisible();
  await expect(table.locator('thead th').nth(1)).toContainText('FY2024');
  await expect(table.locator('thead th').last()).toContainText('FY2015');
  await expect(table.locator('.fin-source-row td').first()).toHaveText('Yahoo');
  await expect(table.locator('.fin-source-row td').last()).toHaveText('SEC');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  const scroller = page.locator('.fin-table-scroll');
  const width = await scroller.evaluate((node) => ({ scroll: node.scrollWidth, client: node.clientWidth }));
  if (width.scroll > width.client) {
    await settleLayout(page);
    const before = await table.locator('tbody th').first().boundingBox();
    await scroller.evaluate((node) => node.scrollBy(200, 0));
    await settleLayout(page);
    const after = await table.locator('tbody th').first().boundingBox();
    expect(after!.x).toBeCloseTo(before!.x, 0);
  }
  // The view choice is remembered.
  await page.reload();
  await expect(page.locator('.fin-table')).toBeVisible();
});

test('tracked US file exposes all annual periods and retains the quarterly option', async ({ page }) => {
  await mockFinancials(page, {}, { AAPL: trackedAAPL });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  const table = page.locator('.fin-table');
  const annualHeaders = table.locator('thead th');
  expect(await annualHeaders.count()).toBeGreaterThanOrEqual(16);
  await annualHeaders.nth(15).scrollIntoViewIfNeeded();
  await expect(annualHeaders.nth(15)).toContainText(/^FY\d{4}/);
  await expect(page.locator('.fin-table-note')).toContainText('所有已取得期別');
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toHaveCount(1);
});

test('SEC actual period end is the displayed fiscal date without the aligned NVDA FY2026 date', async ({ page }) => {
  await mockFinancials(page, {}, { NVDA: trackedNVDA });
  await page.goto('./?page=financials&symbol=NVDA&p=a');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const header = page.locator('.fin-table thead th').filter({ hasText: 'FY2026' });
  await header.scrollIntoViewIfNeeded();
  await expect(header.getByTitle('SEC 申報的實際期末日')).toHaveText('2026/01/25');
  await expect(header).not.toContainText('2026/01/31');
});

test('NVDA FY2027 Q3 uses October 25 in its headline and statement without changing the fiscal key', async ({ page }) => {
  const report = {
    version: 1, symbol: 'NVDA', market: 'US', currency: 'USD', fyEndMonth: 1,
    quarterly: {
      end: ['2026-07-26', '2026-10-31'],
      secEnd: ['2026-07-26', '2026-10-25'],
      fy: [2027, 2027], fq: [2, 3], src: ['sec', 'sec'],
      values: { epsDiluted: [2.46, 2.70], revenue: [60_000_000_000, 63_000_000_000] },
    },
  };
  await page.clock.setFixedTime(new Date('2026-12-16T02:18:00Z'));
  await mockFinancials(page, {}, { NVDA: JSON.stringify(report) });
  await page.goto('./?page=financials&symbol=NVDA&part=overview&p=q');
  const strip = page.getByRole('region', { name: '當季財報' });
  await expect(strip).toContainText('FY2027 Q3');
  await expect(strip).toContainText('2026/10/25');
  await openPart(page, 'reports');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const header = page.getByRole('columnheader', { name: /^FY27 Q3\b/ });
  await expect(header.getByTitle('SEC 申報的實際期末日')).toHaveText('2026/10/25');
  await expect(header).not.toContainText('2026/10/31');
});

test('restated AD keeps its quarterly basis warning and original-value audit visible', async ({ page }) => {
  await mockFinancials(page, {}, { AD: trackedAD });
  await page.goto('./?page=financials&symbol=AD&p=a');
  await expect(page.locator('.fin-title')).toContainText('AD');
  await page.locator('.fin-quality').click();
  const quality = page.locator('.fin-quality-panel');
  await expect(quality).toContainText('季度與 Q4 EPS 保留原申報值');
  await expect(quality).toContainText('重編');
  await expect(quality).toContainText('修訂紀錄');
});

test('Taiwan synthetic file exposes the oldest of 60 quarters inside the scrollable table', async ({ page }) => {
  await mockFinancials(page, {}, { '2330.TW': syntheticTaiwan60 });
  await page.goto('./?page=financials&symbol=2330.TW&p=q');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const table = page.locator('.fin-table');
  const quarterlyHeaders = table.locator('thead th');
  await expect(quarterlyHeaders.nth(60)).toBeAttached();
  expect(await quarterlyHeaders.count()).toBeGreaterThanOrEqual(61);
  await quarterlyHeaders.nth(60).scrollIntoViewIfNeeded();
  await expect(quarterlyHeaders.nth(60)).toContainText(/Q[1-4]/);
  await settleLayout(page);
  const reachable = await quarterlyHeaders.nth(60).evaluate((node) => {
    const cell = node.getBoundingClientRect();
    const viewport = node.closest('.fin-table-scroll')!.getBoundingClientRect();
    return cell.right > viewport.left && cell.left < viewport.right;
  });
  expect(reachable).toBe(true);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('bank, loss-maker, Taiwan and short-history files', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=JPM&p=a');
  await expect(page.locator('.fin-quality')).toHaveText('部分缺漏');
  const profit = page.locator('.fin-card[data-group="profitability"]');
  await expect(profit.locator('.fin-card-note')).toContainText('金融業');
  // The card opens on the first metric that has data (net margin); gross margin explains why it is empty.
  await expect(profit.getByRole('button', { name: '淨利率', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await profit.getByRole('button', { name: '毛利率', exact: true }).click();
  await expect(profit.locator('.fin-empty')).toContainText('金融業');
  await expect(profit.locator('.fin-big')).toHaveCount(0);
  await page.locator('.fin-quality').click();
  await expect(page.locator('.fin-quality-panel')).toContainText('金融業財報格式');

  await page.goto('./?page=financials&symbol=ZLOS&p=a');
  const growth = page.locator('.fin-card[data-group="growth"]');
  await growth.getByRole('button', { name: '淨利', exact: true }).click();
  await expect(growth.locator('.fin-bar.negative')).toHaveCount(4);
  await expect(growth.locator('.fin-chips')).toContainText('轉盈');
  await expect(growth.locator('.fin-chips')).toContainText('期間有虧損');
  const tax = page.locator('.fin-card[data-group="nonOperating"]');
  await openFold(tax);
  await tax.getByRole('button', { name: '有效稅率', exact: true }).click();
  await expect(tax.locator('.fin-chips')).toContainText('異常');

  await page.goto('./?page=financials&symbol=2330.TW&part=reports');
  await expect(page.locator('.fin-title')).toContainText('台積電');
  await page.locator('.fin-card[data-group="growth"]').getByRole('button', { name: '營收', exact: true }).click();
  await expect(page.locator('.fin-card[data-group="growth"] .fin-chart-title')).toContainText('兆元');
  await expect(page.locator('.fin-depth')).toContainText('目前約 4 年');

  await page.goto('./?page=financials&symbol=NVO&p=a');
  await expect(page.locator('.fin-quality')).toHaveText('資料有限');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  // The short-history Yahoo fixture carries no verified share denominator.
  const foreignGrowth = page.locator('.fin-card[data-group="growth"]');
  await foreignGrowth.getByRole('button', { name: 'EPS', exact: true }).click();
  await expect(foreignGrowth.locator('.fin-chart-title')).toHaveText('EPS（DKK）');
  await expect(foreignGrowth).not.toContainText('非每 ADR');
});

test('missing, garbled and index symbols', async ({ page }) => {
  await mockFinancials(page, { AAPL: 'garbled' });
  await page.goto('./?page=financials&symbol=MSFT');
  await expect(page.getByText('財報資料尚未產生', { exact: true })).toBeVisible();
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await expect(page.getByText('財報資料無法辨識', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '重新載入' })).toBeVisible();
  await page.goto('./?page=financials&symbol=%5EGSPC&part=reports');
  await expect(page.getByText('沒有個股財報', { exact: true })).toBeVisible();
  await expect(page.getByRole('link', { name: '在富途網頁查看財報' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: '在富途 App 開啟' })).toHaveCount(0);
  await page.goto('./?page=financials');
  await expect(page.getByText('選擇一檔股票', { exact: true })).toBeVisible();
});

test('retry is one-shot for its symbol, even if the user leaves before the response', async ({ page }) => {
  await mockFinancials(page);
  let aaplRequests = 0;
  let nvdaRequests = 0;
  let releaseRetry!: () => void;
  const retryMayFinish = new Promise<void>((resolve) => { releaseRetry = resolve; });
  await page.route('**/report/financials/AAPL.json', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: ++aaplRequests === 1 ? fixtures.AAPL : '[]',
  }));
  await page.route('**/report/financials/NVDA.json', async (route) => {
    if (++nvdaRequests === 1) return route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    await retryMayFinish;
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...JSON.parse(fixtures.AAPL!), symbol: 'NVDA' }) });
  });
  const pick = async (symbol: string) => {
    await page.getByRole('button', { name: '切換股票' }).click();
    await page.locator('.fin-search input').fill(symbol);
    await page.locator('.fin-search .search-results li').filter({ hasText: symbol }).first().click();
    await expect(page).toHaveURL(new RegExp(`symbol=${symbol}`));
  };
  await page.goto('./?page=financials&symbol=AAPL');
  await expect(page.locator('.fin-quarter')).toBeVisible();
  await pick('NVDA');
  await expect(page.getByText('財報資料無法辨識', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '重新載入' }).click();
  await expect.poll(() => nvdaRequests).toBe(2);
  const retryResponse = page.waitForResponse('**/report/financials/NVDA.json');
  try {
    await pick('AAPL');
    await expect(page.locator('.fin-quarter')).toBeVisible();
    expect(aaplRequests).toBe(1);
  } finally {
    releaseRetry();
    await (await retryResponse).finished();
  }
  await settleLayout(page);
  await expect(page.locator('.fin-title')).toContainText('AAPL');
  await openPart(page, 'reports');
  await page.locator('.fin-quality').click();
  await expect(page.locator('.fin-quality-panel')).toBeVisible();
  await pick('NVDA');
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toBeVisible();
  expect(nvdaRequests).toBe(2);
});

test('back to the chart and switching stocks preserves the selected quarterly period', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=AAPL&p=q');
  await expect(page).toHaveURL(/page=financials&symbol=AAPL&p=q$/);
  await page.getByRole('button', { name: '切換股票' }).click();
  await page.locator('.fin-search input').fill('2330');
  await page.locator('.fin-search .search-results li').filter({ hasText: '台積電' }).first().click();
  await expect(page).toHaveURL(/symbol=2330\.TW&p=q$/);
  await expect(page.locator('.fin-title')).toContainText('2330');
  await expect(page.getByRole('group', { name: '期間' }).getByRole('button', { name: '季度' })).toHaveAttribute('aria-pressed', 'true');
  // 「K線」 replaces the old back button: same destination, same symbol.
  await page.getByRole('navigation', { name: '個股頁面' }).getByRole('button', { name: 'K線', exact: true }).click();
  await expect(page).toHaveURL(/page=chart&symbol=2330\.TW/);
});

test('Taiwan financials retain the quarterly controls and do not show a Futu link', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=2330.TW&p=q');
  const period = page.getByRole('group', { name: '期間' });
  await expect(period.getByRole('button', { name: '季度' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('link', { name: '在富途網頁查看財報' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: '在富途 App 開啟' })).toHaveCount(0);
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toBeVisible();
});

test('Taiwan statement table choices have shareable URLs and survive reloads and a new session', async ({ page, isolatedContext }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=2330.TW&p=q&view=table');
  const statements = page.getByRole('group', { name: '報表' });
  await expect(statements.getByRole('button', { name: '損益表', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await statements.getByRole('button', { name: '資產負債', exact: true }).click();
  await expect(page).toHaveURL(/symbol=2330\.TW&p=q&view=table&statement=balance$/);
  await expect(page.getByRole('region', { name: '資產負債數字表，可左右捲動' })).toBeVisible();
  await page.reload();
  await expect(statements.getByRole('button', { name: '資產負債', exact: true })).toHaveAttribute('aria-pressed', 'true');

  await statements.getByRole('button', { name: '現金流', exact: true }).click();
  await expect(page).toHaveURL(/symbol=2330\.TW&p=q&view=table&statement=cashflow$/);
  await expect(page.getByRole('region', { name: '現金流數字表，可左右捲動' })).toBeVisible();
  const sharedUrl = page.url();
  const freshContext = await isolatedContext();
  const freshPage = await freshContext.newPage();
  await mockFinancials(freshPage);
  await freshPage.goto(sharedUrl);
  await expect(freshPage.getByRole('group', { name: '報表' }).getByRole('button', { name: '現金流', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(freshPage.getByRole('region', { name: '現金流數字表，可左右捲動' })).toBeVisible();
  await freshPage.goto(sharedUrl.replace('statement=cashflow', 'statement=unknown'));
  await expect(freshPage.getByRole('group', { name: '報表' }).getByRole('button', { name: '損益表', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await freshContext.close();
});

for (const [statement, label] of [['balance', '資產負債'], ['cashflow', '現金流']] as const) {
  test(`[PR419] saved table preference shares ${statement} from a legacy URL to a fresh visitor`, async ({ page, isolatedContext }) => {
    await mockDeviceAccount(page);
    await mockFinancials(page);
    const legacyUrl = './?page=financials&symbol=2330.TW&p=q';
    await page.goto(legacyUrl);
    await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格', exact: true }).click();
    await expect(page.getByRole('region', { name: '損益表數字表，可左右捲動' })).toBeVisible();
    const preferenceKey = accountPreference('atlas-financials-view-v1');
    await expect.poll(() => page.evaluate((key) => localStorage.getItem(key), preferenceKey)).toBe('table');
    await page.goto('./?page=financials&symbol=2330.TW&p=q&view=chart&statement=cashflow');
    await expect(page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '圖表', exact: true })).toHaveAttribute('aria-pressed', 'true');
    // The mode button is already active while financials are still loading.
    await expect(page.getByRole('group', { name: 'EPS直條圖', exact: true })).toBeVisible();
    expect(await page.evaluate((key) => localStorage.getItem(key), preferenceKey)).toBe('table');

    // Re-enter an old link with no display mode; the sender's saved preference supplies it.
    await page.goto(legacyUrl);
    await expect(page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格', exact: true })).toHaveAttribute('aria-pressed', 'true');
    expect(new URL(page.url()).searchParams.has('view')).toBe(false);
    await page.getByRole('group', { name: '報表' }).getByRole('button', { name: label, exact: true }).click();
    await expect(page.getByRole('region', { name: `${label}數字表，可左右捲動` })).toBeVisible();
    const sharedUrl = page.url();
    expect(new URL(sharedUrl).searchParams.get('statement')).toBe(statement);
    expect.soft(new URL(sharedUrl).searchParams.get('view'), 'The shared link must include the effective table mode').toBe('table');

    // Keep the project device settings but explicitly remove all account/preference storage.
    const freshContext = await isolatedContext({ storageState: { cookies: [], origins: [] } });
    try {
      const freshPage = await freshContext.newPage();
      await mockFinancials(freshPage);
      await freshPage.goto(sharedUrl);
      expect(await freshPage.evaluate((key) => localStorage.getItem(key), preferenceKey)).toBeNull();
      await expect(freshPage.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格', exact: true })).toHaveAttribute('aria-pressed', 'true');
      await expect(freshPage.getByRole('group', { name: '報表' }).getByRole('button', { name: label, exact: true })).toHaveAttribute('aria-pressed', 'true');
      await expect(freshPage.getByRole('region', { name: `${label}數字表，可左右捲動` })).toBeVisible();
    } finally {
      await freshContext.close();
    }
  });

  test(`[PR419] explicit ${statement} link survives periods, reload, K-line and a fresh visitor`, async ({ page, isolatedContext }) => {
    await mockMarketLogin(page);
    await mockFinancials(page);
    await page.goto(`./?page=financials&symbol=2330.TW&tf=1W&p=q&view=table&statement=${statement}`);
    const assertStatement = async (target: Page, period: 'q' | 'a') => {
      await expect(target.getByRole('group', { name: '報表' }).getByRole('button', { name: label, exact: true })).toHaveAttribute('aria-pressed', 'true');
      await expect(target.getByRole('region', { name: `${label}數字表，可左右捲動` })).toBeVisible();
      await expect(target.getByRole('group', { name: '期間' }).getByRole('button', { name: period === 'q' ? '季度' : '年度', exact: true })).toHaveAttribute('aria-pressed', 'true');
      const params = new URL(target.url()).searchParams;
      expect(Object.fromEntries(params)).toMatchObject({ symbol: '2330.TW', tf: '1W', p: period, view: 'table', statement });
      expect(await noHorizontalScroll(target)).toBeLessThanOrEqual(0);
      if ((target.viewportSize()?.width ?? Infinity) <= 1099) {
        const quote = target.getByTestId('financials-header-quote');
        const tabs = target.getByRole('navigation', { name: '個股頁面' });
        await expect(quote).toBeVisible();
        await expect(tabs).toBeVisible();
        expect(await tabs.evaluate(node => getComputedStyle(node.parentElement!).gridArea)).toBe('views');
        const quoteBox = (await quote.boundingBox())!;
        const tabsBox = (await tabs.boundingBox())!;
        expect(tabsBox.x + tabsBox.width).toBeLessThanOrEqual(quoteBox.x + 1);
        expect(tabsBox.y).toBeLessThan(quoteBox.y + quoteBox.height);
        expect(quoteBox.y).toBeLessThan(tabsBox.y + tabsBox.height);
      }
      const scroller = target.getByRole('region', { name: `${label}數字表，可左右捲動` });
      const canScroll = await scroller.evaluate((element) => element.scrollWidth > element.clientWidth);
      if (canScroll) {
        await scroller.evaluate((element) => { element.scrollLeft = element.scrollWidth; });
        await expect.poll(() => scroller.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
      }
    };
    await assertStatement(page, 'q');
    for (const period of ['a', 'q'] as const) {
      await page.getByRole('group', { name: '期間' }).getByRole('button', { name: period === 'q' ? '季度' : '年度', exact: true }).click();
      await assertStatement(page, period);
      await page.reload();
      await assertStatement(page, period);
    }
    await page.getByRole('navigation', { name: '個股頁面' }).getByRole('button', { name: 'K線', exact: true }).click();
    await expect(page).toHaveURL(/page=chart&symbol=2330\.TW&tf=1W$/);
    await expect(page.getByTestId('ohlc-header')).toContainText('O ', { timeout: 20000 });
    await page.getByRole('navigation', { name: '個股頁面' }).getByRole('button', { name: '財務', exact: true }).click();
    await assertStatement(page, 'q');
    const freshContext = await isolatedContext({ storageState: { cookies: [], origins: [] } });
    try {
      const freshPage = await freshContext.newPage();
      await mockFinancials(freshPage);
      await freshPage.goto(page.url());
      await assertStatement(freshPage, 'q');
    } finally {
      await freshContext.close();
    }
  });
}

test('[PR419] legacy and invalid parameters fall back without overriding an explicit chart choice', async ({ page }) => {
  await mockFinancials(page);
  const display = page.getByRole('group', { name: '顯示方式' });
  // The mode controls mount before the financial data. Check the rendered view
  // and let its fonts settle before replacing the document on the next goto.
  const growthChart = page.locator('.fin-card[data-group="growth"] .fin-bar').first();
  await page.goto('./?page=financials&symbol=2330.TW&p=q');
  await expect(display.getByRole('button', { name: '圖表', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(growthChart).toBeVisible();
  await settleLayout(page);
  await page.goto('./?page=financials&symbol=2330.TW&p=q&view=table');
  await expect(page.getByRole('group', { name: '報表' }).getByRole('button', { name: '損益表', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('region', { name: '損益表數字表，可左右捲動' })).toBeVisible();
  await settleLayout(page);
  await page.goto('./?page=financials&symbol=2330.TW&part=reports&p=invalid&view=invalid&statement=unknown');
  await expect(page).toHaveURL(/page=financials&symbol=2330\.TW&part=reports$/);
  await expect(display.getByRole('button', { name: '圖表', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('group', { name: '期間' }).getByRole('button', { name: '年度', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(growthChart).toBeVisible();
  await settleLayout(page);
  await page.goto('./?page=financials&symbol=2330.TW&p=q&view=chart&statement=cashflow');
  await expect(display.getByRole('button', { name: '圖表', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await display.getByRole('button', { name: '表格', exact: true }).click();
  await expect(page.getByRole('region', { name: '現金流數字表，可左右捲動' })).toBeVisible();
  await page.getByRole('group', { name: '報表' }).getByRole('button', { name: '損益表', exact: true }).click();
  await expect(page.getByRole('region', { name: '損益表數字表，可左右捲動' })).toBeVisible();
  expect(new URL(page.url()).searchParams.has('statement')).toBe(false);
  expect(new URL(page.url()).searchParams.get('view')).toBe('table');
});

test('Taiwan annual charts can show all years and a shared table URL survives reload', async ({ page }) => {
  await page.setViewportSize({ width: 340, height: 740 });
  const tcc = readFileSync(resolve(import.meta.dirname, '../../docs/report/financials/1101.TW.json'), 'utf8');
  await mockFinancials(page, {}, { '1101.TW': tcc });
  await page.goto('./?page=financials&symbol=1101.TW&tf=1W&p=a');
  await page.getByRole('group', { name: '成長指標', exact: true }).getByRole('button', { name: '營收', exact: true }).click();
  const revenue = page.getByRole('group', { name: '營收直條圖', exact: true });
  await expect(revenue.locator('.fin-bar')).toHaveCount(10);
  const span = page.getByRole('group', { name: '圖表區間' });
  await span.getByRole('button', { name: '全部年份', exact: true }).click();
  await expect(span.getByRole('button', { name: '全部年份', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(revenue.locator('.fin-bar')).toHaveCount(JSON.parse(tcc).annual.end.length);
  await expect(revenue.getByRole('button', { name: /FY2013 營收/ })).toHaveCount(1);
  await expect(revenue.getByRole('button', { name: /FY2014 營收/ })).toHaveCount(1);
  await expect(page.getByText(/^共 \d+ 年，已全部顯示$/)).toBeVisible();
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);

  const mode = page.getByRole('group', { name: '顯示方式' });
  await mode.getByRole('button', { name: '表格', exact: true }).click();
  await expect(page).toHaveURL(/symbol=1101\.TW&tf=1W&p=a&view=table$/);
  await page.reload();
  await expect(mode.getByRole('button', { name: '表格', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const table = page.locator('.fin-table');
  await expect(table.getByRole('columnheader', { name: /FY2013/ })).toHaveCount(1);
  await expect(table.getByRole('columnheader', { name: /FY2014/ })).toHaveCount(1);
  await page.getByRole('group', { name: '期間' }).getByRole('button', { name: '季度' }).click();
  await expect(page).toHaveURL(/symbol=1101\.TW&tf=1W&p=q&view=table$/);
  await expect(table.locator('thead th').nth(1)).toContainText(/Q[1-4]/);
  await mode.getByRole('button', { name: '圖表', exact: true }).click();
  await expect(page).toHaveURL(/symbol=1101\.TW&tf=1W&p=q&view=chart$/);
});

const stockTabs = (page: Page) => page.getByRole('navigation', { name: '個股頁面' });

test('K線｜財務 keeps the symbol, timeframe and quarterly selection', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockFinancials(page);
  await page.goto('./?page=chart&symbol=AAPL&tf=1W');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ', { timeout: 20000 });
  const tabs = stockTabs(page);
  const chartTab = tabs.getByRole('button', { name: 'K線', exact: true });
  const financialsTab = tabs.getByRole('button', { name: '財務', exact: true });
  await expect(chartTab).toHaveAttribute('aria-current', 'page');
  await expect(financialsTab).not.toHaveAttribute('aria-current', 'page');
  // Touch screens: a 36px-plus target; desktop pointers get the compact one. Both stay on screen.
  const phone = (page.viewportSize()?.width ?? 1440) < 1100;
  await settleLayout(page);
  for (const tab of [chartTab, financialsTab]) {
    const box = await tab.boundingBox();
    if (phone) expect(box!.height).toBeGreaterThanOrEqual(36);
    else expect(box!.height).toBeLessThanOrEqual(34);
    await expect(tab).toBeInViewport();
  }

  await financialsTab.click();
  await expect(page).toHaveURL(/page=financials&symbol=AAPL&tf=1W$/);
  await expect(page.locator('.fin-title')).toContainText('AAPL');
  await expect(financialsTab).toHaveAttribute('aria-current', 'page');
  await openPart(page, 'reports');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  await page.goto('./?page=financials&symbol=AAPL&tf=1W&p=q');
  await expect(page).toHaveURL(/page=financials&symbol=AAPL&tf=1W&p=q$/);

  await tabs.getByRole('button', { name: 'K線', exact: true }).click();
  await expect(page).toHaveURL(/page=chart&symbol=AAPL&tf=1W$/);
  await expect(page.getByTestId('active-symbol')).toHaveText('AAPL');
  await expect(page.getByTestId('ohlc-header')).toContainText('O ', { timeout: 20000 });

  // Returning to financials keeps the chart timeframe and still shows annual figures.
  await stockTabs(page).getByRole('button', { name: '財務', exact: true }).click();
  await expect(page).toHaveURL(/page=financials&symbol=AAPL&tf=1W&p=q$/);
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toHaveCount(1);
  expect(errors).toEqual([]);
});

test('key metrics card: seven tiles on the newest period, with YoY and eight mini bars', async ({ page }) => {
  await mockFinancials(page, {}, { AAPL: stableAAPL2025 });
  await page.goto('./?page=financials&symbol=AAPL&part=overview&p=a');
  const key = page.locator('.fin-key');
  await openFold(key);
  await expect(key.locator('.fin-key-tile')).toHaveCount(7);
  await expect(key.locator('.fin-key-period')).toContainText('FY2025');
  const labels = await key.locator('.fin-key-label').allTextContents();
  expect(labels).toEqual(['營收', '毛利', '淨利', 'EPS', '毛利率', '營業利益率', '淨利率']);
  await expect(key.locator('.fin-key-tile').first().locator('.fin-chip')).toContainText('年增');
  await expect(key.locator('.fin-key-tile').nth(4).locator('.fin-chip')).toContainText('百分點');
  await expect(key.locator('.fin-spark')).toHaveCount(7);
  expect(await key.locator('.fin-spark-bar').count()).toBeGreaterThanOrEqual(40);
  const headlines = await key.locator('.fin-key-value').allTextContents();
  const range = key.getByRole('group', { name: '關鍵指標迷你柱時間軸' });
  await expect(key.locator('.fin-spark').first()).toHaveAttribute('aria-label', /8 期$/);
  const newestRange = await key.locator('.fin-spark').first().getAttribute('aria-label');
  await range.getByRole('button', { name: '縮小時間軸', exact: true }).click();
  await expect(key.locator('.fin-spark').first()).toHaveAttribute('aria-label', /12 期$/);
  await range.getByRole('button', { name: '往前移動時間軸' }).click();
  await expect(range.getByRole('button', { name: '往後移動時間軸' })).toBeEnabled();
  await range.getByRole('button', { name: '放大時間軸', exact: true }).click();
  await expect(key.locator('.fin-spark').first()).toHaveAttribute('aria-label', /8 期$/);
  await expect(key.locator('.fin-spark').first()).not.toHaveAttribute('aria-label', newestRange!);
  await expect(key.locator('.fin-key-value')).toHaveText(headlines);
  await expect(key.locator('.fin-key-period')).toContainText('FY2025');
  await range.getByRole('button', { name: '重設時間軸' }).click();
  await expect(key.locator('.fin-spark').first()).toHaveAttribute('aria-label', newestRange!);
  expect(await key.textContent()).not.toContain('NaN');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('key metrics: a bank shows gross profit as not applicable, not as a number', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=JPM&part=overview&p=a');
  const gross = page.locator('.fin-key-tile').filter({ hasText: '毛利' }).filter({ hasNotText: '毛利率' });
  await expect(gross.locator('.fin-key-reason')).toContainText('不適用（金融業不計毛利）');
  await expect(gross.locator('.fin-key-value')).toHaveText('—');
});

test('YoY line over money and EPS bars only, and the chart range follows the file length', async ({ page }) => {
  await mockFinancials(page, {}, { AAPL: trackedAAPL });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  const growth = page.locator('.fin-card[data-group="growth"]');
  await expect(growth.locator('.fin-yoy-line')).toHaveCount(1);
  expect(await growth.locator('.fin-yoy-dot').count()).toBeGreaterThanOrEqual(9);
  await expect(growth.locator('.fin-legend')).toContainText('年增率（右軸，%）');
  await expect(growth.locator('.fin-bar')).toHaveCount(10);

  const profit = page.locator('.fin-card[data-group="profitability"]');
  await profit.getByRole('button', { name: '毛利率', exact: true }).click();
  await expect(profit.locator('.fin-yoy-line')).toHaveCount(0);
  await profit.getByRole('button', { name: '毛利', exact: true }).click();
  await expect(profit.locator('.fin-yoy-line')).toHaveCount(1);

  const range = page.getByRole('group', { name: '圖表區間' });
  await expect(range.getByRole('button', { name: '10年', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(range.getByRole('button', { name: '15年', exact: true })).toBeEnabled();
  await range.getByRole('button', { name: '5年', exact: true }).click();
  await expect(growth.locator('.fin-bar')).toHaveCount(5);
  await expect(page.locator('.fin-range-note')).toContainText('顯示近 5 年');
  await range.getByRole('button', { name: '15年', exact: true }).click();
  await expect(growth.locator('.fin-bar')).toHaveCount(15);
  await growth.locator('.fin-bar').nth(0).click();
  await expect(growth.locator('.fin-detail')).toContainText('YoY');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toHaveCount(1);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('Taiwan synthetic 60-quarter history enables the full chart range', async ({ page }) => {
  await mockFinancials(page, {}, { '2330.TW': syntheticTaiwan60 });
  await page.goto('./?page=financials&symbol=2330.TW&p=q');
  const quarterRange = page.getByRole('group', { name: '圖表區間' });
  await expect(quarterRange.getByRole('button', { name: '20季', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(quarterRange.getByRole('button', { name: '60季', exact: true })).toBeEnabled();
  await quarterRange.getByRole('button', { name: '60季', exact: true }).click();
  await expect(page.locator('.fin-card[data-group="growth"] .fin-bar')).toHaveCount(60);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('financial bar charts independently zoom and move through their full history', async ({ page }) => {
  await mockFinancials(page, {}, { '2330.TW': syntheticTaiwan60 });
  await page.goto('./?page=financials&symbol=2330.TW&p=q');
  const growth = page.locator('.fin-card[data-group="growth"]');
  const profit = page.locator('.fin-card[data-group="profitability"]');
  const controls = growth.locator('.fin-chart-time');
  await expect(growth.locator('.fin-bar')).toHaveCount(20);
  await controls.getByRole('button', { name: '縮小時間軸', exact: true }).click();
  await expect(growth.locator('.fin-bar')).toHaveCount(30);
  await expect(profit.locator('.fin-bar')).toHaveCount(20);
  const latestLabel = await growth.locator('.fin-bar').last().getAttribute('aria-label');
  await controls.getByRole('button', { name: '往前移動時間軸' }).click();
  await expect(growth.locator('.fin-bar').last()).not.toHaveAttribute('aria-label', latestLabel!);
  const firstPeriod = (await growth.locator('.fin-bar').first().getAttribute('aria-label'))!.match(/^FY\d{4} Q\d/)![0];
  await growth.locator('.fin-bar').first().click();
  await expect(growth.locator('.fin-detail-head > b')).toHaveText(firstPeriod);
  await growth.locator('.fin-bar').first().press('ArrowRight');
  await expect(growth.locator('.fin-bar').nth(1)).toHaveAttribute('aria-pressed', 'true');
  await controls.getByRole('button', { name: '放大時間軸', exact: true }).click();
  await expect(growth.locator('.fin-bar')).toHaveCount(20);
  await controls.getByRole('button', { name: '重設時間軸' }).click();
  await expect(growth.locator('.fin-bar').last()).toHaveAttribute('aria-label', latestLabel!);
  await expect(controls.getByRole('button', { name: '往後移動時間軸' })).toBeDisabled();
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('a short file disables the ranges it cannot fill', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=2330.TW&part=reports');
  const range = page.getByRole('group', { name: '圖表區間' });
  await expect(range.getByRole('button', { name: '5年', exact: true })).toBeDisabled();
  await expect(range.getByRole('button', { name: '10年', exact: true })).toBeDisabled();
  await expect(page.locator('.fin-range-note')).toContainText('已全部顯示');
  await expect(page.locator('.fin-card[data-group="growth"] .fin-bar')).toHaveCount(4);
});

test('three statements: lines switch between values and YoY, absent lines say 此資料源未提供', async ({ page }) => {
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const report = page.getByRole('group', { name: '報表' });
  await expect(report.getByRole('button', { name: '損益表' })).toHaveAttribute('aria-pressed', 'true');
  const table = page.locator('.fin-table');
  await expect(table.locator('tbody th').first()).toContainText('營收');

  await report.getByRole('button', { name: '資產負債' }).click();
  await expect(report.getByRole('button', { name: '資產負債' })).toHaveAttribute('aria-pressed', 'true');
  const liabilities = table.locator('tbody tr').filter({ hasText: '總負債' });
  await expect(liabilities).toContainText('此資料源未提供');
  await expect(liabilities.locator('td').first().locator('.fin-cell-value')).toHaveText('—');

  // Every cell carries its year-over-year change under the value; one switch shows or hides them all.
  const equity = table.locator('tbody tr').filter({ hasText: '權益' });
  await expect(equity.locator('td').first().locator('.fin-cell-yoy')).toHaveCount(1);
  const toggle = page.getByRole('button', { name: '顯示年增率' });
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await toggle.click();
  await expect(table.locator('.fin-cell-yoy')).toHaveCount(0);
  await toggle.click();
  await expect(table.locator('.fin-cell-yoy').first()).toBeVisible();

  await report.getByRole('button', { name: '現金流' }).click();
  await expect(table.locator('tbody tr').filter({ hasText: '資本支出' })).toBeVisible();
  await expect(table.locator('tbody tr').filter({ hasText: '庫藏股' })).toBeVisible();
  await expect(page.locator('.fin-table-note')).toContainText('所有已取得期別');
  await expect(table.locator('.fin-source-row td').last()).toHaveText('SEC');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('ADR page retains period controls and links to Futu and the Taiwan home listing', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=TSM&p=a');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);
  await page.locator('.fin-other-queries > summary').click();
  await expect(page.getByRole('link', { name: '在富途網頁查看財報', exact: true })).toHaveAttribute(
    'href',
    'https://www.futunn.com/stock/TSM-US',
  );
  await expect(page.getByRole('link', { name: '在富途 App 開啟', exact: true })).toHaveAttribute('href', 'ftnn://quote/2/TSM/');
  await expect(page.locator('.fin-home-listing')).toContainText('也可查看');
  await expect(page.locator('.fin-home-link')).toHaveText('2330.TW（台股）財報');
  await expect(page.locator('.fin-home-ratio')).toHaveText('1 ADR ＝ 5 股普通股');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await page.locator('.fin-home-link').click();
  await expect(page).toHaveURL(/symbol=2330\.TW(?:&p=[aq])?$/);
  await expect(page.locator('.fin-title')).toContainText('台積電');
  await expect(page.locator('.fin-home-link')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('foreign file with EPS on the ADR basis: the basis note replaces the per-ordinary-share remark', async ({ page }) => {
  await mockMarketLogin(page); // market-chart needs a LINE login
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockFinancials(page, {}, { TSM: readFileSync(resolve(import.meta.dirname, '../tests/fixtures/financials/adr-rescaled.json'), 'utf8') });
  await page.goto('./?page=financials&symbol=TSM&p=a');
  const notes = page.locator('.fin-notes');
  await expect(notes).toContainText('EPS 以每單位 ADR 計（1 ADR ＝ 5 股普通股，由 SEC 每股數字換算）');
  await expect(notes).not.toContainText('EPS 為每普通股');
  await expect(page.locator('.financials-page')).not.toContainText('EPS 為每普通股');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await openPart(page, 'valuation');
  await expect(page.locator('.pe-river')).toHaveAttribute('data-state', 'unavailable');
  await expect(page.locator('.financials-page')).not.toContainText('EPS 為每普通股');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('same FY2026 Q3 EPS keeps its own denominator on both the quarter strip and growth card', async ({ page }) => {
  const tw = JSON.parse(fixtures['2330.TW']!);
  tw.quarterly = { end: ['2026-09-30'], fy: [2026], fq: [3], src: ['mops'],
    values: { epsDiluted: [29.40], revenue: [990000000000], netIncome: [150000000000] } };
  const adr = { ...tw, market: 'US', symbol: 'TSM', foreignReporter: true, adrRatio: { epsFactor: 5, basis: 'ADR' },
    quarterly: { ...tw.quarterly, src: ['sec'], values: { ...tw.quarterly.values, epsDiluted: [147] } } };
  await mockFinancials(page, {}, { TSM: JSON.stringify(adr), '2330.TW': JSON.stringify(tw) });
  for (const [symbol, value, unit] of [['TSM', '147', '元／ADR'], ['2330.TW', '29.4', '元／普通股']]) {
    await page.goto(`./?page=financials&symbol=${symbol}&part=overview&p=q`);
    const strip = page.getByRole('region', { name: '當季財報' });
    await expect(strip.locator('.fin-quarter-period')).toHaveText('FY2026 Q3 · 變動較去年同季');
    const cell = strip.locator('.fin-quarter-cell').first();
    await expect(cell.locator('.fin-quarter-label')).toHaveText(`EPS·${unit}`);
    await expect(cell.locator('.fin-quarter-value')).toHaveText(value!);
    await openPart(page, 'reports');
    const growth = page.locator('[data-group="growth"]');
    await growth.getByRole('button', { name: 'EPS', exact: true }).click();
    await expect(growth.locator('.fin-headline .fin-big')).toHaveText(value!);
    await expect(growth.locator('.fin-headline .fin-big-unit')).toHaveText(unit!);
    await expect(growth.locator('.fin-headline .fin-period')).toHaveText('FY2026 Q3');
    expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  }
});

test('layout: annual growth (EPS first) and profitability (ratios first), then folded sections', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  await mockFinancials(page, {}, { AAPL: stableAAPL2025 });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await expect(page.getByRole('group', { name: '期間' })).toHaveCount(1);

  // Sample one layout frame so entrance animations cannot move between reads.
  await settleLayout(page);
  const order = await page.evaluate(() => {
    const top = (query: string) => document.querySelector(query)!.getBoundingClientRect().top;
    return {
      growth: top('.fin-card[data-group="growth"]'),
      profit: top('.fin-card[data-group="profitability"]'),
      folds: top('.fin-folds'),
      notes: top('.fin-notes'),
    };
  });
  expect(order.growth).toBeLessThanOrEqual(order.profit);
  expect(order.profit).toBeLessThan(order.folds);
  expect(order.folds).toBeLessThan(order.notes);

  await expect(page.locator('.fin-card[data-group="growth"]')).toHaveAttribute('open', '');
  await expect(page.locator('.fin-card[data-group="profitability"]')).toHaveAttribute('open', '');
  expect(await page.locator('.fin-card[data-group="growth"] .fin-tabs button').allTextContents()).toEqual(['EPS', '營收', '淨利']);
  expect((await page.locator('.fin-card[data-group="profitability"] .fin-tabs button').allTextContents()).slice(0, 3)).toEqual([
    '毛利率',
    '營業利益率',
    '淨利率',
  ]);

  // Folded by default, each with a one-line summary in its head.
  const expectFolded = async (selector: string) => {
    const section = page.locator(selector);
    await expect(section).not.toHaveAttribute('open', '');
    await expect(section.locator('.fin-fold-summary')).not.toHaveText('');
  };
  for (const group of ['nonOperating', 'cashFlow', 'returns', 'strength']) await expectFolded(`.fin-card[data-group="${group}"]`);

  // Opening a folded section shows its content; closing it folds the content away again.
  const cash = page.locator('.fin-card[data-group="cashFlow"]');
  await openFold(cash);
  await expect(cash.locator('.fin-tabs')).toBeVisible();
  await cash.locator(':scope > summary').click();
  await expect(cash).not.toHaveAttribute('open', '');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await page.screenshot({ path: info.outputPath(`financials-layout-${info.project.name}.png`), fullPage: true });

  await openPart(page, 'valuation');
  await expectFolded('[data-group="conservative-pe"]');
  // The river is what 估值 opens on; it still folds.
  const river = page.locator('.pe-river');
  await expect(river).toHaveAttribute('open', '');
  await expect(river.locator('.fin-fold-body')).not.toBeEmpty();
  await river.locator(':scope > summary').click();
  await expect(river).not.toHaveAttribute('open', '');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);

  // 總覽 starts with the quarter strip; the key metrics and the summary under it are already open and still fold.
  await openPart(page, 'overview');
  await expect(page.locator('.fin-quarter')).toHaveCount(1);
  for (const selector of ['.fin-key', '.fin-sumfold']) {
    await expect(page.locator(selector)).toHaveAttribute('open', '');
    await expect(page.locator(selector).locator('.fin-fold-summary')).not.toHaveText('');
  }
  await settleLayout(page);
  const overview = await page.evaluate(() =>
    ['.fin-quarter', '.fin-key', '.fin-sumfold'].map((query) => document.querySelector(query)!.getBoundingClientRect().top));
  expect(overview[0]).toBeLessThan(overview[1]!);
  expect(overview[1]).toBeLessThanOrEqual(overview[2]!);
  const key = page.locator('.fin-key');
  await expect(key.locator('.fin-fold-summary')).toContainText('FY2025');
  await expect(key.locator('.fin-key-tile')).toHaveCount(7);
  await key.locator(':scope > summary').click();
  await expect(key).not.toHaveAttribute('open', '');
  await expect(key.locator('.fin-key-tile').first()).toBeHidden();
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  expect(errors).toEqual([]);
});

test('table: each cell shows its value with the year-over-year change under it; one switch hides them and is remembered', async ({ page }, info) => {
  await mockDeviceAccount(page);
  await mockFinancials(page, {}, { AAPL: trackedAAPL });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  const table = page.locator('.fin-table');
  const revenueCell = table.locator('tbody tr').filter({ hasText: '營收' }).first().locator('td').first();
  await expect(revenueCell.locator('.fin-cell-value')).not.toHaveText('—');
  await expect(revenueCell.locator('.fin-cell-yoy')).toHaveCount(1);
  const toggle = page.getByRole('button', { name: '顯示年增率' });
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await toggle.click();
  await expect(table.locator('.fin-cell-yoy')).toHaveCount(0);
  await expect(revenueCell.locator('.fin-cell-value')).not.toHaveText('—');
  await page.reload();
  await expect(page.locator('.fin-table')).toBeVisible();
  await expect(page.getByRole('button', { name: '顯示年增率' })).toHaveAttribute('aria-pressed', 'false');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await page.getByRole('button', { name: '顯示年增率' }).click();
  await page.locator('.fin-table-card').screenshot({ path: info.outputPath(`financials-table-yoy-${info.project.name}.png`) });
});

test('Taiwan QuarterStrip on a 390px phone has one compact row without overflow', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockFinancials(page);
  await page.goto('./?page=financials&symbol=2330.TW');
  const strip = page.locator('.fin-quarter');
  await expect(strip.locator('.fin-quarter-cell')).toHaveCount(4);
  await expect(strip.locator('.fin-quarter-period')).toContainText('變動較去年同季');
  await expect(strip.locator('.fin-quarter-change').last()).toHaveText(/^[-+]?\d+\.\d 個百分點$/);
  await settleLayout(page);
  const box = (await strip.boundingBox())!;
  expect(box.height).toBeLessThan(230);
  const cells = await strip.locator('.fin-quarter-cell').evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().toJSON()));
  for (let i = 1; i < cells.length; i++) expect(cells[i].left).toBeGreaterThanOrEqual(cells[i - 1].right - 0.5);
  const overflowing = await strip.locator('.fin-quarter-cell').evaluateAll((nodes) => nodes.filter((node) => node.scrollWidth > node.clientWidth + 1).length);
  expect(overflowing).toBe(0);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await strip.screenshot({ path: info.outputPath('financials-strip-390.png') });
  const changes = await strip.locator('.fin-quarter-change').evaluateAll((nodes) => nodes.map((node) => node.getBoundingClientRect().height));
  expect(Math.max(...changes)).toBeLessThan(24);
  // The change line stays inside the cell's padding, a four-digit one too, down to the narrowest phone.
  await strip.locator('.fin-quarter-change').last().evaluate((node) => { node.textContent = '年增 +1234.5 個百分點'; });
  for (const width of [390, 360, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await settleLayout(page);
    const outside = await strip.locator('.fin-quarter-cell').evaluateAll((nodes) => nodes.map((node) => {
      const line = document.createRange();
      line.selectNodeContents(node.querySelector('.fin-quarter-change')!);
      return line.getBoundingClientRect().right - (node.getBoundingClientRect().right - parseFloat(getComputedStyle(node).paddingRight));
    }));
    expect(Math.max(...outside), `${width}px`).toBeLessThanOrEqual(1);
  }
});

test('quarterly chart attributes only the selected disclosed EPS to its 8-K filing', async ({ page }) => {
  const q4 = {
    epsDiluted: 'C',
    epsDilutedSource: 'SEC 8-K EX-99.1',
    epsDilutedEnd: '2026-09-26',
    epsDilutedFiled: '2026-11-02',
  };
  await mockFinancials(page, {}, { AAPL: JSON.stringify({
    version: 1, symbol: 'AAPL', market: 'US', currency: 'USD', fyEndMonth: 9,
    quarterly: {
      end: ['2026-06-30', '2026-09-30', '2026-12-31'],
      fy: [2026, 2026, 2027], fq: [3, 4, 1], src: ['yahoo', 'yahoo', 'yahoo'],
      epsQuality: [q4, q4, null],
      values: { epsDiluted: [null, 2.10, 2.31], epsBasic: [1.65, null, null], revenue: [100e9, 114.477e9, 124e9] },
    },
    split: { adjusted: true, events: [] },
  }) });
  await page.goto('./?page=financials&symbol=AAPL&p=q');
  const growth = page.locator('.fin-card[data-group="growth"]');
  const detail = growth.locator('.fin-detail');
  const source = detail.locator('.fin-source');
  const head = detail.locator('.fin-detail-head');
  const q4Bar = growth.locator('.fin-bar[aria-label^="FY2026 Q4 "]');
  await expect(source).toHaveText('Yahoo');
  await q4Bar.click();
  await expect(source).toHaveText('SEC 8-K EX-99.1');
  await expect(head).toContainText('公告期末 2026/09/26');
  await expect(head).not.toContainText('2026/09/30');
  await expect(detail).toContainText('2.10 美元');
  await growth.getByRole('button', { name: '營收', exact: true }).click();
  await q4Bar.click();
  await expect(source).toHaveText('Yahoo');
  await expect(head).toContainText('期末 2026/09/30');
  await expect(head).not.toContainText('2026/09/26');
  await growth.getByRole('button', { name: 'EPS', exact: true }).click();
  await growth.locator('.fin-bar[aria-label^="FY2026 Q3 "]').click();
  await expect(detail).toContainText('1.65 美元');
  await expect(source).toHaveText('Yahoo');
  await expect(head).not.toContainText('2026/09/26');
});

test('annual provenance identifies Yahoo fields inside official rows', async ({ page }) => {
  const data = JSON.parse(fixtures['AAPL']!);
  const count = data.annual.end.length;
  data.annual.src = Array(count).fill('sec');
  data.annual.fieldSrc = Array.from({ length: count }, () => ({}));
  data.annual.fieldSrc[count - 1] = { cash: 'yahoo' };
  data.annual.values.cash[count - 1] = 123000000;
  await mockFinancials(page, {}, { AAPL: JSON.stringify(data) });
  await page.goto('./?page=financials&symbol=AAPL&p=a');
  await expect(page.locator('.fin-notes')).toContainText('Yahoo Finance 年度欄位回補');
  await expect(page.locator('.fin-notes')).toContainText('現金');
  await page.locator('.fin-card[data-group="growth"] .fin-bar').last().click();
  await expect(page.locator('.fin-card[data-group="growth"] .fin-detail .fin-source')).toContainText('SEC ＋ Yahoo 欄位回補');
  await page.getByRole('group', { name: '顯示方式' }).getByRole('button', { name: '表格' }).click();
  await expect(page.locator('.fin-table').getByText('SEC ＋ Yahoo 欄位回補', { exact: true })).toBeVisible();
});

function conservativePeFinancials(annualEps: number[] = Array(10).fill(10)) {
  const fixture = JSON.parse(fixtures.AAPL!);
  const first = 2026 - annualEps.length;
  fixture.annual = {
    end: annualEps.map((_, i) => `${first + i}-12-31`),
    fy: annualEps.map((_, i) => first + i),
    fq: annualEps.map(() => null), src: annualEps.map(() => 'sec'),
    values: { epsDiluted: annualEps },
  };
  fixture.quarterly = {
    end: Array.from({ length: 7 }, (_, i) => `${2024 + Math.floor(i / 4)}-${['03-31', '06-30', '09-30', '12-31'][i % 4]}`),
    fy: Array.from({ length: 7 }, (_, i) => 2024 + Math.floor(i / 4)),
    fq: Array.from({ length: 7 }, (_, i) => i % 4 + 1),
    src: Array(7).fill('sec'), values: { epsDiluted: [10, 10, 10, 20, 11, 12, 13] },
  };
  fixture.quality.issues = [];
  return JSON.stringify(fixture);
}

test('conservative PE explains eligibility and both inertia calculations at 390px', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockMarketLogin(page);
  await mockFinancials(page, {}, { AAPL: conservativePeFinancials() });
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const section = page.locator('[data-group="conservative-pe"]');
  await expect(section).toContainText('符合適用條件');
  await openFold(section);
  await expect(section).toContainText(/估值參考（日 K 收盤）：USD .* · 2026\/10\/08 · Yahoo/);
  const quarterly = section.getByRole('region', { name: '季度慣性本益比' });
  const annual = section.getByRole('region', { name: '年度慣性本益比' });
  const close = yahooChart('AAPL', '1d').chart.result[0]!.meta.regularMarketPrice;
  await expect(section).toContainText('成長比例 0.0%，平均 EPS 10.00');
  await expect(quarterly.getByText(`${(close / 64).toFixed(1)} 倍`, { exact: true })).toBeVisible();
  await expect(quarterly).toContainText('g1 / g2 / g3：10.0% / 20.0% / 30.0%');
  await expect(quarterly).toContainText('速度 10.0 個百分點；加速度 0.0 個百分點；下一期年增率 40.0%');
  await expect(quarterly).toContainText('預估基期 EPS 20.00（2024 年第 4 季，去年同季，2024/12/31）；預估下一期 EPS 28.00；本益比分母 EPS 64.00');
  await quarterly.getByText('驗算用 EPS', { exact: true }).click();
  await expect(quarterly.getByText('2024/12/31：20.00', { exact: true })).toBeVisible();
  await expect(annual).toContainText('預估基期 EPS 10.00（2025 年度，最近年度，2025/12/31）');
  await expect(annual).toContainText('本益比分母 EPS 10.00');
  await expect(section).toContainText('尚未產生');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  await section.scrollIntoViewIfNeeded();
  if (info.project.name.includes('webkit') && process.env.ATLAS_CONSERVATIVE_PE_SCREENSHOT === '1')
    await page.screenshot({ path: info.outputPath('conservative-pe-390.png'), scale: 'css' });
});

test('conservative PE names the five-year growth rule and lists both unmet conditions', async ({ page }) => {
  await mockMarketLogin(page);
  const files = { AAPL: conservativePeFinancials([6, 7, 8, 9, 10]) };
  await mockFinancials(page, {}, files);
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const section = page.locator('[data-group="conservative-pe"]');
  await expect(section).toContainText('符合適用條件');
  await openFold(section);
  await expect(section).toContainText('適用：近 5 年 EPS 均為正且逐年成長（平均 EPS 8.00）；未達長期穩定條件：年度 EPS 年數不足（5 年，至少 10 年）。');
  await expect(section.getByRole('region', { name: '年度慣性本益比' })).toContainText('本益比分母 EPS');
  files.AAPL = conservativePeFinancials([6, 7, 7, 9, 10]);
  await page.reload();
  await expect(section).toContainText('不適用');
  await openFold(section);
  const reasons = section.getByRole('listitem');
  await expect(reasons.filter({ hasText: '長期穩定（至少 10 年）' })).toContainText('年度 EPS 年數不足（5 年，至少 10 年）');
  await expect(reasons.filter({ hasText: '近 5 年 EPS 逐年成長' })).toContainText('2023/12/31 EPS 未高於前一年（7.00 → 7.00）');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('AI conservative PE keeps a source-linked unquantified narrative when the estimate exceeds evidence', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-11-27T10:00:00Z'));
  await mockMarketLogin(page);
  await mockFinancials(page, {}, { AAPL: conservativePeFinancials() });
  const filingUrl = 'https://www.sec.gov/Archives/edgar/example-10k.htm';
  const report = {
    version: 1, symbol: 'AAPL', generatedAt: '2026-11-27T00:00:00Z',
    baseline: { eps: 10, basis: 'annual', end: '2025-12-31', annualEnd: '2025-12-31', currency: 'USD', shareBasis: 'us-reported', adrRatio: null },
    scenarioEps: 7, affectedEarningsRatio: 0.3, concern: '主要客戶砍單可能降低整體盈餘。',
    evidence: '官方年報列出 19% [Q1] 的營收占比，假設需求下降。',
    confidence: 'high', news: [], segment: null,
    quantitativeCitations: [{ id: 'Q1', kind: 'customer', source: 'official-filing', url: filingUrl, date: '2026-02-05',
      period: '2025-12-31', excerpt: 'The issuer reported 19% of total revenue from a major customer.', number: '19%',
      cap: 0.15, corroborates: false }],
  };
  await page.route('**/report/conservative-pe/AAPL.json', route => route.fulfill({ json: report }));
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const card = page.locator('[data-group="conservative-pe"]');
  await openFold(card);
  const panel = card.getByRole('region', { name: '市場擔憂情境' });
  await expect(panel).toContainText('未量化');
  await expect(panel).toContainText(report.concern);
  await expect(panel).toContainText('信心：低');
  await expect(panel).not.toContainText('假設盈餘損失');
  await expect(panel).not.toContainText('情境本益比');
  await panel.getByText('可核對的量化來源', { exact: true }).click();
  const link = panel.getByRole('link', { name: '2025/12/31 官方申報文件' });
  await expect(link).toBeVisible();
  await expect(link).toHaveAttribute('href', filingUrl);
  await expect(panel).toContainText('公布日 2026/02/05');
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
});

test('AI conservative PE hides an archived-looking report without a verifiable working citation', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-11-27T10:00:00Z'));
  await mockMarketLogin(page);
  await mockFinancials(page, {}, { AAPL: conservativePeFinancials() });
  const report = {
    version: 1, symbol: 'AAPL', generatedAt: '2026-11-27T00:00:00Z',
    baseline: { eps: 10, basis: 'annual', end: '2025-12-31', annualEnd: '2025-12-31',
      currency: 'USD', shareBasis: 'us-reported', adrRatio: null },
    scenarioEps: null, affectedEarningsRatio: null, concern: '沒有可核對出處的測試敘述',
    evidence: '未附原申報連結的文字', riskEvidence: '風險文字不是可以查的出處',
    confidence: 'low', news: [], segment: null, quantitativeCitations: [],
  };
  await page.route('**/report/conservative-pe/AAPL.json', route => route.fulfill({ json: report }));
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const card = page.locator('[data-group="conservative-pe"]');
  await openFold(card);
  await expect(card).toContainText('目前沒有能核對來源的情境報告');
  await expect(card).not.toContainText(report.concern);
  await expect(card.getByRole('region', { name: '市場擔憂情境' })).toHaveCount(0);
});

test('AI conservative PE uses the financial period and suppresses a stale scenario at 390px', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.clock.setFixedTime(new Date('2026-11-27T10:00:00Z'));
  await mockMarketLogin(page);
  await mockFinancials(page, {}, { AAPL: conservativePeFinancials() });
  const report = {
    version: 1, symbol: 'AAPL', generatedAt: '2026-11-27T00:00:00Z',
    baseline: { eps: 10, basis: 'annual', end: '2025-12-31', annualEnd: '2025-12-31', currency: 'USD', shareBasis: 'us-reported', adrRatio: null },
    scenarioEps: 7, affectedEarningsRatio: 0.3, concern: '新機換機需求疲弱，可能壓縮相關市場的獲利。',
    evidence: '依測試財報的 segments 與公開新聞標題，affectedEarningsRatio 假設為三成。',
    confidence: 'medium', provider: 'gemini-hydrogen', model: 'gemini-4-hydrogen',
    news: [{ url: 'https://news.google.com/rss/articles/example', date: '2026-11-25', title: 'Apple earnings — scenario fixture' }],
    segment: { url: 'https://www.sec.gov/Archives/edgar/test.htm', date: '2026-02-05', periodEnd: '2025-12-31',
      metric: 'operating-income', excerpt: 'Segment operating income 40 USD out of consolidated 100 USD', maxRatio: 0.4 },
  };
  let data: Partial<typeof report> = report;
  await page.route('**/my-stock-screener/report/conservative-pe/AAPL.json', route => route.fulfill({ json: data }));
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const card = page.locator('[data-group="conservative-pe"]');
  await openFold(card);
  const panel = card.getByRole('region', { name: '市場擔憂情境' });
  const close = yahooChart('AAPL', '1d').chart.result[0]!.meta.regularMarketPrice;
  await expect(panel).toContainText(`情境本益比 ${(close / 7).toFixed(1)} 倍`);
  await expect(panel).toContainText('估計 EPS 7.00');
  await expect(panel).toContainText('基期 EPS USD 10.00（年度，2025/12/31）');
  await expect(panel).toContainText('假設盈餘損失 30.0%');
  await expect(panel).toContainText('依測試財報的 分部資料 與公開新聞標題，盈餘減損比例 假設為三成。');
  await expect(panel).not.toContainText(/segments|affectedEarningsRatio/);
  await expect(panel).toContainText('AI 分析 2026/11/27 · 分析模型：gemini-4-hydrogen（gemini-hydrogen）');
  await panel.getByText('財報分部營業利益', { exact: true }).click();
  await expect(panel.getByRole('link', { name: '2025/12/31 財報' })).toHaveAttribute('href', report.segment.url);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  if (info.project.name.includes('webkit') && process.env.ATLAS_CONSERVATIVE_PE_AI_SCREENSHOT === '1') {
    await card.getByRole('heading', { name: '方法二：市場擔憂情境' }).evaluate(element => element.scrollIntoView({ block: 'start' }));
    await page.screenshot({ path: info.outputPath('conservative-pe-ai-390.png'), scale: 'css' });
  }
  data = { ...report };
  delete data.model;
  delete data.provider;
  await page.reload();
  await openFold(card);
  await expect(panel).toContainText('分析模型：未記錄');
  await expect(panel).not.toContainText(report.model);
  data = { ...report, generatedAt: '2026-11-18T00:00:00Z', news: [{ ...report.news[0]!, date: '2026-11-17' }] };
  await page.reload();
  await openFold(card);
  // 9 days is within the 37-day frontend grace period.
  await expect(panel).toContainText(`情境本益比 ${(close / 7).toFixed(1)} 倍`);
  await expect(panel).toContainText('AI 分析 2026/11/18');
  data = { ...report, generatedAt: '2026-10-21T00:00:00Z', news: [{ ...report.news[0]!, date: '2026-10-20' }] };
  await page.reload();
  await openFold(card);
  await expect(card).toContainText('AI 分析已逾期，等待重新分析');
  await expect(panel).toHaveCount(0);
  await expect(card).not.toContainText(report.concern);
});


test('stock digest displays only current-symbol recent rows and hides missing data', async ({ page }, info) => {
  await mockFinancials(page);
  await page.route('**/report/stock-digest.json', route => {
    const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Taipei', year: 'numeric', month: '2-digit', day: '2-digit' }).format(Date.now());
    return route.fulfill({ json: { version: 1, generatedAt: new Date().toISOString(), stocks: {
      AAPL: [{ kind: 'gross-margin', date: today, period: '2026Q3', before: 42.1, after: 38.6 },
        { kind: 'sec-restatement', date: '2000-01-01', period: '1999-12-31' }],
    } } });
  });
  await page.goto('./?page=financials&symbol=AAPL');
  const banner = page.getByRole('region', { name: '近期異動摘要' });
  await expect(banner).toContainText('2026Q3 毛利率 42.1% → 38.6%');
  await expect(banner.locator('li')).toHaveCount(1);
  expect(await noHorizontalScroll(page)).toBeLessThanOrEqual(0);
  if (info.project.name === 'mobile-chromium' && page.viewportSize()?.width === 390)
    await page.screenshot({ path: info.outputPath('stock-digest-390.png') });
  const response = page.waitForResponse(r => r.url().endsWith('/stock-digest.json'));
  await page.goto('./?page=financials&symbol=JPM');
  await response;
  await expect(page.locator('.fin-title')).toContainText('JPM');
  await expect(banner).toHaveCount(0);
});

test('stock digest ignores legacy reversals on listed and OTC Taiwan financial pages', async ({ page }) => {
  const date = '2026-11-27';
  await page.clock.setFixedTime(new Date(date + 'T17:00:00+08:00'));
  const reports = Object.fromEntries(['2382.TW', '3105.TWO'].map(symbol =>
    [symbol, JSON.stringify({ ...JSON.parse(fixtures['2330.TW']!), symbol })]));
  await mockFinancials(page, {}, reports);
  await mockForecastCalendar(page);
  const legacy = [{ kind: 'foreign-reversal', date, direction: 'buy' }, { kind: 'trust-reversal', date, direction: 'sell' }];
  await page.route('**/report/stock-digest.json', route => route.fulfill({ json: {
    version: 1, generatedAt: date + 'T00:00:00Z', stocks: {
      '2382.TW': [...legacy, { kind: 'operating-margin', date, period: '2026Q3', before: 7, after: 11 }],
      '3105.TWO': legacy,
    },
  } }));
  const banner = page.getByRole('region', { name: '近期異動摘要' });
  await page.goto('./?page=financials&symbol=2382.TW');
  await expect(banner.locator('li')).toHaveText(['2026/11/27 · 2026Q3 營益率 7.0% → 11.0%（+4.0 個百分點）']);
  const response = page.waitForResponse(r => r.url().endsWith('/stock-digest.json'));
  await page.goto('./?page=financials&symbol=3105.TWO');
  await response;
  await expect(page.locator('.fin-title')).toContainText('3105');
  await expect(banner).toHaveCount(0);
});

test('Taiwan monthly revenue chart preserves gaps and reuses financial time controls', async ({ page }) => {
  await mockFinancials(page);
  const rows = ['2025-10', '2026-09', '2026-10'].map((month, i) => ({
    month, revenue: i === 2 ? -689729000 : (i + 1) * 100000000, priorMonthRevenue: 100000000,
    priorYearRevenue: i === 2 ? -125906000 : 100000000, reported: true,
    mom: i === 2 ? -789.729 : i * 100, yoy: i === 2 ? null : i * 100,
  }));
  await page.route('**/my-stock-screener/report/tw-monthly-revenue.json', route => route.fulfill({ json: {
    version: 1, unit: 'TWD', asOf: '2026-10', generatedAt: '2026-11-29',
    coverage: { month: '2026-10', reported: 1, expected: 10 },
    items: { '2330.TW': { rows, yoy3: null } },
  } }));
  await page.goto('./?page=financials&symbol=2330.TW&part=overview&p=a');
  const card = page.getByRole('region', { name: '台股月營收' });
  await expect(card).toContainText('10 月營收公布中（1/10 家）');
  await expect(card).toContainText('2026/10：-6.9 億元');
  await expect(card.locator('.fin-chart-window')).toContainText('2025/11 – 2026/10');
  await expect(card).toContainText('月增 -789.73% · 年增 —');
  await expect(card).toContainText('近三月累計年增：—');
  await expect(card).not.toContainText('—%');
  await expect(card.getByRole('button', { name: '2026/10 營收 -6.9 億元，年增 —', exact: true })).toHaveClass(/negative/);
  await card.getByRole('button', { name: '2026/09 營收 2 億元，年增 100%', exact: true }).click();
  await expect(card).toContainText('月增 100% · 年增 100%');
  const axis = card.getByRole('group', { name: '月營收與年增率時間軸' });
  await expect(axis).toContainText('12 月');
  await axis.getByRole('button', { name: '縮小時間軸' }).click();
  await expect(axis).not.toContainText('12 月');
  await axis.getByRole('button', { name: '重設時間軸' }).click();
  await expect(axis).toContainText('12 月');
  await expect(card.getByRole('group', { name: '月營收與年增率', exact: true })).toBeVisible();
});

test('conservative PE shows exact filing risk and separate US-only mechanical stress', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-11-27T10:00:00Z'));
  await mockMarketLogin(page);
  await mockFinancials(page, {}, { AAPL: conservativePeFinancials() });
  const baseline = { eps: 10, basis: 'annual', end: '2025-12-31', annualEnd: '2025-12-31', currency: 'USD',
    shareBasis: 'us-reported', adrRatio: null };
  const segment = { url: 'https://www.sec.gov/Archives/edgar/test.htm', date: '2026-02-05', periodEnd: '2025-12-31',
    metric: 'operating-income', excerpt: 'Hardware: reported operating income share of 40%', maxRatio: 0.4 };
  const risk = 'Loss of key customers could materially reduce demand for our products.';
  const generatedAt = '2026-11-27T00:00:00Z';
  const valid = {
    version: 1, promptVersion: 3, symbol: 'AAPL', generatedAt, baseline, scenarioEps: 8, affectedEarningsRatio: 0.2,
    concern: '公司揭露的可能性，不代表風險已發生。', evidence: '引用公開財報已知分部與風險。', confidence: 'low',
    provider: 'groq-qwen', model: 'mock', news: [], riskEvidence: risk, segment,
  };
  let report = valid;
  await page.route('**/report/conservative-pe/AAPL.json', route => route.fulfill({ json: report }));
  let stressRequests = 0;
  await page.route('**/report/conservative-pe-stress.json', route => {
    stressRequests++;
    return route.fulfill({ json: { version: 1, generatedAt, haircut: 0.3, rows: {
      AAPL: { baseline, stressRatio: 0.12, stressEps: 8.8,
        segment: { name: 'Hardware', metric: segment.metric, excerpt: segment.excerpt,
          ratio: 0.4, url: segment.url, date: segment.date, periodEnd: segment.periodEnd } },
    } } });
  });
  await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
  const card = page.locator('[data-group="conservative-pe"]');
  await openFold(card);
  const scenario = card.getByRole('region', { name: '市場擔憂情境' });
  await expect(scenario.getByText(`引用的風險因素：${risk}`, { exact: true })).toBeVisible();
  await expect(scenario).toContainText('信心：低');
  await expect(scenario).toContainText('假設盈餘損失 20.0%');
  await expect(scenario.getByText('新聞來源（標題')).toHaveCount(0);
  await scenario.getByText('財報分部營業利益', { exact: true }).click();
  const legacyFiling = scenario.getByRole('link', { name: '2025/12/31 財報' });
  await expect(legacyFiling).toBeVisible();
  await expect(legacyFiling).toHaveAttribute('href', segment.url);
  const stress = card.locator('[aria-label="機械壓力測試"]');
  await expect(stress).toContainText('機械壓力測試（非 AI、非預測）：最大部門利潤減少 30%');
  const close = yahooChart('AAPL', '1d').chart.result[0]!.meta.regularMarketPrice;
  await expect(stress).toContainText(`壓力本益比 ${(close / 8.8).toFixed(1)} 倍`);
  await expect(stress).toContainText('EPS 8.80');
  await expect(stress.getByRole('link', { name: 'Hardware（40.0%）' })).toBeVisible();
  await expect(scenario.locator('[aria-label="機械壓力測試"]')).toHaveCount(0);
  expect(stressRequests).toBe(1);
  report = { ...valid, promptVersion: 2, scenarioEps: 7, affectedEarningsRatio: 0.3 };
  await page.reload();
  await openFold(card);
  await expect(card).toContainText('尚未產生（資料暫時無法取得）');
  await expect(card).not.toContainText('目前沒有能核對來源的情境報告');
  await expect(scenario).toHaveCount(0);
  await expect(stress).toBeVisible();
  expect(stressRequests).toBe(2);
  await page.goto('./?page=financials&symbol=2330.TW&part=valuation&p=a');
  await openFold(card);
  await expect(card).toContainText('市場擔憂情境');
  await expect(stress).toHaveCount(0);
  expect(stressRequests).toBe(2);
});

test('statement YoY: zero buybacks and tax changes are not company profits or losses', async ({ page }) => {
  const financials = {
    version: 1, symbol: 'AVGO', market: 'US', currency: 'USD',
    annual: {
      end: ['2023-10-31', '2024-10-31', '2025-10-31'],
      values: { revenue: [90, 110, 130], taxProvision: [1, -1, 8.5], buybacks: [0, 0, 78.5], netIncome: [-3, -2, 3] },
    },
  };
  await mockFinancials(page, {}, { AVGO: JSON.stringify(financials) });
  await page.goto('./?page=financials&symbol=AVGO&p=a&view=table&statement=cashflow');
  const yoy = (label: string) => page.locator('.fin-table tbody tr').filter({ has: page.getByText(label, { exact: true }) }).locator('.fin-cell-yoy');
  await expect(yoy('庫藏股')).toHaveText(['轉正', '兩期皆零', '—']);
  await page.getByRole('group', { name: '報表' }).getByRole('button', { name: '損益表' }).click();
  await expect(yoy('所得稅').first()).toHaveText('轉正');
  await expect(yoy('淨利').first()).toHaveText('轉盈');
});

test.describe('financial peer comparison', () => {
  test('peer median shows the valid count per metric and recalculates when a peer is removed', async ({ page }) => {
    const symbols = ['AAPL', 'AAA', 'BBB', 'CCC', 'DDD'];
    await mockSite(page, {
      universe: {
        fields: ['symbol', 'name', 'industry', 'marketCap'],
        markets: { US: { rows: symbols.map((symbol, index) => [symbol, symbol, 'Test hardware', 100 - index]) } },
      },
    });
    const statements = new Map(symbols.map((symbol, index) => {
      const revenue = 100 + index * 10;
      const grossMargin = index === 0 ? 90 : index * 10;
      return [symbol, {
        version: 1, symbol, market: 'US', currency: index === 3 ? 'EUR' : 'USD', fyEndMonth: 9,
        annual: {
          end: ['2024-09-28', '2025-09-27'],
          // The fourth peer looks aligned in the nominal report file, but its actual SEC end is older.
          ...(index === 4 ? { secEnd: [null, '2025-08-02'] } : {}),
          values: { revenue: [100, revenue], grossProfit: [20, revenue * grossMargin / 100] },
        },
      }] as const;
    }));
    const requests: string[] = [];
    let releaseLast!: () => void;
    const lastResponse = new Promise<void>((resolve) => { releaseLast = resolve; });
    await page.route('**/report/financials/*.json', async (route) => {
      const symbol = new URL(route.request().url()).pathname.split('/').at(-1)!.replace(/\.json$/, '');
      requests.push(symbol);
      if (symbol === 'DDD') await lastResponse;
      const json = statements.get(symbol);
      return json ? route.fulfill({ json }) : route.fulfill({ status: 404 });
    });

    await page.goto('./?page=financials&symbol=AAPL&part=valuation&p=a');
    await expect(page.locator('.fin-title')).toContainText('AAPL');
    await expect.poll(() => [...requests]).toEqual(['AAPL']);
    await page.locator('.fin-peers > summary').click();
    const table = page.getByRole('table', { name: '同業財報比較' });
    await expect(table).toBeVisible();
    await expect(table.getByText('計算中')).toBeVisible();
    await expect.poll(() => requests.includes('DDD')).toBe(true);
    releaseLast();
    const peers = page.locator('.fin-peers');
    const limit = peers.getByText(/已選滿 4 家，請先在表格右側移除一家/);
    await expect(limit).toHaveCount(0);
    await expect(peers).toContainText('目前未納入中位數：DDD。');
    const search = peers.getByRole('combobox');
    await search.fill('NVDA');
    await peers.getByRole('option', { name: /NVDA/ }).first().click();
    await expect(limit).toBeVisible();
    await expect(table.getByRole('button', { name: 'NVDA', exact: true })).toHaveCount(0);
    const excluded = table.getByRole('row', { name: /DDD.*2025-08-02/ });
    await expect(excluded).toContainText('報表日期 2025-09-27');
    await expect(excluded).toContainText('不納入：沒有期末日相差 14 天內的資料');
    const median = table.getByRole('row', { name: /所選同業中位數/ });
    await expect(median.getByRole('cell').nth(0)).toHaveText('+20.00% （3 家）');
    await expect(median.getByRole('cell').nth(2)).toHaveText('+20.00% （3 家）');
    await expect(median.getByRole('cell').nth(4)).toHaveText('— （0 家）');
    expect([...requests].sort()).toEqual([...symbols].sort());

    await table.getByRole('button', { name: '移除比較 BBB' }).click();
    await expect(table.getByRole('button', { name: 'BBB' })).toHaveCount(0);
    await expect(limit).toHaveCount(0);
    await expect(peers.getByRole('combobox')).toBeVisible();
    await expect(median.getByRole('cell').nth(0)).toHaveText('— （2 家）');
    await expect(median.getByRole('cell').nth(2)).toHaveText('— （2 家）');
    expect([...requests].sort()).toEqual([...symbols].sort());

    await table.getByRole('button', { name: 'AAA', exact: true }).click();
    await expect(page.locator('.fin-title')).toContainText('AAA');
    await page.locator('.fin-peers > summary').click();
    await expect(table.getByRole('button', { name: '移除比較 BBB' })).toBeVisible();
    await expect(table.getByRole('button', { name: '移除比較 AAPL' })).toBeVisible();
    // AAA has no quarterly file, so the page falls back to annual; peers follow the shown period.
    await page.goto('./?page=financials&symbol=AAA&part=valuation&p=q');
    await page.locator('.fin-peers > summary').click();
    await expect(page.locator('.fin-peers')).toContainText('目前比較年度');
    await expect(table.getByText('這檔股票沒有可對齊的期間')).toHaveCount(0);
    await expect(table.getByRole('row', { name: /所選同業中位數/ })).toBeVisible();
  });
});


test('batch14 A7 A9 A11 A12 financial cards disclose their own period and omit off-tab sections', async ({ page }) => {
  const fixture = JSON.parse(fixtures.AAPL!);
  const index = fixture.quarterly.end.length - 1;
  const latest = `FY${fixture.quarterly.fy[index]} Q${fixture.quarterly.fq[index]}`;
  for (const key of ['operatingCashFlow', 'capex', 'freeCashFlow']) {
    if (fixture.quarterly.values[key]) fixture.quarterly.values[key][index] = null;
  }
  await mockFinancials(page, {}, { AAPL: JSON.stringify(fixture) });
  await page.route('**/report/insider-buys-us.json', route => route.fulfill({ status: 503 }));
  await page.goto('./?page=financials&symbol=AAPL&p=q');
  const growth = page.locator('.fin-card[data-group="growth"]');
  await expect(growth.locator(':scope > summary')).toContainText(latest);
  await expect(growth.locator('.fin-chips')).toContainText(/FY\d{4} Q\d – FY\d{4} Q\d/);
  await expect(page.locator('.fin-card[data-group="cashFlow"] > summary')).toContainText('此欄位尚無資料，顯示');
  await expect(page.getByText('其他財報查詢', { exact: true })).toBeVisible();
  const expectNoOffTabSections = async () => {
    await expect(page.getByText('價量分析 · 異常量與放量／縮量比例')).toHaveCount(0);
    await expect(page.getByText('SEC 8-K 重大事件雷達')).toHaveCount(0);
    await expect(page.getByText('美股內部人買進資料暫時無法取得。')).toHaveCount(0);
  };
  await expectNoOffTabSections();
  await openPart(page, 'valuation');
  await expect(page.locator('.pe-river')).toBeVisible();
  await expectNoOffTabSections();
  await openPart(page, 'overview');
  await expect(page.locator('.fin-sumfold > summary')).toContainText(/EPS CAGR.*FY\d{4}.*FY\d{4}/);
  await expectNoOffTabSections();
});


test('latest SEC 10-Q supplement distinguishes an unfilled quarterly cash flow from the newest balance and tax', async ({ page }) => {
  // Freeze the receipted periods and few relevant numbers; don't depend on the nightly writer.
  const receipt = { cik: '0001045810', accession: '0001045810-26-000101', filed: '2026-12-09', form: '10-Q' };
  const quarterly = {
    end: ['2026-01-25', '2026-04-26', '2026-07-26', '2026-10-31'],
    secEnd: ['2026-01-25', '2026-04-26', '2026-07-26', '2026-10-25'],
    fy: [2026, 2027, 2027, 2027], fq: [4, 1, 2, 3],
    src: ['sec', 'sec', 'sec', 'sec'], secIncomeFiling: [null, null, null, receipt],
    values: {
      revenue: [68_000e6, 81_000e6, 96_221e6, 115_844e6], netIncome: [43_000e6, 53_000e6, 59_688e6, 65_287e6], epsDiluted: [1.71, 2.02, 2.46, 2.7],
      operatingIncome: [47_000e6, 52_000e6, 63_734e6, 77_520e6], pretaxIncome: [52_000e6, 64_000e6, 71_507e6, 79_017e6], taxProvision: [9000e6, 11000e6, 11_819e6, 13_730e6],
      operatingCashFlow: [17_000e6, 21_000e6, 24_077e6, null], capex: [2000e6, 2200e6, 2677e6, null],
      equity: [157_293e6, 190_000e6, 228_984e6, 266_666e6], totalAssets: [206_803e6, 255_000e6, 320_272e6, 372_188e6], totalDebt: [8468e6, 8000e6, 33_366e6, 32_371e6],
    },
  };
  const base = JSON.parse(trackedNVDA);
  await mockFinancials(page, {}, { NVDA: JSON.stringify({ ...base, quarterly }) });
  await page.goto('./?page=financials&symbol=NVDA&p=q');
  for (const group of ['nonOperating', 'returns', 'strength']) {
    const summary = page.locator(`.fin-card[data-group="${group}"] > summary`);
    await expect(summary).toContainText('FY2027 Q3');
    await expect(summary).not.toContainText('顯示 FY2027 Q2');
  }
  const cash = page.locator('.fin-card[data-group="cashFlow"]');
  await expect(cash.locator(':scope > summary')).toContainText(
    'FY2027 Q3 SEC 補值尚無可驗證的單季數值（不以累計替代），顯示 FY2027 Q2',
  );
  await cash.locator(':scope > summary').click();
  await expect(cash.locator('.fin-headline .fin-period')).toHaveText('FY2027 Q2');
});

test('a blank US statement cell has its reason one tap away, and a missing reason file changes nothing', async ({ page }, info) => {
  const aapl = JSON.parse(fixtures.AAPL!) as { quarterly: { end: string[]; values: Record<string, (number | null)[]> } };
  aapl.quarterly.values.revenue = aapl.quarterly.end.map(() => null);
  aapl.quarterly.values.netIncome![aapl.quarterly.end.length - 1] = null;
  const half = { ...JSON.parse(fixtures.AAPL!), symbol: 'NVO' } as typeof aapl;
  for (const field of ['revenue', 'netIncome', 'epsBasic', 'epsDiluted', 'grossProfit', 'costOfRevenue', 'operatingCashFlow'])
    half.quarterly.values[field] = half.quarterly.end.map(() => null);
  await mockFinancials(page, {}, { AAPL: JSON.stringify(aapl), NVO: JSON.stringify(half) });
  let ready = true;
  await page.route('**/report/statement-gaps.json', (route) => ready ? route.fulfill({ json: {
    version: 1, asOf: '2026-12-22',
    texts: { a: '銀行只申報細項，沒有總營收', b: '等 SEC 更新', c: 'SEC 只有這家公司的半年報數字，沒有單季' },
    companies: { AAPL: { gaps: { a: ['q:*:revenue'], b: [`q:${aapl.quarterly.end.at(-1)}:netIncome`] } }, NVO: { freq: 'c' } },
  } }) : route.fulfill({ status: 404 }));
  await page.goto('./?page=financials&symbol=AAPL&view=table');
  const note = page.locator('.fin-gap-note');
  await note.locator('summary').click();
  await expect(note).toContainText('為什麼有空白（2 項）');
  await expect(note).toContainText('銀行只申報細項，沒有總營收。');
  await expect(note).toContainText('等 SEC 更新。');
  await note.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath('gap-note.png') });
  await page.goto('./?page=financials&symbol=NVO');
  await expect(page.locator('.fin-quarter')).toContainText('SEC 只有這家公司的半年報數字，沒有單季。');
  await page.screenshot({ path: info.outputPath('gap-half.png') });
  ready = false;
  await page.goto('./?page=financials&symbol=AAPL&view=table');
  await expect(page.locator('.fin-table')).toBeVisible();
  await expect(note).toHaveCount(0);
});
