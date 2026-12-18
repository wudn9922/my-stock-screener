import { expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { digestHasNoDelivery, PushPanel } from '../src/push/PushPanel';

vi.mock('../src/auth/access', () => ({
  accessState: { subscribe: () => () => {}, getSnapshot: () => ({ userId: 'test', storageMode: 'cloud', epoch: 1 }) },
}));
vi.mock('../src/push/webPush', () => ({
  webPushEnabled: () => false, notificationPermission: () => 'unsupported',
}));

it('keeps the digest switch without advertising breakout alerts in a no-key build', () => {
  const html = renderToStaticMarkup(<PushPanel />);
  expect(html).toContain('持股／觀察清單事件提醒');
  expect(html).not.toContain('突破或畫線提醒');
  expect(html).not.toContain('在這台裝置接收通知');
});

it('warns only when both deliveries are known unavailable', () => {
  const email = { userId: 'E' + '0'.repeat(32) };
  const status = { devices: [], configured: true, limit: 10 };
  expect(digestHasNoDelivery(email, null)).toBe(false);
  expect(digestHasNoDelivery(email, status)).toBe(true);
  expect(digestHasNoDelivery({ userId: 'U' + '0'.repeat(32) }, status)).toBe(false);
  expect(digestHasNoDelivery({ ...email, emailAccount: { needsLink: false, lineUserId: 'U' + '1'.repeat(32), email: '', authUserId: '' } }, status)).toBe(false);
  expect(digestHasNoDelivery(email, { ...status, devices: [{ id: 'fixture', label: 'Other', service: '', createdAt: '', lastSuccessAt: null, failureCount: 0, current: false }] })).toBe(false);
});
