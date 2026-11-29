import { expect, test } from '@playwright/test';
import { buildReport, mockSite } from './mocks';
import { accessEnvelope, accountPreference, installLineAccount } from './account-fixture';
import { createWatchlist } from '../src/watchlists/model';

test('restore missing cloud lists from an empty device', async ({ page }, testInfo) => {
  await installLineAccount(page);
  await mockSite(page, { report: buildReport(20) });
  const rows = Array.from({ length: 5 }, (_, i) => {
    const definition = createWatchlist({ name: `雲端策略 ${i + 1}`, market: 'TW', group: 'tw_all', filters: '' });
    return { id: definition.id, definition, updated_at: '2026-11-29T00:00:00Z' };
  });
  let discoveries = 0;
  await page.route('**/functions/v1/user-settings', async route => {
    const body = route.request().postDataJSON();
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (body.action === 'watchlists.list') discoveries++;
    const data = body.action === 'watchlists.list' ? rows
      : body.action === 'watchlists.save' ? { updated_at: rows[0].updated_at } : [];
    return route.fulfill({ json: { ok: true, data } });
  });
  await page.goto('./?page=screener&group=tw_all');
  const notice = page.getByRole('region', { name: '雲端清單還原' });
  await expect(notice).toContainText('雲端有 5 份清單尚未在此裝置');
  await expect(notice).toContainText('雲端策略 5');
  expect(discoveries).toBe(1);
  // Navigate without a reload: discovery must be shared between the two kept pages.
  await page.getByRole('button', { name: '自選', exact: true }).first().click();
  await expect(notice).toContainText('雲端有 5 份清單尚未在此裝置');
  expect(discoveries).toBe(1);
  if (testInfo.project.name === 'iphone-webkit')
    await page.screenshot({ path: testInfo.outputPath('cloud-restore-390.png') });
  await notice.getByRole('button', { name: '全部還原' }).click();
  await expect(notice.getByRole('status')).toContainText('已還原 5 份清單');
  const picker = page.getByRole('group', { name: '我的自選清單' });
  await expect(picker.getByRole('option')).toHaveCount(5);
  await expect(picker.getByRole('option', { name: /雲端策略 5/ })).toHaveCount(1);
  const persisted = await page.evaluate(key => JSON.parse(localStorage.getItem(key) ?? '{}'), accountPreference('atlas-saved-watchlists-v1', undefined, 'cloud'));
  expect(persisted.lists).toHaveLength(5);
  expect(persisted.lists.map((list: { id: string }) => list.id)).toEqual(rows.map(row => row.id));
});
