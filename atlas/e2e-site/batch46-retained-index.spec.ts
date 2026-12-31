import { expect, test } from '../e2e-support/test';
import { buildReport, mockSite } from './mocks';
import { archiveIndexFixture } from '../tests/fixtures/archive-index';

const symbol = '^TWOII';
const notice = '台股這次沿用 12/30 報告（台股掃描覆蓋不足）';
const csv = 'Date,Open,High,Low,Close,Volume\n2026-12-29,289.79,301.39,289.79,300.75,681435000\n2026-12-30,300.80,300.90,296.80,299.96,793988000\n2026-12-31,299.12,304.45,297.03,302.22,813860000\n';
const bars = csv.trim().split('\n').slice(1).map(line => {
  const [date, o, h, l, c, v] = line.split(',');
  return { time: Date.parse(date + 'T00:00:00Z') / 1000, open: Number(o), high: Number(h), low: Number(l), close: Number(c), volume: Number(v) };
});
const now = new Date('2027-01-01T01:30:00+08:00');

for (const source of ['archive', 'official'] as const) {
  test(`OTC card and minichart share the latest completed ${source} session after a retained report`, async ({ page }) => {
    const report = buildReport(2);
    const market = (report.markets as { key: string; indices: { symbol: string; close: number; asOf: string }[] }[]).find(row => row.key === 'tw')!;
    Object.assign(market.indices.find(row => row.symbol === symbol)!, { close: 299.96, changePct: -0.26, asOf: '2026-12-30' });
    report.marketUpdates = { TW: { status: 'retained', asOf: '2026-12-30', reason: '台股掃描覆蓋不足，沿用 2026-12-30 日報' } };
    await page.clock.setFixedTime(now);
    await mockSite(page, { report });
    await page.route('https://raw.githubusercontent.com/wudn9922/my-stock-screener/kline-archive/**', route => {
      const path = decodeURIComponent(new URL(route.request().url()).pathname);
      if (source === 'archive' && path.endsWith('/index/tw/%5ETWOII.json'))
        return route.fulfill({ json: archiveIndexFixture(symbol, { 2026: csv }) });
      if (source === 'archive' && path.endsWith('/tw/^TWOII/2026.csv')) return route.fulfill({ body: csv });
      return route.fulfill({ status: 503 });
    });
    await page.route('**/report/series/index.json', route => route.fulfill({ status: 503 }));
    await page.route('**/report/series/*TWOII.json', route => route.fulfill({ json: { symbol, name: '櫃買指數',
      source: 'TPEx 櫃買中心', interval: '1D', asOf: Date.parse('2026-12-31T09:25:30Z') / 1000, bars } }));
    await page.goto('./?page=markets&market=tw');
    await expect(page.getByText(notice, { exact: true })).toBeVisible();
    const card = page.locator('.index-card').filter({ hasText: symbol });
    await card.scrollIntoViewIfNeeded();
    await expect(card.locator('.index-card-quote b')).toHaveText('302.22');
    await expect(card.locator('.index-card-change')).toContainText('0.75%');
    await expect(card.getByTestId('index-observation')).toHaveText(`收盤 12/31（來源：${source === 'archive' ? '日 K 封存' : '櫃買中心官方日 K'}）`);
    await expect(card.getByRole('button', { name: '放大圖表' })).toBeEnabled();
    await expect(card.getByLabel('顯示 K 線根數')).toHaveText('3');
    await page.goto('./?page=screener&group=tw_all');
    await expect(page.getByText(notice, { exact: true })).toBeVisible();
    await page.goto('./?page=screener&group=us_all');
    await expect(page.locator('.screener-body')).toBeVisible();
    await expect(page.getByText(notice, { exact: true })).toHaveCount(0);
  });
}
