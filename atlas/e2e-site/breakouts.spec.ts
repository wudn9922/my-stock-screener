import { settleLayout } from './layout';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { breadthFixture } from '../tests/fixtures/breadth-signals';

const body = readFileSync(resolve(import.meta.dirname, '../tests/fixtures/breakouts/breakouts.sample.json'), 'utf8');
async function mockBreakouts(page: Page, payload: unknown = JSON.parse(body), status = 200) {
  await mockSite(page);
  await page.route('**/my-stock-screener/report/breakouts-history.json', route => route.fulfill({
    contentType: 'application/json', body: JSON.stringify({ version: 1, intervalDays: 20, snapshots: [] }),
  }));
  let response = { payload, status };
  await page.route('**/my-stock-screener/report/breakouts.json', route => {
    const { payload, status } = response;
    return route.fulfill({
      status, contentType: typeof payload === 'string' ? 'text/html' : 'application/json',
      body: typeof payload === 'string' ? payload : JSON.stringify(payload),
    });
  });
  return (nextPayload: unknown, nextStatus = 200) => {
    response = { payload: nextPayload, status: nextStatus };
  };
}
const card = (page: Page) => page.locator('section.breakout-card');
const row = (page: Page, method = 'swingHigh') => card(page).locator(`.bo-row[data-method="${method}"]`);
const picker = (page: Page) => card(page).getByRole('group', { name: '勝率計算方式' });
const noOverflow = async (page: Page) => expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

test('the shipped real recalculation fills both markets before the next report job', async ({ page }) => {
  const saved = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../docs/report/breakouts-backfill.json'), 'utf8'));
  const older = structuredClone(saved);
  for (const market of Object.values(older.markets) as Record<string, unknown>[]) delete market.monthly;
  await mockBreakouts(page, older);
  for (const key of ['tw', 'us']) {
    await page.goto(`./?page=markets&market=${key}`);
    await expect(card(page).locator('.bo-history-chart')).toHaveCount(3);
    for (const chart of await card(page).locator('.bo-history-chart').all())
      await expect(chart).toHaveAttribute('data-point-count', '7');
    await expect(card(page).getByRole('combobox', { name: '成功率顯示月數' })).toHaveValue('5');
    await expect(row(page).locator('.bo-win')).toContainText(`${saved.markets[key].windows['1m'].strategies.swingHigh.comparison.rules.hold5.winRate.toFixed(1)}%`);
    await card(page).getByText('每月測試數值與涵蓋', { exact: true }).click();
    const table = card(page).locator('.bo-history-table');
    await expect(table.locator('tbody tr')).toHaveCount(7);
    for (const point of saved.markets[key].monthly.points)
      await expect(table).toContainText(point.asOf);
    const first = saved.markets[key].monthly.points[0];
    await expect(table.locator('tbody tr').first()).toContainText(`${first.strategies.swingHigh.comparison.rules.hold5.winRate.toFixed(1)}%`);
    await card(page).getByText('更新、參考日與保存說明', { exact: true }).click();
    await expect(card(page)).toContainText('歷史回算時間');
    await expect(card(page)).not.toContainText(/近一週|近1週|每月重算結果尚未產生/);
    await noOverflow(page);
  }
});

test('old full-market files with weekly metadata still show monthly rates only', async ({ page }) => {
  const payload = JSON.parse(body);
  delete payload.markets.tw.boxMaxWidthPct;
  payload.params.windows.unshift({ key: '1w', days: 5, label: '近一週' });
  // The saved fixture also carries the old 1w cohort; it must never render.
  expect(payload.markets.tw.windows['1w']).toBeTruthy();
  await mockBreakouts(page, payload);
  await page.goto('./?page=markets&market=tw');
  await expect(row(page).locator('.bo-win')).toContainText('50.0%');
  await expect(card(page)).not.toContainText(/近一週|近1週|近週/);
  await expect(card(page).getByRole('button', { name: /近.*週/ })).toHaveCount(0);
  await card(page).getByText('計算與資料說明', { exact: true }).click();
  await expect(card(page).locator('.bo-method')).toContainText('門檻 —）');
  await expect(card(page).locator('.bo-method')).toContainText('且最高、最低與收盤價均大於零');
  await expect(card(page).locator('.bo-method')).toContainText('市場寬度可能使用不同資料日');
  await expect(card(page).locator('.bo-foot')).toContainText('資料日 2026/10/09');
  await expect(card(page)).not.toContainText(/近一週|近1週|近週/);
  await noOverflow(page);
});

