import { PUBLIC_BASE, SCREENER_HOSTING } from './HostingMode';

const ENTRY_NAME = /^index-[A-Za-z0-9_-]{8}\.js$/;
const MODULE_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]*-[A-Za-z0-9_-]{8}\.m?js$/;
const ASSET_NAME = /^[A-Za-z0-9_][A-Za-z0-9_.-]*-[A-Za-z0-9_-]{8}\.(?:m?js|css|woff2?|ttf|otf|wasm|svg|png|jpe?g|webp|gif|avif)$/;
const MAX_MANIFEST_CHARS = 512 * 1024;
const SESSION_FLAG = 'atlas:screener:expired-build-reload';
let checking = false;

function scopedModule(src: string, assets: URL): string | null {
  if (!src.startsWith(assets.href)) return null;
  const name = src.slice(assets.href.length);
  return MODULE_NAME.test(name) ? name : null;
}

function browserLoadFailure(error: unknown, assets: URL): boolean {
  if (!(error instanceof TypeError)) return false;
  const message = error.message;
  // WebKit omits the module URL; the same-origin release manifest must still
  // prove that this tab's entry is no longer in ANY retained asset graph.
  if (/^Importing a module script failed\.?$/.test(message)) return true;
  const match = /^(?:Failed to fetch dynamically imported module|error loading dynamically imported module): (\S+)$/i.exec(message);
  return !!match && scopedModule(match[1], assets) !== null;
}

function releaseRetired(doc: unknown, entry: string): boolean {
  if (!doc || typeof doc !== 'object' || !('version' in doc) || doc.version !== 1
    || !('generations' in doc) || !Array.isArray(doc.generations)) return false;
  const graphs: unknown[] = doc.generations;
  // Mirror v1 asset manifest validation, without using a timestamp or the
  // configured count of retained versions as evidence of a deployment.
  if (!graphs.length || !graphs.every(graph => Array.isArray(graph) && graph.length > 0 && graph.length <= 512
    && graph.every(name => typeof name === 'string' && name.length <= 255 && ASSET_NAME.test(name))
    && new Set(graph).size === graph.length)) return false;
  const validated = graphs as string[][];
  return validated[0].some(name => ENTRY_NAME.test(name))
    && !validated.some(graph => graph.includes(entry));
}

/** Already-open Pages tabs only; do not touch URL, auth, or notification handoff state. */
export async function reloadExpiredAtlasChunk(error: unknown, stillVisible: () => boolean): Promise<void> {
  if (!SCREENER_HOSTING || !import.meta.env.PROD || checking || !stillVisible()
    || !navigator.onLine || document.visibilityState === 'hidden') return;
  const base = new URL(PUBLIC_BASE, location.origin);
  const assets = new URL('assets/', base);
  if (base.origin !== location.origin || !browserLoadFailure(error, assets)) return;
  const entry = scopedModule(document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src ?? '', assets);
  if (!entry || !ENTRY_NAME.test(entry)) return;
  const original = location.href; // in memory only; never sent with the manifest probe
  const timeout = new AbortController();
  checking = true;
  const timer = setTimeout(() => timeout.abort(), 4000);
  try {
    if (sessionStorage.getItem(SESSION_FLAG) !== null) return;
    const response = await fetch(new URL('asset-generations.json', base), {
      cache: 'no-store', credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer', signal: timeout.signal,
    });
    if (!response.ok || !response.headers.get('content-type')?.startsWith('application/json')
      || Number(response.headers.get('content-length')) > MAX_MANIFEST_CHARS) return;
    const body = await response.text();
    if (body.length > MAX_MANIFEST_CHARS || !releaseRetired(JSON.parse(body), entry)) return;
    if (timeout.signal.aborted || !stillVisible() || !navigator.onLine || document.visibilityState !== 'visible'
      || location.href !== original) return;
    // The marker contains no symbol, URL, token, date or response data. If storage
    // is blocked, leave the manual Retry available instead of risking a loop.
    sessionStorage.setItem(SESSION_FLAG, '1');
    location.reload();
  } catch {
    // Offline, invalid manifest, blocked session storage: leave the manual button.
  } finally {
    clearTimeout(timer);
    checking = false;
  }
}
