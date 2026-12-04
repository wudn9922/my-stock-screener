import { test } from '../e2e-support/test';
import { expect, type Page } from '@playwright/test';
import { mockSite } from './mocks';
import { accessEnvelope, installLineAccount, OWNER_USER_ID } from './account-fixture';

async function ownerSite(page: Page, applyResult: Record<string, unknown>, options: {
  linkFailures?: number;
  applied?: unknown[];
  messageStatus?: string;
  linkResults?: Record<string, unknown>[];
  manualApplyResult?: Record<string, unknown>;
  manualApplyFailures?: number;
  reflectManualSettlement?: boolean;
} = {}) {
  let linkFailures = options.linkFailures ?? 0;
  let manualApplyFailures = options.manualApplyFailures ?? 0;
  let currentMessageStatus = options.messageStatus ?? String(applyResult.status);
  let linkIndex = 0;
  await mockSite(page);
  await installLineAccount(page, OWNER_USER_ID);
  let doc = { version: 1, accounts: [] as { account: { id: string }; holdings: unknown[]; revision: number }[] };
  const links: { accountId: string; broker: string; market: string; pending: number }[] = [];
  const calls: { action: string; broker?: string; market?: string; account?: { kind: string; currency: string } }[] = [];
  await page.route('**/functions/v1/user-settings', (route) => {
    const body = route.request().postDataJSON();
    calls.push(body);
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(OWNER_USER_ID, 'cloud', true) });
    if (body.action === 'holdings.replaceAccount')
      doc = { version: 1, accounts: [...doc.accounts.filter((e) => e.account.id !== body.account.id),
        { account: body.account, holdings: body.holdings, revision: 1 }] };
    if (body.action === 'holdings.deleteAccount')
      doc = { version: 1, accounts: doc.accounts.filter((e) => e.account.id !== body.accountId) };
    if (body.action === 'holdings.statement.unlink') {
      links.splice(links.findIndex((l) => l.accountId === body.accountId), 1);
      return route.fulfill({ json: { ok: true, data: { unlinked: true } } });
    }
    if (body.action === 'holdings.statement.skip')
      return route.fulfill({ json: { ok: true, data: { status: 'skipped', trades: 2, snapshots: 1, through: '2026-11-19' } } });
    if (body.action === 'holdings.statement.link' && linkFailures > 0) {
      linkFailures -= 1;
      return route.fulfill({ status: 503, json: { ok: false, error: '對帳單同步資料表尚未部署' } });
    }
    if (body.action === 'holdings.statement.link') {
      if (options.applied) doc.accounts[0]!.holdings = options.applied.map((h) => ({ ...(h as object), accountId: body.accountId }));
      links.push({ accountId: body.accountId, broker: body.broker, market: body.market, pending: 0 });
      return route.fulfill({ json: { ok: true, data: options.linkResults?.[linkIndex++] ?? applyResult } });
    }
    if (body.action === 'holdings.statement.apply') {
      if (manualApplyFailures > 0) {
        manualApplyFailures -= 1;
        return route.fulfill({ status: 503, json: { ok: false, error: '測試用套用失敗' } });
      }
      const result = options.manualApplyResult ?? applyResult;
      if (options.reflectManualSettlement && result.status === 'ok') currentMessageStatus = 'ok';
      return route.fulfill({ json: { ok: true, data: result } });
    }
    if (body.action === 'holdings.statement.status')
      return route.fulfill({ json: { ok: true, data: { links, unlinkedPending: 0, messages: [
        { broker: 'cathay', receivedAt: '2026-11-19T12:00:00Z', reportDate: '2026-11-19', status: currentMessageStatus, trades: 2, processedAt: '2026-11-19T12:01:00Z' },
        { broker: null, receivedAt: '2026-11-20T12:00:00Z', reportDate: null, status: 'password', trades: 0, processedAt: '2026-11-20T12:01:00Z' },
      ] } } });
    return route.fulfill({ json: { ok: true, data: String(body.action).startsWith('holdings.') ? doc : [] } });
  });
  await page.goto('./?page=watchlist');
  await page.getByRole('group', { name: '自選檢視' }).getByRole('button', { name: '持股', exact: true }).click();
  await page.getByRole('button', { name: '新增帳戶', exact: true }).click();
  const form = page.getByRole('form', { name: '新增持股帳戶' });
  await form.getByRole('combobox', { name: '新增方式' }).selectOption('email');
  return { form, calls, panel: page.getByRole('region', { name: 'Email 對帳單同步' }), accounts: () => doc.accounts.length };
}

