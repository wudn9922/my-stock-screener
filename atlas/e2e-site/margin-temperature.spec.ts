import { captureBatch45, fixedBatch45Phone } from './batch45-market-card-fixture';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from '../e2e-support/test';
import { expect, type Locator } from '@playwright/test';
import { mockSite } from './mocks';

// Immutable supplied golden fixture: scheduled updates never make this UI test stale.
const golden = readFileSync(resolve(import.meta.dirname, '../../tests/fixtures/margin_temperature/gauge_golden.csv'), 'utf8').trim().split(/\r?\n/);
const cols = golden[0]!.split(',');
const field = (parts: string[], name: string) => parts[cols.indexOf(name)]!;
const rows = golden.slice(1).map(line => {
  const parts = line.split(',');
  const pct = field(parts, 'pct') === '' ? null : Number(field(parts, 'pct'));
  const mdd = field(parts, 'mdd') === '' ? null : Number(field(parts, 'mdd'));
  return {
    date: field(parts, 'date'), close: Number(field(parts, 'close')), pct, mdd,
    hot: pct !== null && pct >= 90, cold: mdd !== null && mdd <= -30,
  };
});
const latest = rows.at(-1)!;
const history = { version: 1, asOf: latest.date, provisional: true, scope: 'TWSE listed', latest, rows };

test('Taiwan margin temperature displays exact latest values, history and phone-safe layout', async ({ page }, info) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await mockSite(page);
  await page.route('**/my-stock-screener/report/margin-temperature.json', route => route.fulfill({ json: history }));
  await page.goto('./?page=markets&market=tw');

  const card = page.getByTestId('margin-temperature-card');
  await expect(card).toBeVisible();
  // The gauge headline repeats in the history table; assert the gauge value itself.
  await expect(card.locator('.mt-gauge-head b').getByText('85.2%', { exact: true })).toBeVisible();
  await expect(card.locator('.mt-gauge-head b').getByText('-17.5%', { exact: true })).toBeVisible();
  await expect(card.locator('.mt-status-tags')).toContainText('中性');
  await expect(card).toContainText('資料日期 2026/11/12');
  await expect(card).toContainText('本週暫計');
  await expect(card).toContainText('僅描述融資水位偏熱／偏冷，非買賣訊號。');
  await expect(card.locator('.mt-gauge-track')).toHaveCount(2);
  await expect(card.locator('.mt-price-chart')).toBeVisible();
  await expect(card.locator('.mt-spark').nth(1).locator('.mt-plot-scale span')).toHaveText(['0%', '-100%']);
  await expect(card.locator('.mt-spark-caption').nth(1)).toContainText('過冷門檻 −30%');
  const activate = (control: Locator) => info.project.use.hasTouch ? control.tap() : control.click();
  const notes = card.locator('details.mt-notes');
  await expect(notes.locator('p').first()).toBeHidden();
  await activate(notes.locator('summary'));
  await expect(notes).toHaveJSProperty('open', true);
  await expect(notes.locator('p').first()).toBeVisible();
  await activate(notes.locator('summary'));
  await expect(notes).toHaveJSProperty('open', false);
  await expect(notes.locator('p').first()).toBeHidden();
  await expect(card.locator('.mt-chart-legend').first()).toContainText('過熱週');
  await expect(card.locator('.mt-chart-legend').first()).toContainText('過冷週');
  const range = card.locator('.mt-chart-tools').getByRole('combobox', { name: '融資溫度歷史區間' });
  await range.selectOption('3y');
  await expect(range).toHaveValue('3y');
  await expect(card.locator('.mt-price-chart')).toBeVisible();
  const table = card.locator('details.mt-data-table');
  const summary = table.locator('summary');
  const records = table.locator('tbody tr');
  await expect(summary).toHaveText('表格檢視 · 全部 1022 週資料');
  await expect(table).toHaveJSProperty('open', false);
  await expect(records).toHaveCount(0);
  await activate(summary);
  await expect(table).toHaveJSProperty('open', true);
  await expect(records).toHaveCount(1022);
  await expect(records.first()).toBeVisible();
  expect(await page.locator('#main').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  if (info.project.name === 'iphone-webkit') {
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('margin-temperature-390.png') });
  }
  expect(errors).toEqual([]);
});


// Sparse synthetic history with distinct dates/values on both sides of the range
// cutoffs, so retaining an index instead of a date cannot accidentally pass.
const selectionRows = [
  '2012-01-06', '2016-11-11', '2018-01-05', '2023-11-10',
  '2024-11-08', '2025-11-07', '2026-11-12',
].map((date, i) => ({
  date, close: 10_000 + i * 1_000, pct: 20 + i * 10, mdd: -5 * (i + 1),
  hot: false, cold: i >= 5,
}));

