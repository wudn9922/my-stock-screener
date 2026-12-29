import { settleLayout } from './layout';
import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { mockSite } from './mocks';

const panel = (page: Page) => page.getByRole('region', { name: '多頭末期警示', exact: true });
const sample = JSON.parse(readFileSync(resolve(import.meta.dirname, '../tests/fixtures/market-warnings.sample.json'), 'utf8'));
/** Phone and tablet show the card as a one-line summary; tapping it opens the detail. Desktop is always open. */
async function openWarnings(page: Page) {
  const card = panel(page);
  await expect(card.locator('.mw-score, .mw-summary')).not.toHaveCount(0);
  const summary = card.locator('.mw-summary');
  if (await summary.isVisible() && (await summary.getAttribute('aria-expanded')) === 'false') await summary.click();
  await expect(card.locator('.mw-score')).toBeVisible();
}
async function fixtures(page: Page, raw: unknown = sample, status = 200) {
  await mockSite(page);
  await page.route('**/report/market-warnings.json', route => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(raw) }));
}
async function captureState(page: Page, path: string) {
  await page.setViewportSize({ width: page.viewportSize()!.width, height: 1100 });
  await panel(page).evaluate(node => node.scrollIntoView({ block: 'start' }));
  await panel(page).evaluate(node => {
    const nav = document.querySelector('.market-section-nav');
    const offset = (nav?.getBoundingClientRect().bottom ?? 0) + 12 - node.getBoundingClientRect().top;
    for (let parent = node.parentElement; parent && offset > 0; parent = parent.parentElement) {
      if (parent.scrollHeight > parent.clientHeight && ['auto', 'scroll'].includes(getComputedStyle(parent).overflowY)) {
        parent.scrollTop -= offset;
        break;
      }
    }
  });
  await page.screenshot({ path, fullPage: false });
}
test('three warning charts replace short-window volume ratios, default to 60 days and remain usable on phones', async ({ page }, info) => {
  const errors: string[] = []; page.on('pageerror', e => errors.push(e.message));
  await fixtures(page);
  await page.goto('./?page=markets&market=tw');
  const card = panel(page);
  await openWarnings(page);
  await expect(card.getByLabel('警示價量窗口')).toHaveValue('60');
  await expect(card.getByLabel('警示指數')).toHaveValue('^TWII');
  await expect(card.locator('.mw-plot')).toHaveCount(3);
  await expect(card.locator('.mw-plot canvas')).toHaveCount(21);
  await expect(card.locator('.mw-score')).toContainText('2 項亮燈');
  await expect(card.locator('.mw-values dd').first()).toHaveText('40.0%');
  await expect(card).toContainText('僅台股有歷史參考價值');
  await expect(card).toContainText('事後標註');
  expect(await page.locator('.markets-side > section.card').evaluateAll(nodes => nodes.slice(0,4).map(n => n.className)))
    .toEqual(['card market-warning-card','card breakout-warning-card','card breakout-card','card breadth-card']);
  await card.getByLabel('警示價量窗口').selectOption('5');
  await expect(card.getByRole('heading', { name: /指數價量/ })).toContainText('每週取一次');
  await expect(card.locator('.mw-values dd').first()).toHaveText('42.0%');
  await card.getByLabel('警示價量窗口').selectOption('10');
  await expect(card.getByRole('heading', { name: /指數價量/ })).toContainText('每週取一次');
  await card.getByLabel('警示價量窗口').selectOption('20');
  await expect(card.getByRole('heading', { name: /指數價量/ })).not.toContainText('每週取一次');
  await card.getByText('計算說明', { exact: true }).click();
  for (const text of ['存活者偏差','p≈0.07','2005–2026','5.6 降到 2.8']) await expect(card).toContainText(text);
  await card.getByText('計算說明', { exact: true }).click();
  await settleLayout(page);
  for (const control of await card.locator('select').all()) expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(43.5);
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  for (const plot of await card.locator('.mw-plot').all()) {
    const bounds = (await plot.boundingBox())!;
    expect(bounds.x).toBeGreaterThanOrEqual(0);
    expect(bounds.x + bounds.width).toBeLessThanOrEqual(page.viewportSize()!.width);
    expect(await plot.evaluate(node => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(0);
  }
  await page.setViewportSize({ width: page.viewportSize()!.width, height: 2100 });
  await card.scrollIntoViewIfNeeded();
  // Keep the real sticky market navigator above the card, instead of capturing
  // it over the heading. Only adjust the test's native scroller, not page styles.
  await card.evaluate(node => {
    const nav = document.querySelector('.market-section-nav');
    const offset = (nav?.getBoundingClientRect().bottom ?? 0) + 12 - node.getBoundingClientRect().top;
    for (let parent = node.parentElement; parent && offset > 0; parent = parent.parentElement) {
      if (parent.scrollHeight > parent.clientHeight && ['auto', 'scroll'].includes(getComputedStyle(parent).overflowY)) {
        parent.scrollTop -= offset;
        break;
      }
    }
  });
  await card.screenshot({ path: info.outputPath('market-warnings.png') });
  expect(errors).toEqual([]);
});
test('breadth light explains a missing percentile only when its prior sample count is known', async ({ page }) => {
  const raw = structuredClone(sample);
  const tw = raw.markets.tw;
  Object.assign(tw.latest, { breakout_count_per_1000: 29.27, count_p30: null, breadth_divergence: null, warning_complete: false });
  tw.latest.warning_level = [tw.latest.vol60_weak, tw.latest.leader_lag].filter(Boolean).length;
  tw.series[tw.series.length - 1] = tw.latest;
  tw.countP30PriorSamples = 305;
  await fixtures(page, raw);
  await page.goto('./?page=markets&market=tw');
  await openWarnings(page);
  const light = panel(page).getByRole('listitem').filter({ hasText: '突破家數背離' });
  await expect(light).toContainText('歷史不足：已有 305/400 個有效交易日（不含當日）');
  await expect(light).toHaveAttribute('data-state', 'na');
  delete tw.countP30PriorSamples;
  await page.reload();
  await openWarnings(page);
  await expect(light).toContainText('資料不足');
  await expect(light).not.toContainText('/400');
});

test('US volume warning is grey and SOX uses labelled SOXX volume while other index values stay separate', async ({ page }) => {
  await fixtures(page); await page.goto('./?page=markets&market=us');
  const card = panel(page);
  await openWarnings(page);
  await expect(card.locator('.mw-lights li').first()).toHaveAttribute('data-state','na');
  await expect(card).toContainText('不適用（無歷史驗證）');
  await card.getByLabel('警示指數').selectOption('^SOX');
  await expect(card).toContainText('成交量代理 SOXX');
  await expect(card.locator('.mw-values dd').first()).toHaveText('42.0%');
  await card.getByLabel('警示指數').selectOption('^GSPC');
  await expect(card.locator('.mw-values dd').first()).toHaveText('40.0%');
  await expect(card).not.toContainText('成交量代理');
});
test('invalid or missing warnings never retain old numbers and explicit retry recovers', async ({ page }) => {
  await fixtures(page, { ...sample, version: 999 }); await page.goto('./?page=markets&market=tw');
  const card = panel(page);
  await expect(card.getByRole('status')).toContainText('格式無效');
  await expect(card.locator('.mw-values')).toHaveCount(0);
  await page.route('**/report/market-warnings.json', route => route.fulfill({ status:503,body:'offline' }));
  await card.getByRole('button', { name:'重試警示資料' }).click();
  await expect(card.getByRole('status')).toContainText('HTTP 503');
  await page.route('**/report/market-warnings.json', route => route.fulfill({ json:sample }));
  await card.getByRole('button', { name:'重試警示資料' }).click();
  await openWarnings(page);
  await expect(card.locator('.mw-score')).toContainText('2 項亮燈');
});
test('a retained US market labels the old calculation and archive source while TW stays current', async ({ page }, info) => {
  const raw = structuredClone(sample);
  const oldGenerated = raw.generatedAt;
  raw.generatedAt = '2026-10-15T09:00:00+00:00';
  raw.markets.tw.update = { status: 'updated', checkedAt: raw.generatedAt, generatedAt: raw.generatedAt, reason: null };
  raw.markets.us.update = { status: 'retained', checkedAt: raw.generatedAt, generatedAt: oldGenerated, reason: '^IXIC Yahoo 與封存均未取得完整日線' };
  const source = { source: 'kline-archive', lastDate: raw.markets.us.asOf, validBars: 500, attempts: 3,
    priceBasis: 'split-adjusted', dividendAdjusted: false, fallbackReason: 'Yahoo 回空' };
  raw.markets.us.indices['^IXIC'].meta = { price: source, volume: source };
  await fixtures(page, raw); await page.goto('./?page=markets&market=us');
  const card = panel(page);
  await expect(card.getByRole('status')).toContainText('本市場未更新');
  await expect(card.getByRole('status')).toContainText('^IXIC');
  await openWarnings(page);
  await card.getByLabel('警示指數').selectOption('^IXIC');
  await expect(card.locator('.mw-chart-block > p.source-note')).toContainText('GitHub 永久封存');
  await expect(card.locator('.mw-score time')).toHaveAttribute('datetime', raw.markets.us.asOf);
  await expect(card.locator('.mw-score time')).toHaveText(raw.markets.us.asOf.replaceAll('-', '/'));
  await expect(card.locator('.mw-score time')).toHaveCSS('white-space', 'nowrap');
  await card.getByText('計算說明', { exact: true }).click();
  await expect(card.locator(`time[datetime="${oldGenerated}"]`)).toHaveText(/^2026\/\d\d\/\d\d \d\d:\d\d$/);
  await card.getByText('計算說明', { exact: true }).click();
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await captureState(page, info.outputPath('market-warning-retained.png'));
  await page.goto('./?page=markets&market=tw');
  await openWarnings(page);
  await expect(panel(page).locator('.mw-plot')).toHaveCount(3);
  await expect(panel(page).locator('.mw-update-note')).toHaveCount(0);
});
test('a first-run US failure has no invented lights or charts and does not hide the TW report', async ({ page }, info) => {
  const raw = { ...sample, markets: { ...sample.markets, us: {
    update: { status: 'unavailable', checkedAt: sample.generatedAt, generatedAt: null, reason: '^IXIC Yahoo 與封存均無資料' },
  } } };
  await fixtures(page, raw); await page.goto('./?page=markets&market=us');
  const card = panel(page);
  await expect(card.getByRole('status')).toContainText('尚無可保留的已發布資料');
  await expect(card.locator('.mw-plot, .mw-values, .mw-lights')).toHaveCount(0);
  await expect(card.getByRole('button', { name: '重試警示資料' })).toBeVisible();
  await captureState(page, info.outputPath('market-warning-unavailable.png'));
  await page.goto('./?page=markets&market=tw');
  await openWarnings(page);
  await expect(panel(page).locator('.mw-plot')).toHaveCount(3);
});


test('all three warning plots overlay the selected index, keep legacy data usable and share zoom controls', async ({ page }, info) => {
  const raw = structuredClone(sample);
  for (const [symbol, start] of [['^GSPC', 6000], ['^IXIC', 20000]] as const) {
    const index = raw.markets.us.indices[symbol];
    index.series = index.series.map((row: { date: string }, i: number) => ({ ...row, close: i === 3 ? null : start + i }));
    index.latest = index.series.at(-1);
  }
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await fixtures(page, raw);
  await page.goto('./?page=markets&market=us');
  await openWarnings(page);
  const card = panel(page);
  const plots = card.locator('.mw-plot');
  await expect(plots).toHaveCount(3);
  const originals = ['上漲日量增:right', '領頭羊:right', '突破家數:right'];
  for (const symbol of ['^GSPC', '^IXIC']) {
    await card.getByLabel('警示指數').selectOption(symbol);
    for (const [i, plot] of (await plots.all()).entries()) {
      await expect(plot).toHaveAttribute('data-chart-series', new RegExp(symbol.replace('^', '\\^') + ' 收盤:left.*' + originals[i]));
      await expect(plot.locator('canvas').first()).toBeVisible();
    }
  }
  await expect(card.getByRole('status')).toHaveCount(0);
  const first = card.locator('.time-chart-interactive').first();
  const count = first.getByLabel('顯示資料點數');
  await expect(count).toHaveText('75');
  await first.getByRole('button', {name:'放大圖表'}).click();
  await expect.poll(async () => Number(await count.textContent())).toBeLessThan(75);
  const zoomed = Number(await count.textContent());
  await first.getByRole('button', {name:'縮小圖表'}).click();
  await expect.poll(async () => Number(await count.textContent())).toBeGreaterThan(zoomed);
  await first.getByRole('button', {name:'重設'}).click();
  await expect(count).toHaveText('75');
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (info.project.name === 'iphone-webkit' && page.viewportSize()?.width === 390) {
    await card.scrollIntoViewIfNeeded();
    await card.screenshot({ path: info.outputPath('market-warning-index-overlay-390.png') });
  }
  // ^SOX is an older report without close; all existing indicators remain.
  await card.getByLabel('警示指數').selectOption('^SOX');
  for (const [i, plot] of (await plots.all()).entries()) {
    await expect(plot).not.toHaveAttribute('data-chart-series', /:left/);
    await expect(plot).toHaveAttribute('data-chart-series', new RegExp(originals[i]!));
    await expect(plot.locator('canvas').first()).toBeVisible();
  }
  await expect(card.getByRole('status')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('an active market correction qualifies the late-bull score even at zero warnings', async ({ page }) => {
  const raw = structuredClone(sample);
  const market = raw.markets.tw;
  const idx = market.indices['^TWII'];
  for (const [i, row] of idx.series.entries()) row.close = i === idx.series.length - 1 ? 74.3 : 100;
  idx.latest = structuredClone(idx.series.at(-1));
  Object.assign(market.latest, { warning_level: 0, vol60_weak: false, leader_lag: false, breadth_divergence: false });
  market.series[market.series.length - 1] = structuredClone(market.latest);
  await fixtures(page, raw);
  await page.goto('./?page=markets&market=tw');
  const card = panel(page);
  const note = card.getByText(/目前為修正中，本警示用於多頭末期，暫不適用/);
  await expect(note).toBeVisible();
  await expect(note).toContainText('−25.7%');
  if (page.viewportSize()!.width >= 1100) {
    const last = page.getByRole('navigation', { name: '訊號總覽' }).locator(':scope > div').last();
    await expect(last).toHaveAttribute('data-signal', 'warning');
    await expect(last.getByRole('button', { name: /本警示暫不適用/ })).toHaveAttribute('data-muted', '');
    await expect(last.getByRole('button')).not.toHaveAttribute('data-alert', '');
  }
  await openWarnings(page);
  await expect(card.locator('.mw-score')).toContainText('0 項亮燈');
  await expect(card.locator('.mw-score')).not.toContainText('目前未亮燈');
});

test('batch 13 puts accessible zoom beside each warning chart title', async ({ page }, info) => {
  await fixtures(page);
  if (info.project.name === 'desktop-chromium') await page.setViewportSize({ width: 600, height: 940 });
  await page.goto('./?page=markets&market=tw');
  await openWarnings(page);
  const groups = panel(page).locator('.time-chart-heading');
  await expect(groups).toHaveCount(3);
  await expect(groups.nth(1).getByRole('heading', { name: '領頭羊 vs 全市場突破成功率' })).toBeVisible();
  await expect(groups.nth(1).getByRole('group', { name: '領頭羊與全市場突破成功率圖 縮放' })).toBeVisible();
  const scale = groups.nth(1).getByLabel('顯示資料點數');
  const initial = Number(await scale.innerText());
  await groups.nth(1).getByRole('button', { name: '放大圖表' }).click();
  await expect.poll(async () => Number(await scale.innerText())).toBeLessThan(initial);
  await groups.nth(1).getByRole('button', { name: '重設' }).click();
  await expect(scale).toHaveText(String(initial));
  if (info.project.name === 'desktop-chromium') {
    for (const width of [600, 1440]) {
      await page.setViewportSize({ width, height: 958 });
      await openWarnings(page);
      await panel(page).locator('.mw-chart-block').nth(1).evaluate(node => node.scrollIntoView({ block: 'center' }));
      await settleLayout(page);
      await page.screenshot({ path: info.outputPath(`pwa-atlas-b13-c-057-${width}.png`), scale: 'css' });
    }
  }
});
