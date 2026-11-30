import type { LineIdentity } from '../cloud/lineIdentity';

export interface EmailIdentity {
  kind: 'email';
  userId: string;
  idToken(): string | null;
}

export type AccountIdentity = LineIdentity | EmailIdentity;
export const ACCOUNT_KEY = /^[UE][0-9a-f]{32}$/;
export const SETTINGS_URL = 'https://bxhqpfeberqbtxymghyt.supabase.co/functions/v1/user-settings';

export function accountPost(action: string, token: string, bearer: boolean, payload: Record<string, unknown> = {}) {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (bearer) headers.Authorization = `Bearer ${token}`;
  return {
    method: 'POST',
    headers,
    body: JSON.stringify(bearer ? { ...payload, action } : { ...payload, action, idToken: token }),
  };
}