test('three entry cards compare four outcomes with fixed cohorts on desktop and phone', async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(String(error)));
  await mockBreakouts(page);
  await page.goto('./?page=markets&market=tw');
  const section = card(page);
  await expect(section.getByRole('heading', { name: /全市場突破條件達成率/ })).toContainText('台股');
  await expect(section).toContainText('每週更新一次（週六）');
  await expect(section.locator('.bo-asof')).toHaveText('週報資料日 2026/10/09');
  const order = await page.locator('.markets-side > section.card').evaluateAll(nodes => nodes.map(node => node.className));
  expect(order.slice(0, 4)).toEqual(['card market-warning-card', 'card breakout-warning-card', 'card breakout-card', 'card breadth-card']);
  await expect(section.locator('.bo-row')).toHaveCount(3);
  await expect(picker(page).getByRole('button')).toHaveCount(4);
  await expect(row(page).locator('.bo-win')).toContainText('50.0%');
  await expect(row(page).locator('.bo-ratio')).toContainText('110／220');
  await expect(row(page).locator('.bo-metrics')).toContainText('75');
  await expect(row(page)).not.toContainText('54.0%'); // legacy end-of-report profit rate is never shown

  for (const [label, value, wins] of [['隔日再創高', '45.0%', '99／220'], ['先觸發判定', '55.0%', '121／220'], ['漲幅與續強', '40.0%', '88／220']]) {
    await picker(page).getByRole('button', { name: new RegExp(label!) }).click();
    await expect(row(page).locator('.bo-win')).toContainText(value!);
    await expect(row(page).locator('.bo-ratio')).toContainText(wins!);
    await expect(picker(page).getByRole('button', { name: new RegExp(label!) })).toHaveAttribute('aria-pressed', 'true');
  }
  await section.getByText('比較全部四種勝率', { exact: true }).click();
  const table = section.getByRole('table');
  await expect(table.locator('tbody td')).toHaveCount(12);
  await table.getByRole('button', { name: '先觸發', exact: true }).click();
  await expect(row(page).locator('.bo-win')).toContainText('55.0%');
  await expect(row(page)).toContainText('同根先後不明、保守判失敗 1.4%（3／220 完整訊號樣本）');
  await section.getByText('比較全部四種勝率', { exact: true }).click();

  await expect(section.getByRole('button', { name: '近1週' })).toHaveCount(0);
  await expect(section.locator('.bo-history-chart')).toHaveCount(3);
  await expect(section.getByRole('combobox', { name: '成功率顯示月數' })).toHaveValue('5');
  await section.getByRole('button', { name: '成功率時間放大' }).click();
  await expect(section.locator('.bo-history-chart').first()).toHaveAttribute('data-visible-months', '4');
  await section.getByRole('button', { name: '成功率時間縮小' }).click();
  await expect(section.locator('.bo-history-chart').first()).toHaveAttribute('data-visible-months', '5');
  await section.getByText('計算與資料說明', { exact: true }).click();
  const methodology = section.locator('.bo-method');
  for (const text of ['完整 5 個市場交易日', '先後不明則保守判失敗', '前高仍保留', '隔日可再次突破', 'ATR(20)', '不設 10 日冷卻', '沒有訊號的股票不進分母', '名單是目前上市股票，含存活者偏差', '門檻 14%', '全市場名單 1,000 檔', '歷史缺漏 20 檔'])
    await expect(methodology).toContainText(text);
  await expect(methodology).toContainText('回看 21 個交易日');
  await expect(methodology).not.toContainText('台股寬度若需回算，採現行名單，可能有存活者偏差。');
  await section.getByText('計算與資料說明', { exact: true }).click();
  await settleLayout(page);
  for (const button of await picker(page).getByRole('button').all()) expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  await noOverflow(page);
  expect(errors).toEqual([]);
  // Capture the complete panel after interaction checks at the actual device size.
  // The site's internal scroller otherwise clips a panel taller than the viewport.
  await page.setViewportSize({ width: page.viewportSize()!.width, height: 1800 });
  await section.scrollIntoViewIfNeeded();
  await section.screenshot({ path: testInfo.outputPath('four-outcome-card.png') });
});

