// Public, unsigned, read-only market data:
// https://www.mexc.com/api-docs/spot-v3/market-data-endpoints/klinecandlestick-data
// https://www.mexc.com/api-docs/futures/market-endpoints/get-candlestick-data
export type MexcCandleRequest = { market: "spot" | "futures"; pair: string };
const MAX_DAILY_CANDLES = 180;
const DAY_SECONDS = 86_400;
const MAX_RESPONSE_BYTES = 128 * 1024;
const UPSTREAM_TIMEOUT_MS = 8_000;
const BASE_URL = "https://api.mexc.com";

export function validateMexcCandleRequest(
  params: URLSearchParams,
): MexcCandleRequest | null {
  // Exactly two keys: no alternate market-chart route or upstream overrides in the same request.
  if (Array.from(params).length !== 2) return null;
  const market = params.get("mexcMarket");
  const pair = params.get("mexcPair");
  if (!pair || pair.length < 6 || pair.length > 25) return null;
  const match = /^([A-Z0-9]{1,20})([/_])USDT$/.exec(pair);
  // Verify the entire match consumes input (JS $ can also match before a trailing line terminator).
  if (!match || match[0] !== pair || match[1] === "USDT") return null;
  if (
    (market === "spot" && match[2] === "/") ||
    (market === "futures" && match[2] === "_")
  ) {
    return { market, pair };
  }
  return null;
}

function buildMexcUrl(request: MexcCandleRequest, now: number): URL {
  if (request.market === "spot") {
    const url = new URL("/api/v3/klines", BASE_URL);
    url.searchParams.set("symbol", request.pair.replace("/", ""));
    url.searchParams.set("interval", "1d");
    url.searchParams.set("limit", String(MAX_DAILY_CANDLES));
    return url;
  }
  const url = new URL(
    "/api/v1/contract/kline/" + encodeURIComponent(request.pair),
    BASE_URL,
  );
  const end = Math.floor(now / 1_000);
  const utcToday = Math.floor(end / DAY_SECONDS) * DAY_SECONDS;
  url.searchParams.set("interval", "Day1");
  url.searchParams.set(
    "start",
    String(utcToday - (MAX_DAILY_CANDLES - 1) * DAY_SECONDS),
  );
  url.searchParams.set("end", String(end));
  return url;
}

/** Apply the size cap to the decoded response stream as well as the optional Content-Length. */
async function readBoundedJson(
  upstream: Response,
): Promise<unknown> {
  const stream = upstream.body;
  if (!stream) throw new Error("empty response body");
  if (Number(upstream.headers.get("Content-Length")) > MAX_RESPONSE_BYTES) {
    await stream.cancel();
    throw new Error("response too large");
  }
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let text = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > MAX_RESPONSE_BYTES) {
        await reader.cancel();
        throw new Error("response too large");
      }
      text += decoder.decode(value, { stream: true });
    }
  } finally {
    reader.releaseLock();
  }
  text += decoder.decode();
  return JSON.parse(text);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Keep finite decimal wire values; no objects, nested arrays, or arbitrary strings. */
function isDecimal(value: unknown): value is string | number {
  return typeof value === "number"
    ? Number.isFinite(value)
    : typeof value === "string" && value.length <= 64 &&
      /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![\s\S])/.test(value) &&
      Number.isFinite(Number(value));
}

type MexcOutcome = { ok: true; text: string } | {
  ok: false;
  status: 404 | 502;
};
const NOT_FOUND = { ok: false, status: 404 } as const;
const UNAVAILABLE = { ok: false, status: 502 } as const;

export async function fetchMexcCandles(
  request: MexcCandleRequest,
  fetcher: typeof fetch = fetch,
  now = Date.now(),
): Promise<MexcOutcome> {
  try {
    const upstream = await fetcher(buildMexcUrl(request, now), {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "omit",
      redirect: "error",
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
    // Do not take down other chart providers with MEXC's upstream rate-limit status.
    if (!upstream.ok && upstream.status !== 400 && upstream.status !== 404) {
      await upstream.body?.cancel();
      return UNAVAILABLE;
    }
    const value = await readBoundedJson(upstream);
    if (request.market === "spot") {
      // https://www.mexc.com/api-docs/spot-v3/error-code
      if (isRecord(value) && value.code === 10007) return NOT_FOUND;
      if (
        !upstream.ok || !Array.isArray(value) ||
        value.length > MAX_DAILY_CANDLES
      ) return UNAVAILABLE;
      const candles: (number | string)[][] = [];
      for (const row of value) {
        if (!Array.isArray(row) || row.length < 6) return UNAVAILABLE;
        const fields = row.slice(0, 6);
        if (!fields.every(isDecimal)) return UNAVAILABLE;
        candles.push(fields);
      }
      return candles.length
        ? { ok: true, text: JSON.stringify(candles) }
        : NOT_FOUND;
    }
    // https://www.mexc.com/api-docs/futures/error-code
    if (!isRecord(value)) return UNAVAILABLE;
    if (value.code === 1001 || value.code === 1002) return NOT_FOUND;
    if (
      !upstream.ok || value.success !== true || value.code !== 0 ||
      !isRecord(value.data)
    ) return UNAVAILABLE;
    const { time, open, high, low, close, vol } = value.data;
    if (
      !Array.isArray(time) || time.length > MAX_DAILY_CANDLES ||
      ![time, open, high, low, close, vol].every((field) =>
        Array.isArray(field) && field.length === time.length &&
        field.every(isDecimal)
      )
    ) {
      return UNAVAILABLE;
    }
    return time.length
      ? {
        ok: true,
        text: JSON.stringify({
          success: true,
          code: 0,
          data: { time, open, high, low, close, vol },
        }),
      }
      : NOT_FOUND;
  } catch {
    // Do not expose arbitrary upstream payloads, connection details, or proxy internals.
    return UNAVAILABLE;
  }
}
