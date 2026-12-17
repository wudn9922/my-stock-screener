import { expect } from '@playwright/test';
import { test } from '../e2e-support/test';
import { accessEnvelope, installLineAccount, mockEmptyCloudDrawings } from './account-fixture';
import { mockSite } from './mocks';

test('LINE breakout reminders default off; only the signed-in account can enable them', async ({ page }) => {
  const saved: unknown[] = [];
  let enabled = false;
  await page.route('**/*', route => {
    const host = new URL(route.request().url()).hostname;
    return host === '127.0.0.1' || host === 'localhost' ? route.continue() : route.abort();
  });
  await mockSite(page);
  await installLineAccount(page);
  await mockEmptyCloudDrawings(page);
  await page.route('**/functions/v1/user-settings', route => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.action === 'access.get') return route.fulfill({ json: accessEnvelope(undefined, 'cloud') });
    if (body.action === 'push.breakoutLine.save') {
      saved.push(body.enabled);
      expect(body.accountKey).toBeUndefined();
      expect(body.line_user_id).toBeUndefined();
      enabled = body.enabled === true;
    }
    const output = body.action === 'push.breakoutLine.status' || body.action === 'push.breakoutLine.save'
      ? { available: true, enabled, suspended: false }
      : body.action === 'push.status' ? { configured: false, devices: [], limit: 10 }
        : body.action === 'push.inbox.status' ? { enabled: false }
          : body.action === 'push.eventDigest.status' ? { available: true, enabled: false } : [];
    return route.fulfill({ json: { ok: true, data: output } });
  });
  await page.goto('./?page=console&view=notifications');
  const toggle = page.getByRole('switch', { name: 'LINE 突破提醒' });
  await expect(toggle).toBeEnabled();
  await expect(toggle).not.toBeChecked();
  expect(saved).toEqual([]);
  // The controlled switch changes only after the authenticated response.
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expect.poll(() => saved).toEqual([true]);
  await toggle.click();
  await expect(toggle).not.toBeChecked();
  await expect.poll(() => saved).toEqual([true, false]);
});
