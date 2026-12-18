import type { LineIdentity } from '../cloud/lineIdentity';
import { emailAccessToken, emailAccountAction, emailSession } from './emailAuth';

const LINK_KEY = 'atlas-line-link-intent';
const LINK_QUERY = 'atlasLinkLine';
let message: string | null = null;

export function noteEmailLineLink(authUserId: string) {
  message = null;
  try {
    sessionStorage.setItem(LINK_KEY, JSON.stringify({ authUserId, expiresAt: Date.now() + 10 * 60_000 }));
  } catch {
    // Without the original account intent the callback must not link anything.
    throw new Error('此瀏覽器無法暫存 LINE 連結驗證；尚未開始連結。請允許網站資料後再試。');
  }
}

export function clearEmailLineLink() {
  try { sessionStorage.removeItem(LINK_KEY); } catch { /* Session storage unavailable. */ }
}

export function linkingLineCallback() {
  return new URLSearchParams(location.search).get(LINK_QUERY) === '1';
}

export function emailLineLinkMessage() { return message; }

export async function linkEmailToLine(authUserId: string, lineIdToken: string) {
  const token = emailAccessToken(authUserId);
  if (!token) throw new Error('信箱登入已變更，請重新開始連結。');
  await emailAccountAction('account.linkLine', token, { lineIdToken });
  message = null;
}

export async function finishEmailLineLink(identity: LineIdentity | null) {
  if (!linkingLineCallback()) return;
  try {
    const intent = JSON.parse(sessionStorage.getItem(LINK_KEY) ?? 'null');
    const session = await emailSession();
    const lineToken = identity?.idToken();
    if (!intent || intent.expiresAt < Date.now() || !session || intent.authUserId !== session.user.id || !lineToken)
      throw new Error('這次 LINE 連結未完成。請回到 Atlas 帳號卡後重試。');
    await linkEmailToLine(session.user.id, lineToken);
    message = null;
  } catch (error) {
    message = error instanceof Error ? error.message : '無法連結 LINE，請再試一次。';
  } finally {
    clearEmailLineLink();
    const url = new URL(location.href);
    url.searchParams.delete(LINK_QUERY);
    history.replaceState(history.state, '', url.href);
  }
}
