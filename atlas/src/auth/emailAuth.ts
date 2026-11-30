import { createClient, type Session } from '@supabase/supabase-js';
import { accountPost, SETTINGS_URL } from './accountCredential';

const SUPABASE_URL = new URL(SETTINGS_URL).origin;
const key = import.meta.env?.VITE_SUPABASE_PUBLISHABLE_KEY?.trim();
export const emailAuthEnabled = !!key;
let client: ReturnType<typeof createClient> | undefined;
let active: Session | null = null;
let sessionVersion = 0;

function auth() {
  if (!key) throw new Error('信箱登入尚未設定。');
  if (!client) {
    client = createClient(SUPABASE_URL, key, { auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: false } });
    client.auth.onAuthStateChange((_event, session) => { active = session; sessionVersion++; });
  }
  return client.auth;
}

export function subscribeEmailAuth(onChange: () => void) {
  if (!emailAuthEnabled) return () => {};
  let timer: ReturnType<typeof setTimeout> | undefined;
  let previousUser = active?.user.id;
  const { data: { subscription } } = auth().onAuthStateChange((event, session) => {
    // The SDK holds its auth lock during callbacks. Leave it before refreshing access.
    const changed = session?.user.id !== previousUser;
    previousUser = session?.user.id;
    if ((event === 'SIGNED_IN' && changed) || event === 'SIGNED_OUT' || event === 'USER_UPDATED') {
      clearTimeout(timer);
      timer = setTimeout(onChange, 0);
    }
  });
  return () => { clearTimeout(timer); subscription.unsubscribe(); };
}

export async function emailSession() {
  if (!emailAuthEnabled) return null;
  const version = sessionVersion;
  const { data, error } = await auth().getSession();
  if (error) throw new Error('無法恢復信箱登入，請稍後再試。');
  if (sessionVersion === version) active = data.session;
  return active;
}

export function emailAccessToken(userId: string) {
  return active?.user.id === userId && (active.expires_at ?? 0) * 1000 > Date.now() ? active.access_token : null;
}

export async function sendEmailCode(email: string, shouldCreateUser: boolean) {
  const { error } = await auth().signInWithOtp({ email, options: { shouldCreateUser } });
  if (error) {
    if (error.status === 429) throw new Error('寄送過於頻繁，請稍後再試。');
    throw new Error('無法寄送驗證碼，請確認信箱與網路後再試。');
  }
}

export async function verifyEmailCode(email: string, token: string) {
  const { data, error } = await auth().verifyOtp({ email, token, type: 'email' });
  if (error || !data.session) throw new Error('驗證碼錯誤或已過期。請確認最新一封郵件，或重新寄送。');
  return data.session;
}

export async function signOutEmail() {
  const { error } = await auth().signOut({ scope: 'local' });
  if (error) throw new Error('登出未完成，請稍後再試。');
}

export type EmailAccountStatus = { needsLink: true } | { needsLink: false; accountKey: string; lineUserId: string | null };
export const ACCOUNT_KEY = /^[UE][0-9a-f]{32}$/;
const LINE_ID = /^U[0-9a-f]{32}$/;

export async function emailAccountAction(action: string, token: string, payload: Record<string, unknown> = {}, fetcher: typeof fetch = fetch): Promise<EmailAccountStatus> {
  const response = await fetcher(import.meta.env?.VITE_SETTINGS_API_URL || SETTINGS_URL, {
    ...accountPost(action, token, true, payload), signal: AbortSignal.timeout(15000), cache: 'no-store',
  });
  const result = await response.json() as { ok?: boolean; data?: Partial<EmailAccountStatus>; error?: string };
  if (!response.ok || !result.ok) throw new Error(result.error || '無法確認帳號，請稍後再試。');
  const data = result.data;
  if (data?.needsLink === true) return { needsLink: true };
  if (data?.needsLink === false && typeof data.accountKey === 'string' && ACCOUNT_KEY.test(data.accountKey) &&
    (data.lineUserId === null || (typeof data.lineUserId === 'string' && LINE_ID.test(data.lineUserId)))) {
    return { needsLink: false, accountKey: data.accountKey, lineUserId: data.lineUserId };
  }
  throw new Error('帳號回覆格式不正確。請稍後再試。');
}
