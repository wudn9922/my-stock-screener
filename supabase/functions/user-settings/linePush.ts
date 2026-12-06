import { resolveLineRecipient } from '../_shared/accountIdentity.ts';
import type { PolicyDatabase } from '../_shared/storageAccess.ts';
import type { PushMessage } from './webPush.ts';

type LineOutcome = 'accepted' | 'no-target' | 'retryable' | 'ambiguous' | 'failed';

export async function sendLinePushResult(
  database: PolicyDatabase, accountKey: string, message: Omit<PushMessage, 'tag'>, token: string, fetcher: typeof fetch,
  retryKey?: string, beforePost?: () => Promise<void>,
): Promise<LineOutcome> {
  let started = false;
  try {
    const recipient = await resolveLineRecipient(database, accountKey);
    if (!recipient) {
      console.info('Atlas LINE push skipped: no LINE recipient');
      return 'no-target';
    }
    const headers: Record<string, string> = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
    if (retryKey) headers['X-Line-Retry-Key'] = retryKey;
    await beforePost?.();
    started = true;
    const response = await fetcher('https://api.line.me/v2/bot/message/push', {
      method: 'POST', headers,
      body: JSON.stringify({
        to: recipient,
        messages: [{ type: 'text', text: [message.title, message.body, message.url].filter(Boolean).join('\n') }],
      }),
      redirect: 'error',
      signal: AbortSignal.timeout(4000),
    });
    const accepted = response.ok || (retryKey && response.status === 409 && !!response.headers.get('x-line-accepted-request-id'));
    await response.body?.cancel().catch(() => undefined);
    console.info('Atlas LINE push HTTP status', response.status);
    return accepted ? 'accepted' : response.status >= 500 ? 'ambiguous' : 'failed';
  } catch {
    console.warn('Atlas LINE push unavailable');
    return started ? 'ambiguous' : 'retryable';
  }
}

export async function sendLinePush(
  database: PolicyDatabase, accountKey: string, message: Omit<PushMessage, 'tag'>, token: string, fetcher: typeof fetch,
) {
  await sendLinePushResult(database, accountKey, message, token, fetcher);
}