test('owner creates a Cathay US account linked to e-mail statements and sees its log', async ({ page }, info) => {
  const { form, calls, panel } = await ownerSite(page, { status: 'ok', applied: 2 }, { applied: [{
    id: '30000000-0000-4000-8000-000000000001', symbol: 'ZTS', market: 'US', quantity: '2.123456000000000000',
    averageCost: '150.250000000000000000', costCurrency: 'USD', source: 'api', updatedAt: '2026-11-24T08:00:00Z' }] });
  await expect(form.getByRole('combobox', { name: '對帳單券商' }).getByRole('option', { name: /凱基/ })).toHaveAttribute('disabled', '');
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰美股');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(panel).toContainText('國泰證券 美股');
  await expect(page.getByText('已建立並連結 Email 對帳單。已套用 2 筆成交。')).toBeVisible();
  await expect(panel.getByRole('list', { name: '最近處理的對帳單' })).toContainText('2026/11/19');
  await expect(panel).toContainText('PDF 密碼不正確');
  // Quantities read from statements show two decimals; the correction form keeps the exact value.
  await expect(page.getByRole('article', { name: 'ZTS 持股' })).toContainText('2.12 股');
  // Manual corrections stay available on a synced account.
  await expect(page.getByRole('button', { name: '修正持股', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: '修正持股', exact: true }).click();
  await expect(page.getByRole('textbox', { name: '第 1 列股數' })).toHaveValue('2.123456');
  await expect(page.getByRole('textbox', { name: '第 1 列均價' })).toHaveValue('150.25');
  const actions = calls.map((c) => c.action);
  expect(actions.indexOf('holdings.replaceAccount')).toBeLessThan(actions.indexOf('holdings.statement.link'));
  expect(await page.evaluate(() => document.scrollingElement!.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  if (info.project.name === 'mobile-chromium') {
    await panel.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath('statement-sync-390.png') });
  }
});

test('recent statements show refreshed applied metadata and distinguish explicit skips', async ({ page }) => {
  const { form, panel } = await ownerSite(page, { status: 'oversell', symbol: 'UHS' }, {
    manualApplyResult: { status: 'ok', applied: 2 }, reflectManualSettlement: true,
  });
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰美股');
  await form.getByRole('button', { name: '建立並連結' }).click();
  const log = panel.getByRole('list', { name: '最近處理的對帳單' });
  await expect(log).toContainText('賣出股數超過帳上持股，已暫停套用');
  await panel.getByRole('button', { name: '立即套用', exact: true }).click();
  await expect(log.getByText('已套用', { exact: true })).toBeVisible();
  await expect(log).not.toContainText('賣出股數超過帳上持股');
  // No provider or DB query: emulate a historical message the SQL marked skipped.
  const accountId = await page.getByRole('combobox', { name: '持股帳戶', exact: true }).inputValue();
  await page.route('**/functions/v1/user-settings', (route) =>
    route.request().postDataJSON().action === 'holdings.statement.status'
      ? route.fulfill({ json: { ok: true, data: {
          links: [{ accountId, broker: 'cathay', market: 'US', pending: 0 }],
          unlinkedPending: 0,
          messages: [{ broker: 'cathay', receivedAt: '2026-11-19T12:00:00Z', reportDate: '2026-11-19',
            status: 'skipped', trades: 2, processedAt: '2026-11-19T12:01:00Z' }],
        } } })
      : route.fallback());
  await panel.getByRole('button', { name: '立即套用', exact: true }).click();
  await expect(log).toContainText('包含略過的晚到資料，該部分未計入持股');
  await expect(log.getByText('已套用', { exact: true })).toHaveCount(0);
});

test('owner links a SinoPac Taiwan account that stays editable', async ({ page }) => {
  const { form, calls, panel } = await ownerSite(page, { status: 'ok', applied: 1, snapshots: 1, missingCost: 1 });
  await form.getByRole('combobox', { name: '對帳單券商' }).selectOption('sinopac');
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('永豐台股');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(panel).toContainText('永豐證券 台股');
  await expect(page.getByText(/已套用 1 筆成交。有 1 檔庫存沒有成本資料/)).toBeVisible();
  expect(calls.find((c) => c.action === 'holdings.replaceAccount')?.account).toMatchObject({ kind: 'tw-broker', currency: 'TWD' });
  expect(calls.find((c) => c.action === 'holdings.statement.link')).toMatchObject({ broker: 'sinopac', market: 'TW' });
  // Not the read-only SinoPac API account: costs can be filled in by hand.
  await expect(page.getByRole('button', { name: '修正持股', exact: true })).toBeEnabled();
});

test('a late statement is reported as pending reconciliation, not a successful import or service outage', async ({ page }) => {
  const { form, panel, calls } = await ownerSite(page, { status: 'out-of-order', applied: 0, symbol: 'UHS', tradeDate: '2026-11-18' });
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰美股');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(page.getByText(/已建立並連結 Email 對帳單。2026\/11\/18 UHS 對帳單晚到.*持股未變更/)).toBeVisible();
  await expect(panel.getByRole('list')).toContainText('此帳戶的待處理資料未套用');
  await expect(panel).not.toContainText('服務暫時無法使用');
  // The owner's way out: skipping is confirmed, changes no holdings and asks for a manual correction.
  const skip = panel.getByRole('button', { name: '略過晚到資料', exact: true });
  page.once('dialog', (dialog) => void dialog.dismiss());
  await skip.click();
  expect(calls.some((c) => c.action === 'holdings.statement.skip')).toBe(false);
  page.once('dialog', (dialog) => void dialog.accept());
  await skip.click();
  await expect(page.getByText(/已略過 2 筆成交、1 份庫存，持股未變更。請用「修正持股」.*2026\/11\/19/)).toBeVisible();
  expect(calls.filter((c) => c.action === 'holdings.statement.skip')).toHaveLength(1);
  await expect(skip).toBeHidden();
  // The older out-of-order log must not revive the button after switching views.
  const account = page.getByRole('combobox', { name: '持股帳戶', exact: true });
  const accountId = await account.inputValue();
  await account.selectOption('all');
  await expect(panel).toHaveCount(0);
  await account.selectOption(accountId);
  await expect(panel.getByRole('button', { name: '立即套用', exact: true })).toBeVisible();
  await expect(skip).toHaveCount(0);
});

test('the skip control is offered only while the account is blocked by a late statement', async ({ page }) => {
  const { form, panel } = await ownerSite(page, { status: 'ok', applied: 0 });
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰美股');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(panel.getByRole('button', { name: '立即套用', exact: true })).toBeVisible();
  await expect(panel.getByRole('button', { name: '略過晚到資料' })).toHaveCount(0);
});

test('the initial link result overrides an ok mail log, stays account-scoped and clears after a successful apply', async ({ page }) => {
  const late = { status: 'out-of-order', applied: 0, symbol: 'UHS', tradeDate: '2026-11-18' };
  const { form, panel, calls } = await ownerSite(page, late, {
    messageStatus: 'ok',
    linkResults: [late, { status: 'ok', applied: 0 }],
    manualApplyResult: { status: 'ok', applied: 2 },
    manualApplyFailures: 1,
  });
  const create = async (broker: string, name: string) => {
    await form.getByRole('combobox', { name: '對帳單券商' }).selectOption(broker);
    await form.getByRole('textbox', { name: '帳戶名稱' }).fill(name);
    await form.getByRole('button', { name: '建立並連結' }).click();
  };
  const account = page.getByRole('combobox', { name: '持股帳戶', exact: true });
  const skip = panel.getByRole('button', { name: '略過晚到資料', exact: true });
  const apply = panel.getByRole('button', { name: '立即套用', exact: true });
  await create('cathay', '國泰美股');
  await expect(panel.getByRole('list', { name: '最近處理的對帳單' })).toContainText('已套用');
  await expect(page.getByText(/已建立並連結 Email 對帳單。2026\/11\/18 UHS 對帳單晚到/)).toBeVisible();
  await expect(skip).toBeVisible();
  expect(calls.filter((c) => c.action === 'holdings.statement.apply' || c.action === 'holdings.statement.skip')).toHaveLength(0);
  const cathayId = await account.inputValue();

  await page.getByRole('button', { name: '新增帳戶', exact: true }).click();
  await form.getByRole('combobox', { name: '新增方式' }).selectOption('email');
  await create('sinopac', '永豐台股');
  await expect(panel).toContainText('永豐證券 台股');
  await expect(skip).toHaveCount(0);
  await expect(page.getByText(/UHS 對帳單晚到/)).toHaveCount(0);
  const sinopacId = await account.inputValue();
  expect(sinopacId).not.toBe(cathayId);
  await account.selectOption(cathayId);
  await expect(panel).toContainText('國泰證券 美股');
  await expect(skip).toBeVisible();

  await apply.click();
  await expect(panel.getByRole('alert')).toContainText('測試用套用失敗');
  await expect(skip).toBeVisible();
  await apply.click();
  await expect(page.getByText('已套用 2 筆成交。', { exact: true })).toBeVisible();
  await expect(panel.getByRole('alert')).toHaveCount(0);
  await expect(skip).toHaveCount(0);
  await account.selectOption(sinopacId);
  await expect(panel).toContainText('永豐證券 台股');
  await expect(page.getByText('已套用 2 筆成交。', { exact: true })).toHaveCount(0);
  await account.selectOption(cathayId);
  await expect(apply).toBeVisible();
  await expect(skip).toHaveCount(0);
  expect(calls.filter((c) => c.action === 'holdings.statement.apply')).toHaveLength(2);
  expect(calls.filter((c) => c.action === 'holdings.statement.skip')).toHaveLength(0);
});

test('unlinking and linking the same broker to a new account does not reuse the old late result', async ({ page }) => {
  const late = { status: 'out-of-order', applied: 0, symbol: 'UHS', tradeDate: '2026-11-18' };
  const { form, panel, calls } = await ownerSite(page, late, {
    messageStatus: 'ok',
    linkResults: [late, { status: 'ok', applied: 0 }],
  });
  const account = page.getByRole('combobox', { name: '持股帳戶', exact: true });
  const skip = panel.getByRole('button', { name: '略過晚到資料', exact: true });
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰原帳戶');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(skip).toBeVisible();
  const oldId = await account.inputValue();
  page.once('dialog', (dialog) => void dialog.accept());
  await panel.getByRole('button', { name: '取消連結', exact: true }).click();
  await expect(panel).toHaveCount(0);
  await page.getByRole('button', { name: '新增帳戶', exact: true }).click();
  await form.getByRole('combobox', { name: '新增方式' }).selectOption('email');
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰新帳戶');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(panel).toContainText('國泰證券 美股');
  await expect(page.getByText('已建立並連結 Email 對帳單。沒有待套用的成交。')).toBeVisible();
  await expect(skip).toHaveCount(0);
  const newId = await account.inputValue();
  expect(newId).not.toBe(oldId);
  await account.selectOption(oldId);
  await expect(panel).toHaveCount(0);
  await expect(page.getByText(/UHS 對帳單晚到/)).toHaveCount(0);
  await account.selectOption(newId);
  await expect(panel.getByRole('button', { name: '立即套用', exact: true })).toBeVisible();
  await expect(skip).toHaveCount(0);
  expect(calls.filter((c) => c.action === 'holdings.statement.link')).toHaveLength(2);
  expect(calls.filter((c) => c.action === 'holdings.statement.apply' || c.action === 'holdings.statement.skip')).toHaveLength(0);
});

test('a failed link leaves no account behind, a linked broker cannot be added twice, and a linked account can be deleted', async ({ page }) => {
  const { form, calls, panel, accounts } = await ownerSite(page, { status: 'ok', applied: 0 }, { linkFailures: 1 });
  await form.getByRole('textbox', { name: '帳戶名稱' }).fill('國泰美股');
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(page.getByRole('alert')).toContainText('尚未部署');
  expect(accounts()).toBe(0);
  await form.getByRole('button', { name: '建立並連結' }).click();
  await expect(panel).toContainText('國泰證券 美股');
  expect(accounts()).toBe(1);
  await page.getByRole('button', { name: '新增帳戶', exact: true }).click();
  await form.getByRole('combobox', { name: '新增方式' }).selectOption('email');
  await expect(form.getByRole('combobox', { name: '對帳單券商' }).getByRole('option', { name: /國泰/ })).toHaveAttribute('disabled', '');
  await expect(form.getByRole('button', { name: '建立並連結' })).toBeDisabled();
  await expect(form.getByRole('note')).toContainText('已連結「國泰美股」');
  page.once('dialog', (dialog) => void dialog.accept());
  await page.getByRole('button', { name: '刪除帳戶', exact: true }).click();
  await expect.poll(accounts).toBe(0);
  const actions = calls.map((c) => c.action);
  expect(actions.lastIndexOf('holdings.statement.unlink')).toBeLessThan(actions.lastIndexOf('holdings.deleteAccount'));
});

test('non-owners never see the e-mail option', async ({ page }) => {
  await mockSite(page);
  await installLineAccount(page);
  await page.route('**/functions/v1/user-settings', (route) => {
    const body = route.request().postDataJSON();
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (String(body.action).startsWith('holdings.statement.')) throw new Error('non-owner requested statement data');
    return route.fulfill({ json: { ok: true, data: String(body.action).startsWith('holdings.') ? { version: 1, accounts: [] } : [] } });
  });
  await page.goto('./?page=watchlist');
  await page.getByRole('group', { name: '自選檢視' }).getByRole('button', { name: '持股', exact: true }).click();
  await page.getByRole('button', { name: '新增帳戶', exact: true }).click();
  await expect(page.getByRole('combobox', { name: '新增方式' }).getByRole('option')).toHaveText(['API 自動同步', '匯入 CSV']);
});