test('United States has independent rates and unsupported markets omit the panel', async ({ page }) => {
  await mockBreakouts(page);
  await page.goto('./?page=markets&market=us');
  await expect(card(page).getByRole('heading', { name: /全市場突破條件達成率/ })).toContainText('美股');
  await expect(row(page).locator('.bo-win')).toContainText('44.5%');
  await picker(page).getByRole('button', { name: /先觸發判定/ }).click();
  await expect(row(page).locator('.bo-win')).toContainText('50.0%');
  await expect(card(page).locator('.bo-foot')).toContainText('全市場美股普通股與 ADR');
  await expect(card(page)).not.toContainText('S&P 500');
  for (const name of ['日本', '韓國', '歐洲']) {
    await page.getByRole('tab', { name: new RegExp(name) }).click();
    await expect(card(page)).toHaveCount(0);
  }
});

test('old reports wait for the new model instead of relabelling their rates', async ({ page }) => {
  const old = JSON.parse(body);
  delete old.params.successModel;
  old.params.swingMethod = 'atr-reversal-v1';
  await mockBreakouts(page, old);
  await page.goto('./?page=markets&market=tw');
  await expect(card(page).getByRole('status')).toContainText('等待新版全市場報表');
  await expect(card(page).getByRole('status')).toContainText('舊口徑');
  await expect(card(page).locator('.bo-win')).toHaveCount(0);
});

test('missing and malformed files preserve the rest of the markets page', async ({ page }) => {
  const setReport = await mockBreakouts(page, 'not found', 404);
  await page.goto('./?page=markets&market=tw');
  await expect(card(page).getByRole('status')).toHaveText('突破勝率資料尚未產生。');
  await expect(page.locator('.index-card')).toHaveCount(2);
  await expect(page.locator('section.breadth-card')).toBeVisible();
  // Change only the breakout response; the shared archive and other data mocks stay in place.
  setReport('<html>broken</html>');
  await page.reload();
  await expect(card(page).getByRole('status')).toHaveText('突破勝率格式無法辨識。');
  await expect(page.locator('.index-card')).toHaveCount(2);
  await expect(page.locator('section.breadth-card')).toBeVisible();
});

test('a missing method or rule never borrows another percentage', async ({ page }) => {
  const missing = JSON.parse(body);
  delete missing.markets.tw.windows['1m'].strategies.ema20;
  delete missing.markets.tw.windows['1m'].strategies.swingHigh.comparison.rules.firstHit;
  await mockBreakouts(page, missing);
  await page.goto('./?page=markets&market=tw');
  await expect(row(page, 'ema20')).toContainText('報表尚未提供此方法');
  await expect(row(page).locator('.bo-win')).toContainText('50.0%');
  await picker(page).getByRole('button', { name: /先觸發判定/ }).click();
  await expect(row(page)).toContainText('此口徑資料尚未提供');
  await expect(row(page).locator('.bo-win')).not.toContainText('50.0%');
});

test('inconsistent cohort counts are rejected without falling back to legacy profit rates', async ({ page }) => {
  const bad = JSON.parse(body);
  bad.markets.tw.windows['1m'].strategies.swingHigh.comparison.completeN = 999;
  await mockBreakouts(page, bad);
  await page.goto('./?page=markets&market=tw');
  await expect(row(page)).toContainText('此口徑資料尚未提供');
  await expect(row(page).locator('.bo-win')).not.toContainText('54.0%');
});

test('partial-market scope remains hidden', async ({ page }) => {
  const partial = JSON.parse(body);
  delete partial.markets.us.scope;
  await mockBreakouts(page, partial);
  await page.goto('./?page=markets&market=us');
  await expect(card(page).getByRole('status')).toContainText('舊的部分市場樣本不列入');
  await expect(card(page).locator('.bo-win')).toHaveCount(0);
});

