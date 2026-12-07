import { expect, it, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { PushPanel } from '../src/push/PushPanel';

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
