import { dataHealth } from './dataHealth';

// Only public, optional files use this. A missing file may later be published;
// the negative result is bounded and never reused for an HTTP or parse error.
const MISSING_MS = 15 * 60_000;
// Public receipts are in memory only. Missing files must not cause a
// localStorage, sessionStorage or durable device write for a guest.
const missing = new Map<string, number>();
const MAX_MISSING = 128;
export function wasOptionalArtifactMissing(url: string, now = Date.now()): boolean {
  const expires = missing.get(url);
  if (expires === undefined) return false;
  if (expires > now && expires - now <= MISSING_MS) return true;
  missing.delete(url);
  return false;
}
export function rememberOptionalArtifactMissing(url: string, now = Date.now()): void {
  missing.delete(url);
  if (missing.size >= MAX_MISSING) {
    const oldest = missing.keys().next();
    if (!oldest.done) missing.delete(oldest.value);
  }
  missing.set(url, now + MISSING_MS);
}
export function forgetOptionalArtifactMissing(url: string): void {
  missing.delete(url);
}
export function recordOptionalArtifactError(label: string, error: number | 'network' | 'invalid') {
  const detail = typeof error === 'number' ? `暫時無法取得（HTTP ${error}）。`
    : error === 'invalid' ? '來源資料格式無法辨識。' : '網路或回應逾時。';
  dataHealth.record({ id: 'optional:' + label, label, detail, status: error === 'invalid' ? 'invalid' : 'error' });
}
export function recordOptionalArtifactSuccess(label: string, date: string) {
  dataHealth.record({ id: 'optional:' + label, label, status: 'ok', date });
}