test('saved 20-day test dates show their own original results and return to the latest report', async ({ page }) => {
  await mockBreakouts(page);
  await page.route('**/my-stock-screener/report/breakouts-history.json', route => route.fulfill({
    contentType: 'application/json', body: JSON.stringify({ version: 1, intervalDays: 20, snapshots: [
      { asOf: '2026-09-19', generatedAt: '2026-09-19T10:00:00Z', markets: { tw: '2026-09-19', us: '2026-09-18' } },
      { asOf: '2026-08-30', generatedAt: '2026-08-30T10:00:00Z', markets: { tw: '2026-08-30' } },
    ] }),
  }));
  const archive = JSON.parse(body);
  archive.generatedAt = '2026-09-19T10:00:00Z';
  archive.markets.tw.asOf = '2026-09-19';
  archive.markets.us.asOf = '2026-09-18';
  const comparison = archive.markets.tw.windows['1m'].strategies.swingHigh.comparison;
  comparison.rules.hold5 = { wins: 66, failures: 154, evaluatedN: 220, winRate: 30 };
  await page.route('**/my-stock-screener/report/breakouts-archive/2026-09-19.json', route => route.fulfill({
    contentType: 'application/json', body: JSON.stringify(archive),
  }));
  await page.route('**/my-stock-screener/report/breakouts-archive/2026-08-30.json', route => route.fulfill({ status: 404, body: 'not found' }));
  const latest = JSON.parse(body);
  latest.generatedAt = '2026-10-09T16:00:00Z'; // Taipei 10/10; the last market candle is 10/09.
  await page.route('**/my-stock-screener/report/breakouts.json', route => route.fulfill({ json: latest }));
  await page.goto('./?page=markets&market=tw');
  const dates = card(page).getByRole('combobox', { name: '突破條件測試日期' });
  await expect(dates.locator('option')).toHaveCount(3);
  await expect(dates.locator('option[value=latest]')).toHaveText('2026/10/09 資料日・2026/10/10 計算');
  await expect(dates.locator('option[value="2026-09-19"]')).toHaveText('2026/09/19 資料日・已保存');
  await expect(dates.locator('option[value="2026-08-30"]')).toHaveText('2026/08/30 資料日・已保存');
  await expect(row(page).locator('.bo-win')).toContainText('50.0%');
  await dates.selectOption('2026-09-19');
  await expect(card(page).locator('.bo-asof')).toHaveText('週報資料日 2026/09/19');
  await expect(row(page).locator('.bo-win')).toContainText('30.0%');
  await expect(row(page).locator('.bo-ratio')).toContainText('66／220');
  await expect(card(page).locator('.bo-history')).toContainText('2026/09/19');
  await dates.selectOption('2026-08-30');
  await expect(card(page).getByRole('status')).toContainText('突破勝率資料尚未產生');
  await expect(card(page).locator('.bo-win')).toHaveCount(0);
  await dates.selectOption('latest');
  await expect(card(page).locator('.bo-asof')).toHaveText('週報資料日 2026/10/09');
  await expect(row(page).locator('.bo-win')).toContainText('50.0%');
  await noOverflow(page);
});


test('monthly recalculations have distinct bars, current values, and a five-month zoom', async ({ page }) => {
  const payload = JSON.parse(body);
  const market = payload.markets.tw;
  market.monthly = { intervalMonths: 1, referenceDate: market.asOf, points: Array.from({ length: 7 }, (_, index) => {
    const month = index + 4;
    const strategies = structuredClone(market.windows['1m'].strategies);
    const wins = 44 + index * 11;
    strategies.swingHigh.comparison.rules.hold5 = { wins, failures: 220 - wins, evaluatedN: 220, winRate: wins / 220 * 100 };
    return { targetDate: `2026-${String(month).padStart(2, '0')}-09`, asOf: `2026-${String(month).padStart(2, '0')}-09`,
      evaluated: 900, universeCount: 1000, status: 'ok', strategies };
  }) };
  await mockBreakouts(page, payload);
  await page.goto('./?page=markets&market=tw');
  const chart = row(page).getByRole('img', { name: /每月成功率柱狀圖/ });
  await expect(chart).toHaveAttribute('data-point-count', '7');
  await expect(chart).toHaveAttribute('data-visible-months', '5');
  await expect(card(page).getByRole('group', { name: '成功率圖表時間範圍' }).getByRole('button')).toHaveText(['−', '＋']);
  await expect(chart).toHaveAttribute('aria-label', /2026-04-09 20.0%.*2026-10-09 50.0%/);
  await expect(row(page).locator('.bo-win')).toHaveText('50.0%2026/10/09 測得');
  await card(page).getByRole('combobox', { name: '成功率顯示月數' }).selectOption('3');
  await expect(chart).toHaveAttribute('data-visible-months', '3');
  await card(page).getByRole('combobox', { name: '成功率顯示月數' }).selectOption('0');
  await expect(chart).toHaveAttribute('data-visible-months', 'all');
  await expect(chart.locator('canvas').first()).toBeVisible();
  await card(page).getByText('每月測試數值與涵蓋', { exact: true }).click();
  await expect(card(page).locator('.bo-history-table tbody tr')).toHaveCount(7);
  await expect(card(page).locator('.bo-history-table tbody tr').first()).toContainText('20.0%');
  await noOverflow(page);
});

