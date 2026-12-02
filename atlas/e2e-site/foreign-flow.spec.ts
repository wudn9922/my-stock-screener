import { expect, test, type Page } from '@playwright/test';
import { researchFixtureBody } from './research-fixtures';
import { mockMarketLogin } from './account-fixture';
import { dailyBars, mockSite } from './mocks';

test.use({ screenshot: 'off' });

async function switchStock(page: Page, symbol: string) {
  await page.getByRole('button', { name: /^切換股票（目前/ }).click();
  const input = page.getByRole('dialog', { name: '搜尋股票' }).getByRole('combobox');
  await input.fill(symbol);
  await expect(page.locator('.search-results [role="option"]').first()).toBeVisible();
  await input.press('Enter');
  await expect(page.getByTestId('active-symbol')).toHaveText(symbol);
}

test('[foreign-flow] chart dates, signed shares, gaps, touch, recovery and market isolation', async ({ page, isMobile }) => {
  await mockMarketLogin(page);
  await mockSite(page);
  const symbol = '1240.TWO';
  const bars = dailyBars(symbol);
  const index = JSON.parse(researchFixtureBody('institutions.json').toString());
  const spec = index.storage.markets.TWO;
  const record = JSON.parse(researchFixtureBody('institutions/TWO.json').toString())[0];
  const field = (row: unknown[], name: string) => spec.shapes[String(row[0])].indexOf(name) + 1;
  const rowsAt = field(record, 'rows');
  const example = record[rowsAt][1];
  const signed = ['+12,345 股', '-9,876 股', '0 股', '無資料'];
  const expected = new Map<string, { text: string; open: string }>();
  record[rowsAt] = [null];
  for (const [i, bar] of bars.slice(-100).entries()) {
    const date = new Date(bar.time * 1000).toISOString().slice(0, 10);
    expected.set(date, { text: signed[i % 4]!, open: bar.open.toFixed(2) });
    if (i % 4 === 3) continue;
    const row = structuredClone(example);
    row[field(row, 'date')] = date;
    const value = [12345, -9876, 0][i % 4]!;
    const flow = row[field(row, 'foreignExDealer')];
    flow[field(flow, 'buy')] = 20000 + value;
    flow[field(flow, 'sell')] = 20000;
    flow[field(flow, 'net')] = value;
    record[rowsAt].push(row);
  }
  const body = JSON.stringify(record);
  spec.records[symbol] = [2, Buffer.byteLength(body), 0];
  let requests = 0;
  await page.route('**/research/institutions.json', route => {
    requests++;
    return requests === 1 ? route.abort('internetdisconnected') : route.fulfill({ json: index });
  });
  await page.route('**/research/institutions/TWO.json', route => {
    expect(route.request().headers().range).toBe(`bytes=2-${1 + Buffer.byteLength(body)}`);
    return route.fulfill({ status: 206, contentType: 'application/json', body });
  });

  await page.goto(`./?page=chart&symbol=${symbol}&tf=1D`);
  const flow = page.getByRole('region', { name: '外資買賣超' });
  const header = page.getByTestId('ohlc-header');
  await expect(header).toContainText('O ');
  await expect(flow).toContainText('資料無法取得');
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect(flow).toContainText('75 日');
  const readout = flow.locator('.foreign-flow-value');
  await expect(readout).toHaveText('2026-10-08 · 無資料');
  const plot = page.getByTestId('chart');
  await plot.scrollIntoViewIfNeeded();
  const box = (await plot.boundingBox())!;
  const y = box.y + box.height * .85;
  const seen = new Set<string>();
  for (let x = box.x + box.width * .25; seen.size < 4 && x < box.x + box.width * .9; x += 3) {
    if (isMobile) await page.touchscreen.tap(x, y);
    else await page.mouse.move(x, y);
    const [day, value] = (await readout.innerText()).split(' · ');
    const sample = expected.get(day!);
    if (sample && !seen.has(value!)) {
      expect(value).toBe(sample.text);
      if (!isMobile) await expect(header).toContainText(`O ${sample.open}`);
      seen.add(value!);
    }
  }
  expect([...seen].sort()).toEqual([...signed].sort());
  if (!isMobile) {
    const x = box.x + box.width * .4;
    await page.mouse.move(x, y);
    await page.mouse.wheel(0, -160);
    await page.mouse.down();
    await page.mouse.move(x + 40, y, { steps: 8 });
    await page.mouse.up();
    await page.mouse.move(x + 20, y);
    const [day, value] = (await readout.innerText()).split(' · ');
    const sample = expected.get(day!)!;
    expect(value).toBe(sample.text);
    await expect(header).toContainText(`O ${sample.open}`);
  }
  await page.getByRole('button', { name: '週期 1W', exact: true }).click();
  await expect(flow).toContainText('僅提供日線');
  await page.getByRole('button', { name: '週期 1M', exact: true }).click();
  await expect(flow).toContainText('僅提供日線');
  await switchStock(page, '2330.TW');
  await expect(flow.getByRole('link', { name: '證交所日報' })).toBeVisible();
  await switchStock(page, 'NVDA');
  await expect(flow).toHaveCount(0);
  await expect(header).toContainText('O ');
  expect(requests).toBe(2);
});
