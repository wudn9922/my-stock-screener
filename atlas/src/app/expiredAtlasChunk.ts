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

function replacementGraph(doc: unknown, entry: string): string[] | null {
  if (!doc || typeof doc !== 'object' || !('version' in doc) || doc.version !== 1
    || !('generations' in doc) || !Array.isArray(doc.generations)) return null;
  const graphs: unknown[] = doc.generations;
  // Mirror v1 asset manifest validation, without using a timestamp or the
  // configured count of retained versions as evidence of a deployment.
  if (!graphs.length || !graphs.every(graph => Array.isArray(graph) && graph.length > 0 && graph.length <= 512
    && graph.every(name => typeof name === 'string' && name.length <= 255 && ASSET_NAME.test(name))
    && new Set(graph).size === graph.length)) return null;
  const validated = graphs as string[][];
  if (!validated[0].some(name => ENTRY_NAME.test(name)) || validated.some(graph => graph.includes(entry))) return null;
  return validated[0];
}

async function releaseKey(graph: string[]): Promise<string> {
  // A graph can contain Vite dependency chunks named index-*.js as well as
  // the actual entry. Use a stable, bounded digest of the entire valid graph.
  const bytes = new TextEncoder().encode(graph.slice().sort().join('\n'));
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  return SESSION_FLAG + ':release:' + Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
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
    const sourceKey = SESSION_FLAG + ':source:' + entry;
    if (sessionStorage.getItem(sourceKey) !== null) return;
    if (sessionStorage.getItem(SESSION_FLAG) !== null) {
      // The old boolean doesn't identify what was reloaded. Conservatively
      // consume this entry's retry once, then let a distinct entry recover.
      sessionStorage.setItem(sourceKey, '1');
      sessionStorage.removeItem(SESSION_FLAG);
      return;
    }
    const response = await fetch(new URL('asset-generations.json', base), {
      cache: 'no-store', credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer', signal: timeout.signal,
    });
    if (!response.ok || !response.headers.get('content-type')?.startsWith('application/json')
      || Number(response.headers.get('content-length')) > MAX_MANIFEST_CHARS) return;
    const body = await response.text();
    if (body.length > MAX_MANIFEST_CHARS) return;
    const graph = replacementGraph(JSON.parse(body), entry);
    if (!graph) return;
    const targetKey = await releaseKey(graph);
    if (timeout.signal.aborted || !stillVisible() || !navigator.onLine || document.visibilityState !== 'visible'
      || location.href !== original) return;
    // Also consume the replacement release: a stale cache may serve a different
    // retired entry after reload without the manifest advancing. Don't loop.
    // Only the entry basename and asset-set digest are stored. If the markers
    // can't be persisted, leave the manual Retry available.
    if (sessionStorage.getItem(targetKey) !== null || sessionStorage.getItem(sourceKey) !== null) return;
    sessionStorage.setItem(sourceKey, '1');
    sessionStorage.setItem(targetKey, '1');
    location.reload();
  } catch {
    // Offline, invalid manifest, blocked session storage: leave the manual button.
  } finally {
    clearTimeout(timer);
    checking = false;
  }
}
