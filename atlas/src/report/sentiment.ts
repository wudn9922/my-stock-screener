import { z } from 'zod';

export type SentimentMarket = 'tw' | 'us';
export type SentimentLayer = 'retail' | 'youtube' | 'analysts';

const day = z.iso.date();
const amount = z.number().min(0).max(100);
const change = z.number().min(-100).max(100);
const count = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER);
const text = z.string().trim().min(1).max(1000);
const httpsLink = z.string().trim().max(2048).refine(value => {
  if (!/^https:\/\//i.test(value) || /[\s\\]/u.test(value)) return false;
  try {
    const link = new URL(value);
    return link.protocol === 'https:' && Boolean(link.hostname) && !link.username && !link.password;
  } catch {
    return false;
  }
}, 'Expected a public HTTPS URL without credentials');

const layer = z.strictObject({
  bullish_pct: amount,
  bearish_pct: amount,
  neutral_pct: amount,
  sample_size: count.positive(),
  wow_change_pp: z.strictObject({ bullish: change, bearish: change, neutral: change }).nullable(),
  basis_note: text.nullable().default(null),
}).refine(stats => Math.abs(stats.bullish_pct + stats.bearish_pct + stats.neutral_pct - 100) <= 0.20000001,
  'The three observed percentages must add to 100 within rounding');

export type SentimentLayerData = z.output<typeof layer>;

const market = z.strictObject({ retail: layer.nullable(), youtube: layer.nullable(), analysts: layer.nullable() });
const exclusion = z.strictObject({ retail: count.nullable(), youtube: count.nullable(), analysts: count.nullable() });
const exclusions = z.strictObject({ tw: exclusion, us: exclusion });

const reportSchema = z.strictObject({
  schema_version: z.literal(1),
  kind: z.enum(['sample', 'report']),
  sample_date: day.nullable(),
  generated_at: z.iso.datetime({ offset: true }).refine(value => value.endsWith('+08:00')).nullable(),
  period: z.strictObject({ start: day, end: day }).nullable(),
  markets: z.strictObject({ tw: market, us: market }),
  summary: text.nullable().default(null),
  highlights: z.array(z.strictObject({
    market: z.enum(['tw', 'us']),
    stance: z.enum(['bullish', 'bearish', 'neutral']),
    summary: text,
    source_name: text,
    date: day,
    url: httpsLink,
  })).max(60),
  excluded: exclusions.default(() => ({
    tw: { retail: null, youtube: null, analysts: null },
    us: { retail: null, youtube: null, analysts: null },
  })),
  notes: z.array(text).max(20),
}).superRefine((report, ctx) => {
  const generatedDay = report.generated_at?.slice(0, 10);
  if (report.kind === 'sample' ? !report.sample_date : report.sample_date !== null || !generatedDay)
    ctx.addIssue({ code: 'custom', path: ['sample_date'], message: 'Distinguish an observed report date from a sample date' });
  if (report.period && (report.period.start > report.period.end || (generatedDay && report.period.end > generatedDay)))
    ctx.addIssue({ code: 'custom', path: ['period'], message: 'Sampling dates must be ordered and no later than publication' });
  if (generatedDay && report.highlights.some(highlight => highlight.date > generatedDay))
    ctx.addIssue({ code: 'custom', path: ['highlights'], message: 'Representative source dates cannot postdate the report' });
});

export type SentimentReport = z.output<typeof reportSchema>;
export type SentimentLoadResult =
  | { status: 'ok'; report: SentimentReport; url: string }
  | { status: 'missing' | 'invalid' | 'error'; message: string; url: string };

export function sentimentUrl(
  base: string = import.meta.env?.BASE_URL ?? '/',
  origin: string = typeof location === 'undefined' ? 'http://localhost' : location.origin,
): string {
  const prefix = base.endsWith('/') ? base : `${base}/`;
  return new URL('../sentiment/sentiment-latest.json', new URL(prefix, origin)).href;
}

// Narrative text only. Raw numbers, nullable comparisons and source URLs are never rewritten.
const editorialTerms = /(?:[a-z][a-z0-9]*_(?:[a-z0-9]+_)*[a-z0-9]+|(?<![a-z])null(?![a-z])|缺口如實揭露|未灌水)/i;
const sentences = (value: string) => value.match(/[^。！？；\n]+[。！？；]?/gu) ?? [];
const cleanCopy = (value: string) => sentences(value).filter(s => !editorialTerms.test(s)).join('').trim();

export function containsEditorialTerms(report: SentimentReport) {
  return [report.summary, ...report.notes, ...report.highlights.map(x => x.summary),
    ...Object.values(report.markets).flatMap(m => Object.values(m).map(l => l?.basis_note))]
    .some(s => s != null && editorialTerms.test(s));
}

function readerCopy(report: SentimentReport): SentimentReport {
  if (!containsEditorialTerms(report)) return report;
  for (const market of Object.values(report.markets)) for (const layer of Object.values(market)) {
    if (layer?.basis_note) layer.basis_note = cleanCopy(layer.basis_note) || null;
  }
  return { ...report, summary: cleanCopy(report.summary ?? '') || null,
    notes: report.notes.map(cleanCopy).filter(Boolean),
    highlights: report.highlights.map(h => ({ ...h, summary: cleanCopy(h.summary) })).filter(h => h.summary) };
}

export function parseSentiment(value: unknown, url = '', strictCopy = false): SentimentLoadResult {
  const parsed = reportSchema.safeParse(value);
  return parsed.success && !(strictCopy && containsEditorialTerms(parsed.data))
    ? { status: 'ok', report: readerCopy(parsed.data), url }
    : { status: 'invalid', message: '股市情緒報告的資料格式無法辨識。', url };
}

/** No shared promise or stale fallback: a new open or retry requests the same stable file afresh. */
export async function fetchSentiment(
  url = sentimentUrl(),
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<SentimentLoadResult> {
  let response: Response;
  try {
    response = await fetcher(url, { cache: 'no-store', signal });
  } catch {
    return { status: 'error', message: '無法連線取得股市情緒報告，請稍後再試。', url };
  }
  if (response.status === 404) return { status: 'missing', message: '目前尚無已發布的股市情緒報告。', url };
  if (!response.ok) return { status: 'error', message: '股市情緒報告暫時無法取得，請稍後再試。', url };
  // GitHub Pages or a preview may answer with its HTML shell rather than JSON.
  return parseSentiment(await response.json().catch(() => null), url);
}

/** The built-in trial stands in only before a report exists; never hide deployment or network errors. */
export async function loadSentiment(
  url = sentimentUrl(),
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<SentimentLoadResult> {
  const latest = await fetchSentiment(url, fetcher, signal);
  if (latest.status !== 'missing') return latest;
  try {
    const sample = await import('./fixtures/sentiment.sample.json', { with: { type: 'json' } });
    return parseSentiment(sample.default, url);
  } catch {
    return { status: 'error', message: '股市情緒範例暫時無法載入，請稍後再試。', url };
  }
}
