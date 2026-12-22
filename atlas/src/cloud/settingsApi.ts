import { accessState, initializeAccess, requireCloudAccess, currentIdentity } from '../auth/access';
import { getStorageContextKey, userStorage } from '../auth/storage';
import { accountPost, SETTINGS_URL } from '../auth/accountCredential';
import { LocalParameters } from './localParameters';
import type { TimeframeMas } from './stockTimeframeParameters';

export const SETTINGS_API_URL = SETTINGS_URL;
export interface ParameterGroup {
  id: number;
  name: string;
  ma1: number;
  ma2: number;
  ma3: number;
  ma4: number;
}
export interface ParameterStock {
  id: number;
  ticker: string;
  group_id: string;
  ma1: number;
  ma2: number;
  ma3: number;
  ma4: number;
  /** Weekly/monthly MA sets and explicit-empty timeframes; absent or null on rows written before the column existed. */
  timeframe_mas?: TimeframeMas | null;
}
export interface IndexParameter {
  ticker: string;
  name: string;
  ma1: number;
  ma2: number;
  ma3: number;
  ma4: number;
  /** index_configs.timeframe_mas: weekly/monthly index MAs (null before the column exists or when unset). */
  timeframe_mas?: TimeframeMas | null;
}
export { FIXED_STOCK_GROUP, parameterMAs } from './stockParameters';
export const FIXED_PARAMETER_GROUPS = {
  tw_g1: '台股權值',
  tw_g2: '台股熱門',
  us_g1: '美股權值',
  us_g2: '低本益比',
  us_g3: '超級績效',
  us_g4: '美股熱門',
};

export function parseMovingAverages(value: string): number[] {
  const parts = value
    .trim()
    .split(/[\s,，]+/)
    .filter(Boolean);
  const numbers = parts.map(Number);
  if (
    !numbers.length ||
    numbers.length > 4 ||
    numbers.some((n) => !Number.isInteger(n) || n < 1 || n > 1000) ||
    new Set(numbers).size !== numbers.length
  )
    throw new Error('均線請填 1～4 個不重複的整數（1～1000），以逗號分隔。');
  return numbers;
}

export async function settingsApi<T>(action: string, payload: Record<string, unknown> = {}, signal?: AbortSignal, expectedContext?: string): Promise<T> {
  const access = await initializeAccess();
  const context = getStorageContextKey();
  if (expectedContext !== undefined && context !== expectedContext) throw new Error('帳號或儲存權限已變更，請重新操作。');
  if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError');
  if (/^(groups|stocks)\./.test(action) && access.storageMode !== 'cloud')
    return new LocalParameters(userStorage).call(action, payload) as T;
  const isAdminAction = action.startsWith('admin.');
  if (isAdminAction && !access.isAdmin) throw new Error('此操作僅限管理員。');
  if (isAdminAction && action.startsWith('admin.index.') && access.storageMode !== 'cloud')
    throw new Error('大盤雲端參數需由允許 Supabase 儲存的管理員修改。');
  const identity = isAdminAction ? currentIdentity() : await requireCloudAccess();
  if (identity?.userId !== access.userId || context !== getStorageContextKey()) throw new Error('帳號或儲存權限已變更，請重新操作。');
  const idToken = identity?.idToken();
  if (!idToken) throw new Error('登入已過期，目前操作不會上傳。請重新登入 Atlas。');
  const controller = new AbortController();
  const abort = () => controller.abort(signal?.reason);
  signal?.addEventListener('abort', abort, { once: true });
  const unsubscribe = accessState.subscribe(() => {
    if (context !== getStorageContextKey()) controller.abort(new Error('帳號或儲存權限已變更。'));
  });
  // Broker login + two accounting queries run in this request; keep ordinary settings reads at 15s.
  // The AI review may wait for two providers in turn (70 s + 45 s).
  const [deadline, late] = action === 'holdings.sinopac.sync' ? [125000, '永豐同步逾時，請稍後再試'] as const
    : action === 'holdings.review' ? [130000, 'AI 檢討逾時，請稍後再試。'] as const : [15000, '設定讀寫逾時。'] as const;
  const timeout = setTimeout(() => controller.abort(new Error(late)), deadline);
  try {
    const response = await fetch(import.meta.env.VITE_SETTINGS_API_URL || SETTINGS_API_URL, {
      ...accountPost(action, idToken, identity?.kind === 'email', payload),
      signal: controller.signal,
    });
    const result = (await response.json()) as {
      ok?: boolean;
      data?: T;
      error?: string;
    };
    if (context !== getStorageContextKey()) throw new Error('帳號或儲存權限已變更，已忽略舊回應。');
    if (!response.ok || !result.ok)
      throw new Error(response.status === 401 ? (identity?.kind === 'email' ? '信箱登入已過期，請重新登入 Atlas。' : 'LINE 登入已過期，請重新開啟 Atlas。') : result.error || '雲端設定讀寫失敗。');
    return result.data as T;
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener('abort', abort);
    unsubscribe();
  }
}

export function parameterStorageMessage(subject = '參數') {
  const access = accessState.getSnapshot();
  return access.storageMode === 'cloud'
    ? `${subject}已儲存到你的 Supabase 帳號。`
    : access.storageMode === 'device'
      ? `${subject}已保存在此裝置的個人帳號空間，不會上傳。`
      : `${subject}已套用，僅本次瀏覽有效；重新載入後清除，不會保存或上傳。`;
}
