import { expect, type Page } from '@playwright/test';
import { test } from '../e2e-support/test';
import { settleLayout } from './layout';
import { mockSite } from './mocks';

const weeklyAsset = '**/my-stock-screener/sentiment/sentiment-latest.json';
const marketNav = (page: Page) => page.getByRole('navigation', { name: '市場分頁' });

test('the weekly sentiment entry renders the real labelled seed without mixing daily-report data', async ({ page }, info) => {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/latest.json', route => route.fulfill({ status: 503 }));
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  await page.goto('./?page=markets&market=tw');
  const sentiment = marketNav(page).getByRole('link', { name: '股市情緒', exact: true });
  await expect(sentiment).toHaveAttribute('href', '?page=sentiment');
  await sentiment.click();
  await expect(page).toHaveURL(/\?page=sentiment$/);
  await expect(sentiment).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { level: 1, name: '股市情緒' })).toBeVisible();
  const body = page.locator('.sentiment-page');
  await expect(body.getByText('試跑範例 · 非正式報告', { exact: true })).toBeVisible();
  await expect(body.getByText('採樣期間 未提供', { exact: true })).toBeVisible();
  await expect(body.locator('time').first()).toHaveAttribute('datetime', '2026-12-14');
  await expect(body.getByText(/線上聲量占比，不代表實際部位.*不是投資建議/)).toBeVisible();
  const summary = body.getByRole('region', { name: '試跑重點' });
  await expect(summary).not.toContainText('占比最高');
  await expect(summary).not.toContainText('並列最高');
  await expect(summary.getByRole('listitem')).toHaveCount(0);
  const tw = body.getByRole('table', { name: '台股看多看空比例' });
  const us = body.getByRole('table', { name: '美股看多看空比例' });
  expect(await summary.evaluate(node => !!(node.compareDocumentPosition(document.querySelector('.sentiment-table')!) & Node.DOCUMENT_POSITION_FOLLOWING))).toBe(true);
  for (const table of [tw, us]) await expect(table.getByRole('row')).toHaveCount(4);
  const taiwanRetail = tw.getByRole('row', { name: /散戶網路評論/ });
  await expect(taiwanRetail).toContainText('6,765 則');
  await expect(taiwanRetail).toContainText('含離題');
  await expect(taiwanRetail.getByText('看空 42.5%', { exact: true })).toBeVisible();
  await expect(us.getByRole('row', { name: /散戶網路評論/ })).toContainText('未提供');
  await expect(us.getByRole('row', { name: /散戶網路評論/ })).not.toContainText('0 則');
  const usYouTube = us.getByRole('row', { name: /YouTube/ });
  await expect(usYouTube).toContainText('13 支');
  await expect(usYouTube).not.toContainText(/看[多空]|中立|%|與上週比/);
  for (const table of [tw, us]) {
    await expect(table.getByRole('row', { name: /YouTube/ }).getByText('未經人工驗證，暫不採計', { exact: true })).toBeVisible();
  }
  const usAnalysts = us.getByRole('row', { name: /分析師評論/ });
  await expect(usAnalysts).toContainText('19 則');
  await expect(usAnalysts.getByText('看空 68.4%', { exact: true })).toBeVisible();
  await expect(body.locator('.sentiment-highlights').getByRole('link')).toHaveCount(0);
  await expect(body.getByText('未提供與上週比較。')).toHaveCount(2);
  await settleLayout(page);
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  expect(await sentiment.evaluate(el => el.getBoundingClientRect().width)).toBeGreaterThanOrEqual(44);
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await page.screenshot({ path: info.outputPath('pwa-atlas-sentiment-390.png'), scale: 'css' });
  }
});

const sampleCohort = (bullish_pct: number, bearish_pct: number, neutral_pct: number, sample_size: number) => ({
  bullish_pct, bearish_pct, neutral_pct, sample_size,
  wow_change_pp: { bullish: 5, bearish: -3, neutral: -2 },
});
const syntheticReport = (week: '20' | '27') => ({
  schema_version: 1, kind: 'report', sample_date: null,
  generated_at: `2026-12-${week}T22:00:00+08:00`,
  period: { start: `2026-12-${week === '20' ? '14' : '21'}`, end: `2026-12-${week}` },
  markets: {
    tw: { retail: null, youtube: null, analysts: week === '20' ? sampleCohort(55, 25, 20, 20) : sampleCohort(20, 60, 20, 35) },
    us: { retail: null, youtube: null, analysts: sampleCohort(30, 30, 40, 10) },
  },
  summary: `自動化驗收用報告 ${week}`,
  highlights: [{
    market: 'tw', stance: 'bearish', summary: '合成測試論點', source_name: '驗收來源',
    date: `2026-12-${week}`, url: 'https://example.org/sentiment-fixture',
  }],
  excluded: { tw: { retail: null, youtube: null, analysts: 0 }, us: { retail: null, youtube: null, analysts: null } },
  notes: ['僅測試使用的合成資料。'],
});

