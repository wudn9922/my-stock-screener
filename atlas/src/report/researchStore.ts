/** Static Pages range transport with a bounded fallback for hosts that ignore Range. */
import { z } from "zod";

const marketSchema = z.object({
  path: z.string().regex(/^(volume|institutions)\/(TW|TWO|US)\.json$/),
  records: z.record(
    z.string(),
    z.tuple([
      z.number().int().nonnegative(),
      z.number().int().positive(),
      z.number().int().nonnegative(),
    ]),
  ),
  shapes: z.record(z.string(), z.array(z.string())),
});
export const marketIndexSchema = z.object({
  generatedAt: z.string(),
  storage: z.object({
    format: z.literal("research-market-v1"),
    markets: z.record(z.string(), marketSchema),
  }),
  sources: z
    .record(
      z.string(),
      z.object({ fetchedAt: z.string().nullable().optional() }),
    )
    .optional(),
});

export function decodeResearchRecord(
  value: unknown,
  shapes: Record<string, string[]>,
  depth = 0,
): unknown {
  if (depth > 64) throw new Error("研究資料格式驗證失敗，請稍後重試。");
  if (!Array.isArray(value)) return value;
  if (value[0] === null)
    return value
      .slice(1)
      .map((v) => decodeResearchRecord(v, shapes, depth + 1));
  const keys = typeof value[0] === "string" ? shapes[value[0]] : undefined;
  if (!keys || keys.length !== value.length - 1)
    throw new Error("研究資料格式驗證失敗，請稍後重試。");
  return Object.fromEntries(
    keys.map((key, i) => [
      key,
      decodeResearchRecord(value[i + 1], shapes, depth + 1),
    ]),
  );
}

export function requireResearchResponse(response: Response) {
  if (!response.ok)
    throw new Error(
      response.status === 404
        ? "這個資料集尚未收錄，歷史覆蓋累積中。"
        : `資料來源暫時無法取得（HTTP ${response.status}）。`,
    );
}

const MAX_MARKET_BYTES = 12_000_000; // 12 MB; cap the actual decoded stream, not just the header.
const unsupportedRange = () => new Error("資料站未提供單檔股票讀取，請稍後重試。");
const rangeMismatch = () => new Error("研究資料範圍不符");

function cancelBody(response: Response) {
  // A host need not finish closing the stream before retry can proceed.
  void response.body?.cancel().catch(() => undefined);
}

function contentRangeMatches(response: Response, offset: number, end: number) {
  const header = response.headers.get("Content-Range");
  // Content-Range is not CORS-safelisted. An unexposed header must still pass
  // exact body size and requested-symbol validation below.
  if (header === null) return true;
  const range = /^bytes (\d+)-(\d+)\/(\d+)$/.exec(header);
  if (!range) return false;
  const total = Number(range[3]);
  return Number(range[1]) === offset && Number(range[2]) === end &&
    Number.isSafeInteger(total) && total > end;
}

async function readMarketSlice(
  response: Response,
  expectedLength: number,
  offset: number,
  length: number,
): Promise<Uint8Array<ArrayBuffer>> {
  const reader = response.body?.getReader();
  if (!reader) throw rangeMismatch();
  const result = new Uint8Array(length);
  let bytes = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const next = bytes + value.byteLength;
      if (next > expectedLength) throw rangeMismatch();
      const from = Math.max(bytes, offset);
      const to = Math.min(next, offset + length);
      if (from < to) result.set(value.subarray(from - bytes, to - bytes), from - offset);
      bytes = next;
    }
    if (bytes !== expectedLength) throw rangeMismatch();
    return result;
  } finally {
    void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export async function fetchMarketRecord(
  module: "volume" | "institutions",
  symbol: string,
  url: (path: string) => string,
  signal?: AbortSignal,
): Promise<unknown> {
  const market =
    module === "volume"
      ? /\.(TW|TWO)$/.test(symbol)
        ? "TW"
        : "US"
      : symbol.split(".").at(-1)!;
  // A Pages deployment between the two requests can invalidate byte offsets. Reload once.
  for (let attempt = 0; attempt < 2; attempt++) {
    const response = await fetch(url(module), { signal, cache: "no-cache" });
    requireResearchResponse(response);
    const parsed = marketIndexSchema.safeParse(await response.json());
    if (!parsed.success) throw new Error("研究資料格式驗證失敗，請稍後重試。");
    const index = parsed.data,
      spec = index.storage.markets[market];
    const range = spec?.records[symbol];
    if (!range) throw new Error("這個資料集尚未收錄，歷史覆蓋累積中。");
    if (spec.path !== `${module}/${market}.json`)
      throw new Error("研究資料格式驗證失敗，請稍後重試。");
    const [offset, length] = range;
    const end = offset + length - 1;
    if (!Number.isSafeInteger(end) || length > MAX_MARKET_BYTES) throw rangeMismatch();
    const target = url(spec.path.replace(/\.json$/, ""));
    const options: RequestInit = {
      signal,
      cache: "no-cache",
      headers: { Range: `bytes=${offset}-${end}` },
    };
    let data = await fetch(target, options);
    let fullLength: number | undefined;
    const usedFallback = data.status !== 206;
    if (data.status !== 206) {
      cancelBody(data);
      signal?.throwIfAborted();
      const versioned = new URL(target);
      versioned.searchParams.set("v", index.generatedAt);
      data = await fetch(versioned.href, options);
      if (data.status !== 206) {
        const raw = data.headers.get("Content-Length");
        const size = raw && /^\d+$/.test(raw) ? Number(raw) : NaN;
        if (data.status !== 200 || !Number.isSafeInteger(size) ||
            size <= end || size > MAX_MARKET_BYTES) {
          cancelBody(data);
          requireResearchResponse(data);
          throw unsupportedRange();
        }
        fullLength = size;
      }
    }
    try {
      if (fullLength === undefined && !contentRangeMatches(data, offset, end)) {
        cancelBody(data);
        throw rangeMismatch();
      }
      const body = await readMarketSlice(data, fullLength ?? length, fullLength === undefined ? 0 : offset, length);
      const encoded: unknown = JSON.parse(new TextDecoder().decode(body));
      const record = decodeResearchRecord(encoded, spec.shapes) as Record<
        string,
        unknown
      > | null;
      if (!record || record.symbol !== symbol)
        throw new Error("股票代號不符，已拒絕顯示其他股票資料。");
      return {
        ...record,
        generatedAt: index.generatedAt,
        fetchedAt: index.sources?.[market]?.fetchedAt ?? null,
      };
    } catch (error) {
      // One cache-bypass request maximum when the host ignores a range.
      if (usedFallback || signal?.aborted || attempt === 1) throw error;
    }
  }
  throw new Error("研究資料格式驗證失敗，請稍後重試。");
}