test('new swing cohorts show exclusions, follow the selected rule and do not compare an old monthly point', async ({ page }) => {
  const payload = JSON.parse(body);
  payload.params.swingCountingModel = 'first-higher-close-v1';
  const market = payload.markets.tw;
  const swing = market.windows['1m'].strategies.swingHigh;
  swing.comparison.commonFailedN = 0;
  swing.swingCounting = { countingModel: 'first-higher-close-v1', first_attempts: 400, retry_attempts: 80,
    retry_failures: 65, lower_high_share: .49, close_fail_share: .25, unknown_previous_high: 2 };
  const old = JSON.parse(body).markets.tw.windows['1m'].strategies;
  market.monthly = { intervalMonths:1, referenceDate:market.asOf, points:[
    { targetDate:'2026-09-09',asOf:'2026-09-09',status:'ok',evaluated:900,universeCount:1000,strategies:old },
    { targetDate:market.asOf,asOf:market.asOf,status:'ok',evaluated:900,universeCount:1000,strategies:market.windows['1m'].strategies },
  ] };
  await mockBreakouts(page,payload); await page.goto('./?page=markets&market=tw');
  await expect(row(page)).toContainText('每個高點只算第一次、只算更高的高點');
  await expect(row(page)).toContainText('25.0%'); await expect(row(page)).toContainText('49.0%');
  const retries = row(page).locator('.bo-metrics > div').filter({ has: page.getByText('再次突破同一高點', { exact: true }) });
  await expect(retries).toHaveCount(1);
  await expect(retries.locator('dd')).toHaveText('80 次');
  await expect(row(page)).not.toContainText('重試次數');
  await row(page).getByText('方法說明', { exact: true }).click();
  await expect(row(page).getByText('同一高點再次突破 80 次，其中 65 次收盤沒有站上門檻。')).toBeVisible();
  await row(page).getByText('方法說明', { exact: true }).click();
  await picker(page).getByRole('button',{ name:/隔日再創高/ }).click();
  // New swing follows the selected rule like the other methods (it used to stay on hold5).
  await expect(row(page).locator('.bo-win')).toContainText(`${swing.comparison.rules.nextHigh.winRate.toFixed(1)}%`);
  await expect(row(page).locator('.bo-ratio')).toContainText(`${swing.comparison.rules.nextHigh.wins}／${swing.comparison.rules.nextHigh.evaluatedN}`);
  await expect(row(page,'box20').locator('.bo-win')).toContainText('60.0%'); // Existing box outcome unchanged.
  await expect(row(page).getByRole('img')).toHaveAttribute('aria-label', /2026-09-09 無完整結果/);
  await card(page).getByText('每月測試數值與涵蓋',{exact:true}).click();
  await expect(card(page).locator('.bo-history-table tbody tr').first()).toContainText('舊口徑／不比較');
  await noOverflow(page);
});


test('first-hit ambiguity reports a conservative failure share of all complete signals', async ({ page }) => {
  await mockBreakouts(page);
  await page.goto('./?page=markets&market=tw');
  await expect(card(page).getByRole('heading', { name: /全市場突破條件達成率/ })).toBeVisible();
  await picker(page).getByRole('button', { name: /先觸發判定/ }).click();
  await expect(row(page)).toContainText('同根先後不明、保守判失敗 1.4%（3／220 完整訊號樣本）');
  await expect(row(page).locator('.bo-win')).toContainText('55.0%');
  await expect(row(page).locator('.bo-ratio')).toContainText('121／220');
  await noOverflow(page);
});

