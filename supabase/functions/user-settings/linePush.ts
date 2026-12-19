import { resolveLineRecipient, resolveStableLineRecipient } from '../_shared/accountIdentity.ts';
import type { PolicyDatabase } from '../_shared/storageAccess.ts';
import type { LineOutcome, PushMessage } from './webPush.ts';

export type LineRetry = string | { stableEventId: string; sessionStartAt?: string };

async function recipientRetryKey(account: string, recipient: string, event: string) {
  const subject = JSON.stringify(['atlas-line-push-retry-v1', account, recipient, event]);
  const bits = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(subject))).subarray(0, 16);
  bits[6] = (bits[6] & 0x0f) | 0x50;
  bits[8] = (bits[8] & 0x3f) | 0x80;
  const hex = Array.from(bits, byte => byte.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

export async function sendLinePushResult(
  database: PolicyDatabase, accountKey: string, message: Omit<PushMessage, 'tag'>, token: string, fetcher: typeof fetch,
  retry?: LineRetry, beforePost?: (recipient: string) => Promise<void | boolean>,
): Promise<LineOutcome> {
  let started = false;
  try {
    const recipient = typeof retry === 'object'
      ? await resolveStableLineRecipient(database, accountKey, retry.sessionStartAt)
      : await resolveLineRecipient(database, accountKey);
    if (!recipient) {
      console.info('Atlas LINE push skipped: no LINE recipient');
      return 'no-target';
    }
    // Existing callers with a saved UUID keep it. Breakout retries are scoped
    // to the actual LINE destination, which can change for a linked account.
    const retryKey = typeof retry === 'object' ? await recipientRetryKey(accountKey, recipient, retry.stableEventId) : retry;
    const headers: Record<string, string> = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' };
    if (retryKey) headers['X-Line-Retry-Key'] = retryKey;
    if (await beforePost?.(recipient) === false) return 'no-target';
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
