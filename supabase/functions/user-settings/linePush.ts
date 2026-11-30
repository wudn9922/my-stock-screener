import { resolveLineRecipient } from '../_shared/accountIdentity.ts';
import type { PolicyDatabase } from '../_shared/storageAccess.ts';
import type { PushMessage } from './webPush.ts';

export async function sendLinePush(
  database: PolicyDatabase, accountKey: string, message: Omit<PushMessage, 'tag'>, token: string, fetcher: typeof fetch,
) {
  try {
    const recipient = await resolveLineRecipient(database, accountKey);
    if (!recipient) {
      console.info('Atlas LINE push skipped: no LINE recipient');
      return;
    }
    const response = await fetcher('https://api.line.me/v2/bot/message/push', {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        to: recipient,
        messages: [{ type: 'text', text: [message.title, message.body, message.url].filter(Boolean).join('\n') }],
      }),
      redirect: 'error',
      signal: AbortSignal.timeout(4000),
    });
    await response.body?.cancel();
    console.info('Atlas LINE push HTTP status', response.status);
  } catch {
    console.warn('Atlas LINE push unavailable');
  }
}
