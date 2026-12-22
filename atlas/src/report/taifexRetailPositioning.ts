import { z } from 'zod';
import { reportUrl } from './loadReport';

const tradingDay = z.iso.date();
const quantity = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER);

const positionSchema = z.strictObject({
  totalOi: quantity.positive(),
  institutionalLong: quantity,
  institutionalShort: quantity,
  retailLong: quantity,
  retailShort: quantity,
  ratioPct: z.number().min(-100).max(100),
  weekChangePp: z.number().min(-200).max(200).nullable(),
  percentile1y: z.number().min(0).max(100).nullable(),
}).refine(({ totalOi, institutionalLong, institutionalShort, retailLong, retailShort, ratioPct }) => (
  totalOi - institutionalLong === retailLong &&
  totalOi - institutionalShort === retailShort &&
  // Accept exact ratios and the report's two-decimal rounding.
  Math.abs(ratioPct - (retailLong - retailShort) / totalOi * 100) <= 0.005001
), 'Position counts and percentage must reconcile');

const reportSchema = z.strictObject({
  schemaVersion: z.literal(1),
  asOf: tradingDay,
  inception: z.literal('2024-07-29'),
  history: z.array(z.strictObject({
    date: tradingDay,
    TMF: positionSchema,
    MTX: positionSchema,
  })).min(1),
}).refine(report => (
  report.asOf === report.history.at(-1)?.date &&
  report.history[0].date >= report.inception &&
  report.history.every((row, index) => index === 0 || report.history[index - 1].date < row.date)
), 'Trading dates must be unique and chronological, and the last reported day must equal asOf');

export type TaifexRetailReport = z.output<typeof reportSchema>;
export type TaifexRetailPosition = z.output<typeof positionSchema>;
export type TaifexContract = 'TMF' | 'MTX';
export type TaifexRetailLoadResult =
  | { status: 'ok'; report: TaifexRetailReport }
  | { status: 'missing' | 'invalid' | 'error'; message: string };

export function taifexRetailPositioningUrl(
  base: string = import.meta.env?.BASE_URL ?? '/',
  override: string | undefined = import.meta.env?.VITE_REPORT_URL,
  origin: string = typeof location === 'undefined' ? 'http://localhost' : location.origin,
): string {
  return new URL('taifex-retail-positioning.json', reportUrl(base, override, origin)).href;
}

export function parseTaifexRetailPositioning(value: unknown): TaifexRetailLoadResult {
  const parsed = reportSchema.safeParse(value);
  return parsed.success
    ? { status: 'ok', report: parsed.data }
    : { status: 'invalid', message: '未能核對期貨散戶資料的格式或數值。' };
}

export async function fetchTaifexRetailPositioning(
  url = taifexRetailPositioningUrl(),
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
): Promise<TaifexRetailLoadResult> {
  let response: Response;
  try {
    response = await fetcher(url, { cache: 'no-cache', signal });
  } catch {
    return { status: 'error', message: '無法連線取得期貨散戶資料，請稍後再試。' };
  }
  if (response.status === 404) return { status: 'missing', message: '期貨散戶資料尚未發布。' };
  if (!response.ok) return { status: 'error', message: '期貨散戶資料暫時無法取得，請稍後再試。' };
  return parseTaifexRetailPositioning(await response.json().catch(() => null));
}

export function taifexRetailPercentileBand(percentile: number | null): '偏高' | '正常' | '偏低' | null {
  if (percentile === null) return null;
  if (percentile >= 80) return '偏高';
  if (percentile <= 20) return '偏低';
  return '正常';
}

const DAY_MS = 86_400_000;
function hasUnobservedWeekday(from: number, to: number) {
  for (let day = from + DAY_MS; day < to; day += DAY_MS) {
    const weekday = new Date(day).getUTCDay();
    if (weekday > 0 && weekday < 6) return true;
  }
  return false;
}

type TrendPoint = { x: number; y: number };
/** Calendar-scaled x positions. Never interpolate across a weekday without an observation. */
export function taifexRetailTrend(
  history: TaifexRetailReport['history'], contract: TaifexContract, width: number, height: number,
): { segments: TrendPoint[][]; ticks: number[] } {
  const maxAbs = history.reduce((max, row) => Math.max(max, Math.abs(row[contract].ratioPct)), 0);
  const bound = [10, 20, 40, 60, 80, 100].find(n => n >= maxAbs) ?? 100;
  const ticks = [bound, bound / 2, 0, -bound / 2, -bound];
  const dates = history.map(row => Date.parse(row.date));
  const start = dates[0];
  const end = dates.at(-1);
  const segments: TrendPoint[][] = [];
  history.forEach((row, index) => {
    const timestamp = dates[index];
    if (index === 0 || hasUnobservedWeekday(dates[index - 1], timestamp)) segments.push([]);
    segments.at(-1)!.push({
      x: end === start || end === undefined ? width / 2 : (timestamp - start) / (end - start) * width,
      y: (bound - row[contract].ratioPct) / (2 * bound) * height,
    });
  });
  return { segments, ticks };
}
