import { getStorageContextKey, userStorage } from '../auth/storage';
import { defaultPolicy } from './entrySizing';
import type { RiskMarket } from './riskCapital';

export type RiskPolicy = ReturnType<typeof defaultPolicy>;
const policyKey = (market: RiskMarket) => 'risk-entry-policy:' + market;
const sourceKey = (market: RiskMarket) => 'risk-capital-source:' + market;
const manualKey = (market: RiskMarket) => 'risk-manual-capital:' + market;
function read(key: string) {
  try { return userStorage.getItem(key); } catch { return null; }
}

export function savedPolicy(market: RiskMarket): RiskPolicy {
  const policy = defaultPolicy(market);
  try {
    const data: unknown = JSON.parse(read(policyKey(market)) ?? '{}');
    if (typeof data === 'object' && data) for (const k of Object.keys(policy) as (keyof RiskPolicy)[]) {
      const value: unknown = (data as Partial<RiskPolicy>)[k];
      if (typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value) && Number(value) <= 100) policy[k] = value;
    }
  } catch { /* A damaged record falls back to the defaults. */ }
  return policy;
}
/** Last account chosen by hand for this market; null = choose automatically. */
export const savedCapitalSource = (market: RiskMarket) => read(sourceKey(market));
export function savedManualCapital(market: RiskMarket) {
  const value = read(manualKey(market)) ?? '';
  return /^\d{1,15}(?:\.\d+)?$/.test(value) ? value : '';
}

/** Returns false when the browser refused the write. `context` guards against writing one identity's input to another. */
function write(context: string, key: string, value: string | null) {
  if (context !== getStorageContextKey()) return true;
  try {
    if (value === null) userStorage.removeItem(key);
    else userStorage.setItem(key, value);
    return true;
  } catch { return false; }
}
export const savePolicy = (context: string, market: RiskMarket, policy: RiskPolicy | null) => write(context, policyKey(market), policy && JSON.stringify(policy));
export const saveCapitalSource = (context: string, market: RiskMarket, key: string | null) => write(context, sourceKey(market), key);
export const saveManualCapital = (context: string, market: RiskMarket, value: string) => write(context, manualKey(market), value.trim() || null);