test('the weekly report never infers a leading opinion and does not count unverified YouTube in either market', async ({ page }) => {
  await mockSite(page);
  const base = syntheticReport('20');
  const report = {
    ...base,
    markets: {
      tw: { ...base.markets.tw, youtube: sampleCohort(90, 0, 10, 200) },
      us: { ...base.markets.us, analysts: null, youtube: sampleCohort(45, 45, 10, 300) },
    },
  };
  await page.route(weeklyAsset, route => route.fulfill({ json: report }));
  await page.goto('./?page=sentiment');
  const summary = page.getByRole('region', { name: '本週觀察' });
  await expect(summary).toContainText('自動化驗收用報告 20');
  await expect(summary).not.toContainText(/最高|55\.0%|90\.0%|45\.0%|200 支|300 支/);
  const tw = page.getByRole('table', { name: '台股看多看空比例' });
  const us = page.getByRole('table', { name: '美股看多看空比例' });
  for (const [table, count] of [[tw, '200 支'], [us, '300 支']] as const) {
    const youtube = table.getByRole('row', { name: /YouTube/ });
    await expect(youtube.getByText('未經人工驗證，暫不採計', { exact: true })).toBeVisible();
    await expect(youtube).toContainText(count);
    await expect(youtube).not.toContainText(/看[多空]|中立|%|與上週比/);
  }
  await expect(tw.getByRole('row', { name: /分析師評論/ })).toContainText('看多 55.0%');
  await expect(page.getByRole('region', { name: '美股' })).toContainText('未提供與上週比較。');
});

