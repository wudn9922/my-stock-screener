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
const DAY_MS = 24 * 3600000;
const snapshotDate = new Intl.DateTimeFormat('zh-TW', { month: '2-digit', day: '2-digit', timeZone: 'Asia/Taipei' });

/** Judge the Wayback capture itself, never the report, delivery or most recent attempt time. */
export function newsSnapshotState(image: NewsImage, now: number, historical = false) {
  const captured = Date.parse(image.snapshot ?? '');
  const age = now - captured;
  if (!Number.isFinite(age) || age < -300000) return { display: 'unknown', label: null, nextChange: Infinity } as const;
  if (age <= NEWS_SNAPSHOT_MAX_AGE_MS) {
    return { display: 'image', label: null, nextChange: captured + NEWS_SNAPSHOT_MAX_AGE_MS + 1 } as const;
  }
  const days = Math.floor(age / DAY_MS);
  return {
    display: historical ? 'image' : 'expired',
    label: `${days} 天前的截圖 · ${snapshotDate.format(captured)}`,
    nextChange: captured + (days + 1) * DAY_MS,
  } as const;
}
export function staleSnapshot(image: NewsImage, now = Date.now()): boolean {
  return newsSnapshotState(image, now).display === 'expired';
}
export function newsSnapshotDisplay(image: NewsImage, now = Date.now(), historical = false) {
  return newsSnapshotState(image, now, historical).display;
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

// Independent of news-digest.json: the latest successful summary may contain only WSJ.
// Read only the public capture state, never an error URL or message supplied by the archive.
export function barronsPauseMessage(body: unknown): string | undefined {
  const index = publicIndex.safeParse(body);
  if (!index.success) return;
  const result = z.object({
    failStreak: z.number().int().positive(), failureCode: z.string(), lastFailure: timestamp,
    lastCaptureAt: timestamp.nullish(), lastCaptureSnapshot: timestamp.nullish(),
    sentAt: timestamp.nullish(), snapshot: timestamp.nullish(),
  }).safeParse(index.data.sources["Barron's"]);
  if (!result.success) return;
  const row = result.data;
  if (row.failStreak < 2 && !['access-denied', 'replay-rate-limited'].includes(row.failureCode)) return;
  const lastSuccess = row.lastCaptureAt ?? row.sentAt;
  if (lastSuccess && Date.parse(lastSuccess) > Date.parse(row.lastFailure)) return;
  const reason = row.failureCode === 'archive-too-old' ? '公開存檔超過 36 小時'
    : row.failureCode === 'access-denied' ? '公開存檔拒絕存取' : '尚未取得可用的公開存檔';
  const date = lastSuccess ? '最後成功截圖 ' + snapshotDate.format(Date.parse(lastSuccess)) : '尚無成功截圖紀錄';
  const captured = row.lastCaptureAt ? row.lastCaptureSnapshot : row.snapshot;
  const snapshot = captured ? '；存檔日期 ' + snapshotDate.format(Date.parse(captured)) : '';
  return `Barron's 截圖暫停：${reason}。${date}${snapshot}`;
}

const indexUrl = () => new URL('../news/state.json', reportUrl());
export async function fetchBarronsPause(signal: AbortSignal) {
  const response = await fetch(indexUrl(), { signal, cache: 'no-cache' });
  return response.ok ? barronsPauseMessage(await response.json()) : undefined;
}

export type NewsDigestResult = { status: 'ready'; entries: NewsEntry[] }
  | { status: 'unpublished' | 'summary-error'; images: NewsImage[]; pause?: string };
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
  const index = await fetch(indexUrl(), init);
  if (unpublished && index.status === 404) return { status: 'unpublished', images: [] };
  if (!index.ok) throw new Error('news index unavailable');
  const body: unknown = await index.json();
  const images = publicNewsImages(body);
  const pause = barronsPauseMessage(body);
  if (!unpublished && !images.length && !pause) throw new Error('news digest unavailable');
  return { status: unpublished ? 'unpublished' : 'summary-error', images, ...(pause ? { pause } : {}) };
}
