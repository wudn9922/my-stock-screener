import { dataHealth } from './dataHealth';

// Only public, optional files use this. A missing file may later be published;
// the negative result is bounded and never reused for an HTTP or parse error.
const MISSING_MS = 15 * 60_000;
const storagePrefix = 'atlas:missing-public-report:';
export function wasOptionalArtifactMissing(url: string, now = Date.now()): boolean {
  try {
    const expires = Number(sessionStorage.getItem(storagePrefix + url));
    return Number.isFinite(expires) && expires > now && expires - now <= MISSING_MS;
  } catch { return false; }
}
export function rememberOptionalArtifactMissing(url: string, now = Date.now()): void {
  try { sessionStorage.setItem(storagePrefix + url, String(now + MISSING_MS)); } catch { /* Storage is optional. */ }
}
export function forgetOptionalArtifactMissing(url: string): void {
  try { sessionStorage.removeItem(storagePrefix + url); } catch { /* Storage is optional. */ }
}
export function recordOptionalArtifactError(label: string, error: number | 'network' | 'invalid') {
  const detail = typeof error === 'number' ? `暫時無法取得（HTTP ${error}）。`
    : error === 'invalid' ? '來源資料格式無法辨識。' : '網路或回應逾時。';
  dataHealth.record({ id: 'optional:' + label, label, detail, status: error === 'invalid' ? 'invalid' : 'error' });
}
export function recordOptionalArtifactSuccess(label: string, date: string) {
  dataHealth.record({ id: 'optional:' + label, label, status: 'ok', date });
}