test('one data path replaces the weekly report and recovers from invalid and unavailable data without a route change', async ({ page }) => {
  await mockSite(page);
  let version: 'invalid' | 'error' | '20' | '27' = 'invalid';
  await page.route(weeklyAsset, route => {
    if (version === 'invalid') return route.fulfill({ status: 200, body: '<html>not a sentiment report</html>' });
    if (version === 'error') return route.fulfill({ status: 503 });
    return route.fulfill({ json: syntheticReport(version) });
  });
  await page.goto('./?page=sentiment');
  const failure = page.getByRole('alert').filter({ hasText: '無法顯示股市情緒報告' });
  await expect(failure).toBeVisible();
  version = 'error';
  const rejects = page.waitForResponse(response => response.url().endsWith('/sentiment-latest.json') && response.status() === 503);
  await failure.getByRole('button', { name: '重新載入', exact: true }).click();
  await rejects;
  await expect(failure).toBeVisible();
  version = '20';
  await failure.getByRole('button', { name: '重新載入', exact: true }).click();
  const report = page.locator('.sentiment-page');
  await expect(report.getByText('自動化驗收用報告 20', { exact: true })).toBeVisible();
  await expect(report.getByText('最新一期報告', { exact: true })).toBeVisible();
  await expect(report.getByText(/產生時間 2026\/12\/20 22:00（台北）/)).toBeVisible();
  await expect(report.getByText('台股 · 分析師評論：0 則')).toBeVisible();
  const tw = report.getByRole('table', { name: '台股看多看空比例' });
  await expect(tw.getByRole('row', { name: /YouTube/ })).toContainText('未經人工驗證，暫不採計');
  await expect(tw.getByRole('row', { name: /YouTube/ })).toContainText('未提供');
  await expect(tw.getByRole('row', { name: /YouTube/ })).not.toContainText('0 支');
  await expect(tw).toContainText('看多 +5');
  await expect(tw).toContainText('看空 −3');
  const source = report.getByRole('link', { name: '驗收來源（另開分頁）' });
  await expect(source).toHaveAttribute('href', 'https://example.org/sentiment-fixture');
  await expect(source).toHaveAttribute('rel', 'noopener noreferrer');
  expect((await source.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await source.focus();
  await expect(source).toBeFocused();

  version = '27';
  await report.getByRole('button', { name: '重新整理報告' }).click();
  await expect(report.getByText('自動化驗收用報告 27', { exact: true })).toBeVisible();
  await expect(report.getByText('自動化驗收用報告 20', { exact: true })).toHaveCount(0);
  await expect(tw).toContainText('35 則');
  await expect(tw).toContainText('看空 60.0%');
  await expect(report.locator('time[datetime="2026-12-27T22:00:00+08:00"]')).toHaveCount(1);
  await expect(page).toHaveURL(/\?page=sentiment$/);
  await page.reload();
  await expect(report.getByText('自動化驗收用報告 27', { exact: true })).toBeVisible();
});


test('500px and 390px sample descriptions open outside the narrow table column', async ({ page }, info) => {
  await mockSite(page);
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  await page.goto('./?page=sentiment');
  for (const width of [500, 390]) {
    await page.setViewportSize({ width, height: 844 });
    const panel = page.getByRole('region', { name: '台股', exact: true });
    const details = panel.locator('details');
    await expect(panel.locator('.sentiment-basis').first()).toBeHidden();
    await expect(details.getByText(/含離題/)).toBeHidden();
    await details.locator('summary').click();
    await expect(details.getByText(/含離題/)).toBeVisible();
    expect(await details.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    await page.screenshot({ path: info.outputPath('batch20-sentiment-' + width + '.png') });
    await details.locator('summary').click();
  }
});

const taifexAsset = '**/my-stock-screener/report/taifex-retail-positioning.json';

test('futures positioning has its own dated report, accessible trend and no dependency on weekly sentiment', async ({ page }) => {
  await mockSite(page);
  await page.route(weeklyAsset, route => route.fulfill({ status: 503 }));
  const micro = { totalOi: 94606, institutionalLong: 9784, institutionalShort: 57571, retailLong: 84822, retailShort: 37035, ratioPct: 50.511595, weekChangePp: 5.75, percentile1y: 88.2 };
  const mini = { totalOi: 34289, institutionalLong: 11232, institutionalShort: 7825, retailLong: 23057, retailShort: 26464, ratioPct: -9.936131, weekChangePp: null, percentile1y: null };
  await page.route(taifexAsset, route => route.fulfill({ json: {
    schemaVersion: 1, asOf: '2026-12-11', inception: '2024-07-29',
    history: ['2026-12-07', '2026-12-08', '2026-12-11'].map(date => ({ date, TMF: micro, MTX: mini })),
  } }));
  await page.goto('./?page=sentiment');
  await expect(page.getByRole('alert').filter({ hasText: '無法顯示股市情緒報告' })).toBeVisible();
  const futures = page.getByRole('region', { name: '期貨散戶多空比' });
  await expect(futures.getByText('資料日期 2026/12/11')).toBeVisible();
  const microCard = futures.getByRole('region', { name: '微台（TMF）' });
  await expect(microCard.getByText('+50.51%', { exact: true })).toBeVisible();
  await expect(microCard.getByText('+5.75 百分點', { exact: true })).toBeVisible();
  await expect(microCard.getByText('偏高', { exact: true })).toBeVisible();
  const miniCard = futures.getByRole('region', { name: '小台（MTX）' });
  await expect(miniCard.getByText('−9.94%', { exact: true })).toBeVisible();
  await expect(miniCard.getByText('資料不足', { exact: true })).toHaveCount(2);
  await expect(futures.getByText('散戶＝非三大法人，含大戶', { exact: true })).toBeVisible();
  await expect(futures.getByText(/加總各月份與小台週契約。結算日不含當日已到期契約，與法人資料口徑一致。/)).toBeVisible();
  await expect(futures.getByRole('img', { name: /微台多空比走勢/ })).toBeVisible();
  await expect(futures.locator('svg polyline')).toHaveCount(1);
  await expect(futures.locator('svg circle')).toHaveCount(1);
  const switchToMini = futures.getByRole('button', { name: '小台 MTX' });
  await switchToMini.click();
  await expect(switchToMini).toHaveAttribute('aria-pressed', 'true');
  await expect(futures.getByRole('img', { name: /小台多空比走勢.*−9\.94%/ })).toBeVisible();
  await expect(futures.getByRole('link', { name: '每日行情（另開分頁）' })).toHaveAttribute('href', 'https://www.taifex.com.tw/cht/3/futDailyMarketReport');
  await page.setViewportSize({ width: 390, height: 844 });
  await settleLayout(page);
  expect(await futures.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  expect((await switchToMini.boundingBox())!.height).toBeGreaterThanOrEqual(44);
});

test('bad futures data is not replaced by sample values and does not hide the weekly report', async ({ page }) => {
  await mockSite(page);
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  let status = 404;
  await page.route(taifexAsset, route => route.fulfill({ status, body: '<!doctype html><title>Atlas</title>' }));
  await page.goto('./?page=sentiment');
  const futures = page.getByRole('region', { name: '期貨散戶多空比' });
  await expect(futures.getByRole('status')).toHaveText('期貨散戶資料尚未發布。');
  status = 200;
  await futures.getByRole('button', { name: '重試期貨資料' }).click();
  await expect(futures.getByRole('status')).toHaveText('未能核對期貨散戶資料的格式或數值。');
  await expect(futures.getByText('資料日期')).toHaveCount(0);
  await expect(futures.getByRole('img')).toHaveCount(0);
  await expect(page.getByText('試跑範例 · 非正式報告', { exact: true })).toBeVisible();
});

test('futures positioning retains its last verified date and values until a retry validates newer data', async ({ page }) => {
  await mockSite(page);
  await page.route(weeklyAsset, route => route.fulfill({ status: 404 }));
  const point = (institutionalLong: number, institutionalShort: number) => ({
    totalOi: 100,
    institutionalLong,
    institutionalShort,
    retailLong: 100 - institutionalLong,
    retailShort: 100 - institutionalShort,
    ratioPct: institutionalShort - institutionalLong,
    weekChangePp: null,
    percentile1y: null,
  });
  const row = (date: string, TMF = point(40, 65), MTX = point(55, 40)) => ({ date, TMF, MTX });
  const first = row('2026-12-11');
  const newer = row('2026-12-14', point(35, 75), point(30, 60));
  const older = row('2026-12-10', point(25, 80), point(30, 60));
  let version: 'initial' | 'malformed' | 'unavailable' | 'older' | 'newer' = 'initial';
  await page.route(taifexAsset, route => {
    if (version === 'unavailable') return route.fulfill({ status: 503 });
    if (version === 'older') return route.fulfill({ json: { schemaVersion: 1, inception: '2024-07-29', asOf: older.date, history: [older] } });
    return route.fulfill({ json: {
      schemaVersion: 1, inception: '2024-07-29', asOf: version === 'initial' ? first.date : newer.date,
      history: version === 'initial' ? [first] : [first, version === 'newer' ? newer : { ...newer, TMF: { ...newer.TMF, ratioPct: 99 } }],
    } });
  });
  await page.goto('./?page=sentiment');
  const futures = page.getByRole('region', { name: '期貨散戶多空比' });
  const assertOriginal = async () => {
    await expect(futures.getByText('資料日期 2026/12/11')).toBeVisible();
    await expect(futures.getByText('+25.00%', { exact: true })).toBeVisible();
    await expect(futures.getByText('−15.00%', { exact: true })).toBeVisible();
    await expect(futures.getByText('+99.00%', { exact: true })).toHaveCount(0);
    await expect(futures.getByRole('img', { name: /微台多空比走勢.*\+25\.00%/ })).toBeVisible();
  };
  await assertOriginal();
  const nav = marketNav(page);
  await nav.getByRole('link', { name: '大盤', exact: true }).click();
  await expect(futures).toBeHidden();
  version = 'malformed';
  await nav.getByRole('link', { name: '股市情緒', exact: true }).click();
  await expect(futures.getByRole('status')).toHaveText('無法更新期貨散戶資料，仍顯示上次核對的資料。');
  await assertOriginal();

  const retry = futures.getByRole('button', { name: '重試期貨資料' });
  version = 'unavailable';
  const unavailable = page.waitForResponse(response => response.url().endsWith('/taifex-retail-positioning.json') && response.status() === 503);
  await retry.click();
  await unavailable;
  await expect(futures.getByRole('status')).toHaveText('無法更新期貨散戶資料，仍顯示上次核對的資料。');
  await assertOriginal();

  version = 'older';
  const olderResponse = page.waitForResponse(response => response.url().endsWith('/taifex-retail-positioning.json') && response.ok());
  await retry.click();
  await olderResponse;
  await expect(futures.getByRole('status')).toHaveText('無法更新期貨散戶資料，仍顯示上次核對的資料。');
  await assertOriginal();

  version = 'newer';
  await retry.click();
  await expect(futures.getByText('資料日期 2026/12/14')).toBeVisible();
  await expect(futures.getByText('+40.00%', { exact: true })).toBeVisible();
  await expect(futures.getByText('+30.00%', { exact: true })).toBeVisible();
  await expect(futures.getByRole('status')).toHaveCount(0);
  await expect(retry).toHaveCount(0);
});
