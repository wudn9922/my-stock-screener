import { z } from 'zod';
import { reportUrl } from './loadReport';

const venues = { '^TWII': 'twse', '^TWOII': 'tpex' } as const;
type TurnoverSymbol = keyof typeof venues;
const ids = { twse: '11672', tpex: '17248' };
const date = z.iso.date();
const stamp = z.iso.datetime().refine(s => /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(s));
const positiveInteger = z.int().positive();
const schema = z.object({
  version: z.literal(1), symbol: z.enum(['^TWII', '^TWOII']), unit: z.literal('TWD'), shareUnit: z.literal('shares'),
  firstCheckedSession: date, asOf: date.nullable(), generatedAt: stamp,
  source: z.object({
    provider: z.string().min(1), publisher: z.string().min(1), dataset: z.string().min(1), datasetUrl: z.string(),
    license: z.literal('政府資料開放授權條款第1版'), licenseUrl: z.literal('https://data.gov.tw/license'), notice: z.string().min(1),
  }),
  rows: z.array(z.object({
    date, turnoverTwd: positiveInteger, shares: positiveInteger, officialClose: z.string().regex(/^[1-9]\d*\.\d{2}$/),
    source: z.enum(['twse', 'tpex']), fetchedAt: stamp,
  })),
  pending: z.record(date, z.enum(['source-unavailable', 'invalid-month', 'missing-official-day', 'archive-unavailable', 'close-mismatch'])),
});

/** TWD market-wide consideration, not Yahoo's bar volume, lots, or share count. */
export function parseOfficialIndexTurnover(value: unknown, symbol: TurnoverSymbol) {
  const parsed = schema.safeParse(value);
  if (!parsed.success) return null;
  const doc = parsed.data;
  const venue = venues[symbol];
  if (doc.symbol !== symbol || doc.source.datasetUrl !== 'https://data.gov.tw/dataset/' + ids[venue]
      || doc.source.provider !== (venue === 'twse' ? '臺灣證券交易所' : '證券櫃檯買賣中心')
      || doc.firstCheckedSession > doc.generatedAt.slice(0, 10)) return null;
  let last: string | null = null;
  for (const row of doc.rows) {
    if (row.source !== venue || (last !== null && row.date <= last) || row.date in doc.pending ||
        row.fetchedAt > doc.generatedAt || row.date > row.fetchedAt.slice(0, 10)) return null;
    last = row.date;
  }
  if (doc.asOf !== last || Object.keys(doc.pending).some(day => day > doc.generatedAt.slice(0, 10))) return null;
  return doc;
}

export async function loadOfficialIndexTurnover(symbol: TurnoverSymbol, signal?: AbortSignal, fetcher: typeof fetch = fetch) {
  try {
    const url = new URL('index-turnover/' + venues[symbol] + '.json', reportUrl());
    const response = await fetcher(url.href, { signal, cache: 'no-cache' });
    return response.ok ? parseOfficialIndexTurnover(await response.json(), symbol) : null;
  } catch {
    return null;
  }
}

export type OfficialIndexTurnover = NonNullable<ReturnType<typeof parseOfficialIndexTurnover>>;