function regimeReport(key: 'tw' | 'us') {
  const report = JSON.parse(body);
  const market = report.markets[key];
  market.currentRegime = 'weak';
  const stats = market.windows['1m'].strategies.box20;
  const empty = { comparison: { ...stats.comparison, n: 0, completeN: 0, pendingN: 0, missingN: 0, commonFailedN: 0, sameBarFailedN: 0,
    rules: Object.fromEntries(Object.keys(stats.comparison.rules).map(k => [k, { wins: 0, failures: 0, evaluatedN: 0, winRate: null }])) },
    returnN: 0, medianReturn: null };
  stats.byRegime = { weak: { comparison: stats.comparison, returnN: stats.maturedN, medianReturn: stats.medianReturn },
    medium: empty, strong: empty, unclassifiedN: 0 };
  return { report, stats };
}

test('regime breakdown follows the selected rule and never shows a percentage for a small group', async ({ page }) => {
  const {report, stats} = regimeReport('tw');
  await mockBreakouts(page, report);
  await page.route('**/report/breadth.json', route => route.fulfill({ json: breadthFixture() }));
  await page.goto('./?page=markets&market=tw');
  const disclosure = '台股寬度若需回算，採現行名單，可能有存活者偏差。';
  await expect(card(page).getByText(disclosure, { exact: true })).toHaveCount(0);
  const breadth = page.getByRole('region', { name: '台股市場寬度', exact: true });
  await breadth.getByText('樣本與歷史說明', { exact: true }).click();
  await expect(breadth.getByText(disclosure, { exact: false })).toBeVisible();
  const method = row(page, 'box20');
  await expect(method).toContainText('目前市場：弱勢');
  await expect(method).toContainText('強勢：樣本不足');
  await expect(method).toContainText(`弱勢：5 日觀察成功率 ${stats.comparison.rules.hold5.winRate.toFixed(1)}%`);
  await picker(page).getByRole('button', { name: /隔日再創高/ }).click();
  await expect(method).toContainText(`弱勢：5 日觀察成功率 ${stats.comparison.rules.nextHigh.winRate.toFixed(1)}%`);
});

test('US regime statistics do not show the Taiwan archive roster warning', async ({ page }) => {
  await mockBreakouts(page, regimeReport('us').report);
  await page.goto('./?page=markets&market=us');
  await expect(row(page, 'box20')).toContainText('目前市場：弱勢');
  await expect(card(page).getByText('台股寬度若需回算，採現行名單，可能有存活者偏差。', { exact: true })).toHaveCount(0);
});

test('liquidity sample discloses known low volume without calling unknown low', async ({ page }) => {
  const payload = JSON.parse(body);
  const tw = payload.markets.tw;
  tw.rawEvaluated = tw.evaluated;
  tw.evaluated -= 12;
  tw.liquidity = { rule: 'prior-completed-sessions-v1', market: 'tw', asOf: tw.asOf,
    windowSessions: 20, minObservations: 16, minAverageShares: 5000, listed: 1000,
    excludedLow: 12, qualified: 960, unknown: 28, coverageUniverse: 988 };
  await mockBreakouts(page, payload);
  await page.goto('./?page=markets&market=tw');
  await card(page).getByText('計算與資料說明', { exact: true }).click();
  await expect(card(page).locator('.bo-method')).toContainText('全市場名單 1,000 檔');
  await expect(card(page).locator('.bo-method')).toContainText('日均量須達 5,000 股');
  await expect(card(page).locator('.bo-method')).toContainText('排除低量 12 檔；量不足以判定 28 檔');
  await expect(card(page).locator('.bo-method')).toContainText('仍計為覆蓋缺口');
});

test('NX1: each retained full-market report discloses its own day and failed coverage', async ({ page }) => {
  const outcomes = JSON.parse(body);
  const width = breadthFixture();
  const reason = '美股覆蓋不足，沿用 2026-10-30（US 全市場有效日線 4643/5311，未達 90%）';
  Object.assign(width.markets.us, { update: { status: 'retained', reason } });
  const weekly = '美股覆蓋不足，沿用 ' + outcomes.markets.us.asOf;
  outcomes.markets.us.update = { status: 'retained', reason: weekly };
  await mockBreakouts(page, outcomes);
  await page.route('**/report/breadth.json', route => route.fulfill({ json: width }));
  await page.goto('./?page=markets&market=us');
  await expect(card(page).getByText(weekly, { exact: true })).toBeVisible();
  const breadth = page.getByRole('region', { name: '美股市場寬度', exact: true });
  await expect(breadth.getByText(reason, { exact: true })).toBeVisible();
});
