import { z } from 'zod';
import { reportUrl } from './loadReport';

const timestamp = z.string().datetime({ offset: true });
export const newsImageSchema = z.object({
  source: z.string().min(1),
  file: z.string().regex(/^[A-Za-z0-9_-]+\.jpg$/),
  snapshot: timestamp.nullable(),
  sentAt: timestamp,
});
export const newsEntrySchema = z.object({
  generatedAt: timestamp,
  text: z.string().min(1),
  screenshots: z.array(newsImageSchema),
});
export type NewsImage = z.infer<typeof newsImageSchema>;
export type NewsEntry = z.infer<typeof newsEntrySchema>;
const envelope = z.object({ version: z.literal(1), latest: z.unknown(), history: z.array(z.unknown()) });
export function parseNewsDigest(body: unknown): NewsEntry[] {
  const parsed = envelope.safeParse(body);
  if (!parsed.success || !Object.hasOwn(parsed.data, 'latest')) throw new Error('invalid news digest');
  const seen = new Set<string>();
  const entries = [parsed.data.latest, ...parsed.data.history].flatMap(value => {
    const entry = newsEntrySchema.safeParse(value);
    if (!entry.success || seen.has(entry.data.generatedAt)) return [];
    seen.add(entry.data.generatedAt);
    return [entry.data];
  }).sort((a, b) => Date.parse(b.generatedAt) - Date.parse(a.generatedAt));
  if (!entries.length && (parsed.data.latest !== null || parsed.data.history.length !== 0)) {
    throw new Error('no decodable news digest entries');
  }
  return entries;
}
export function newsImageUrl(file: string): string {
  return new URL('../news/' + encodeURIComponent(file), reportUrl()).href;
}
export const NEWS_SNAPSHOT_MAX_AGE_MS = 36 * 3600000;
export function staleSnapshot(image: NewsImage, now = Date.now()): boolean {
  return image.snapshot !== null && now - Date.parse(image.snapshot) > NEWS_SNAPSHOT_MAX_AGE_MS;
}
export function newsSnapshotDisplay(image: NewsImage, now = Date.now(), historical = false) {
  const age = image.snapshot === null ? NaN : now - Date.parse(image.snapshot);
  if (historical) return 'image';
  if (!Number.isFinite(age) || age < -300000) return 'unknown';
  return age > NEWS_SNAPSHOT_MAX_AGE_MS ? 'expired' : 'image';
}
// The screenshot publisher and digest publisher are independent. This fallback reads
// only previously published images, never LINE text, user settings or arbitrary URLs.
const publicIndex = z.object({ version: z.literal(1), sources: z.record(z.string(), z.unknown()) });
const publicSources = { WSJ: 'wsj', "Barron's": 'barrons' };
export function publicNewsImages(body: unknown): NewsImage[] {
  const { sources } = publicIndex.parse(body);
  return Object.entries(publicSources).flatMap(([source, prefix]) => {
    const row = z.object({ file: z.string(), sentAt: timestamp, snapshot: timestamp.nullish() }).safeParse(sources[source]);
    if (!row.success) return [];
    const match = /^docs\/news\/([a-z]+)-(\d{8})-([a-f0-9]{12})\.jpg$/.exec(row.data.file);
    if (!match || match[1] !== prefix) return [];
    return [{ source, file: row.data.file.slice('docs/news/'.length), sentAt: row.data.sentAt, snapshot: row.data.snapshot ?? null }];
  }).sort((a,b) => Date.parse(b.sentAt) - Date.parse(a.sentAt));
}

export type NewsDigestResult = { status: 'ready'; entries: NewsEntry[] }
  | { status: 'unpublished' | 'summary-error'; images: NewsImage[] };
export async function fetchNewsDigest(signal?: AbortSignal): Promise<NewsDigestResult> {
  const init = { signal, cache: 'no-cache' as const };
  let response: Response | undefined;
  try {
    response = await fetch(new URL('news-digest.json', reportUrl()), init);
  } catch (error) {
    if (signal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) throw error;
    // Network outage: the independently published public index may still be available.
  }
  if (response?.ok) return { status: 'ready', entries: parseNewsDigest(await response.json()) };
  const unpublished = response?.status === 404;
  if (response && !unpublished && response.status < 500) throw new Error('news digest unavailable');
  signal?.throwIfAborted();
  const index = await fetch(new URL('../news/state.json', reportUrl()), init);
  if (unpublished && index.status === 404) return { status: 'unpublished', images: [] };
  if (!index.ok) throw new Error('news index unavailable');
  const images = publicNewsImages(await index.json());
  if (!unpublished && !images.length) throw new Error('news digest unavailable');
  return { status: unpublished ? 'unpublished' : 'summary-error', images };
}