test('margin temperature retains a selected date across ranges and resets excluded dates to latest', async ({ page }) => {
  await mockSite(page);
  const latest = selectionRows.at(-1)!;
  await page.route('**/my-stock-screener/report/margin-temperature.json', route => route.fulfill({
    json: { version: 1, asOf: latest.date, provisional: false, scope: 'TWSE listed', latest, rows: selectionRows },
  }));
  await page.goto('./?page=markets&market=tw');

  const card = page.getByTestId('margin-temperature-card');
  const range = card.getByRole('combobox', { name: '融資溫度歷史區間' });
  const slider = card.getByRole('slider', { name: '查閱歷史週', exact: true });
  const marker = card.getByTestId('margin-temperature-history-marker');
  const latestDot = card.locator('.mt-price-chart circle');
  const detail = card.locator('.mt-inspector-detail');

  async function expectSelection(index: number, max: number, originalIndex: number, x: number, explicit = true) {
    const reading = selectionRows[originalIndex]!;
    await expect(slider).toHaveAttribute('max', String(max));
    await expect(slider).toHaveValue(String(index));
    const displayedDate = reading.date.replaceAll('-', '/');
    await expect(slider).toHaveAttribute('aria-valuetext', displayedDate);
    await expect(detail).toHaveText(`${displayedDate} · 加權指數 ${reading.close.toLocaleString('zh-TW')} · 熱度 ${reading.pct.toFixed(1)}% · 冷度 ${reading.mdd.toFixed(1)}% · ${reading.cold ? '過冷提醒' : '中性'}`);
    if (explicit) {
      await expect(marker).toHaveAttribute('x1', String(x));
      await expect(marker).toHaveAttribute('x2', String(x));
    } else {
      await expect(marker).toHaveCount(0);
      await expect(latestDot).toHaveAttribute('cx', String(x));
    }
  }

  await expectSelection(6, 6, 6, 888, false);
  await slider.press('ArrowLeft');
  await expectSelection(5, 6, 5, 748);
  // Same week, different positions in the visible rows.
  await range.selectOption('10y');
  await expectSelection(3, 4, 5, 678);
  await range.selectOption('3y');
  await expectSelection(1, 2, 5, 468);

  // Native keyboard operations still change the selected week in the new range.
  await slider.press('ArrowLeft');
  await expectSelection(0, 2, 4, 48);
  await slider.press('ArrowRight');
  await expectSelection(1, 2, 5, 468);
  await slider.press('End');
  await expectSelection(2, 2, 6, 888);
  await slider.press('Home');
  await expectSelection(0, 2, 4, 48);
  await range.selectOption('all');
  await expectSelection(4, 6, 4, 608);

  // The first week is outside 10y. Expanding again must not revive that selection.
  await slider.press('Home');
  await expectSelection(0, 6, 0, 48);
  await range.selectOption('10y');
  await expectSelection(4, 4, 6, 888, false);
  await range.selectOption('all');
  await expectSelection(6, 6, 6, 888, false);

  // A date within 10y but outside 3y must also fall back to the latest week.
  await range.selectOption('10y');
  await slider.press('Home');
  await expectSelection(0, 4, 2, 48);
  await range.selectOption('3y');
  await expectSelection(2, 2, 6, 888, false);
  await range.selectOption('10y');
  await expectSelection(4, 4, 6, 888, false);
});

test('the margin temperature card distinguishes a cold balance from the heat percentile', async ({ page }, info) => {
  await fixedBatch45Phone(page, info);
  await mockSite(page);
  const latest = { date: '2026-12-29', close: 39_075.91, pct: 76.1, mdd: -32.5, hot: false, cold: true };
  await page.route('**/report/margin-temperature.json', route => route.fulfill({
    json: { version: 1, asOf: latest.date, provisional: false, scope: 'TWSE listed', latest, rows: [latest] },
  }));
  await page.goto('./?page=markets&market=tw');
  const card = page.getByTestId('margin-temperature-card');
  await expect(card.locator('.mt-status-tags')).toHaveText('▼ 過冷提醒（融資比 52 週高點少 32.5%）');
  await expect(card.locator('time')).toHaveText('資料日期 2026/12/29');
  await expect(card.locator('time')).toHaveAttribute('datetime', '2026-12-29');
  expect(await card.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await expect(card.locator('.mt-gauge-head b')).toHaveText(['76.1%', '-32.5%']);
  await captureBatch45(card, page, info, 'margin-cold');
});
