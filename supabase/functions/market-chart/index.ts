import { tpexIndexDaily } from "./tpex-index-daily.ts";
// market-chart: read-only Yahoo history with a Taiwan MIS overlay (GitHub Pages cannot call Yahoo
// directly because of CORS). GET ?symbol=&interval=&range=&events=1 → Yahoo's raw chart JSON.
// Optional prepost=1 (only with interval=1m or 1d; ignored elsewhere) asks Yahoo for pre/post-market bars
// (includePrePost=true) and is cached 20 s; interval=1m is accepted only that way, for one US ticker.
// GET ?quotes=AAPL,2330.TW → { results: { SYMBOL: slim chart JSON }, errors: { SYMBOL: code } }
// with the last month of daily rows per symbol (the site's once-a-minute live refresh).
// GET ?warrantQuotes=066186.TW,714060.TWO → Taiwan MIS best bids and asks.
// GET ?mexcMarket=spot&mexcPair=BTC%2FUSDT → public MEXC daily candles (also supports futures).
// GET ?analystEps=CRM → analysts' EPS and estimates of a US company, for the owner of the site only.
// Every request needs a signed-in Atlas user (X-Atlas-Token: LINE ID token or atlasdev. device token)
// and passes the per-user / site-wide usage quota in access.ts. Atlas normalizes and validates the
// payload client-side.
import { createClient } from "@supabase/supabase-js";
import { readAccountCredential, requireAccountKey, resolveAccount } from "../_shared/accountIdentity.ts";
import { verifyLineIdTokenWith } from "../_shared/lineIdToken.ts";
import { mayUseFugleAsSecondary, proveFugleSecondaryGrant } from "../_shared/fugleSelfGrant.ts";
import { adminLineId, getStorageAccess } from "../_shared/storageAccess.ts";
import {
  ATLAS_TOKEN_HEADER,
  consumeQuotaRpc,
  createMarketChartGate,
  type GateFailure,
} from "./access.ts";
import {
  buildYahooChartUrl,
  cacheControlFor,
  type ChartRequest,
  classifyUpstreamStatus,
  corsHeaders,
  fillDailyFromIntraday,
  INTRADAY_FILL_REQUEST,
  isAllowedOrigin,
  isChartPayload,
  needsIntradayFill,
  parseAllowedOrigins,
  QUOTE_CACHE_SECONDS,
  quoteChartRequest,
  slimChartPayload,
  validateChartRequest,
  validateQuotesRequest,
  validateWarrantQuotesRequest,
  YAHOO_HOSTS,
} from "./validate.ts";
import {
  inMisSession,
  misChannel,
  MIS_REFRESH_TIMEOUT_MS,
  misOnlyChart,
  overlayMis,
  TwseMisClient,
} from "./twse-mis.ts";
import { indexSymbol, createFugleIntraday, REALTIME_REQUEST_BUDGET_MS } from "./fugle.ts";
import { reconcileTwFiveMinuteVolume } from "./tw-five-minute-volume.ts";
import { listedFlowGrant, listedFlowResponse } from "./listed-flow.ts";
import { createAnalystEps } from "./analyst-eps.ts";
import { fetchMexcCandles, validateMexcCandleRequest } from "./mexc.ts";

const allowedOrigins = parseAllowedOrigins(Deno.env.get("ALLOWED_ORIGINS"));
const UPSTREAM_TIMEOUT_MS = 8000;
const USER_AGENT =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36";

const DATABASE_TIMEOUT_MS = 5000;

/** Sign-in + quota gate, or null when the server configuration is incomplete (every request → 503). */
function createGate() {
  const url = Deno.env.get("SUPABASE_URL");
  const key = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  let adminId: string;
  try {
    adminId = adminLineId(Deno.env.get("ADMIN_LINE_USER_ID"));
  } catch {
    console.error("market-chart: ADMIN_LINE_USER_ID is invalid");
    return null;
  }
  if (!url || !key) {
    console.error("market-chart: Supabase server configuration is missing");
    return null;
  }
  const database = createClient(url, key, {
    auth: { persistSession: false, autoRefreshToken: false },
    global: {
      fetch: (input, init) =>
        fetch(input, {
          ...init,
          signal: init?.signal ?? AbortSignal.timeout(DATABASE_TIMEOUT_MS),
        }),
    },
  });
  const channelId = Deno.env.get("LINE_LOGIN_CHANNEL_ID");
  const realtime = createFugleIntraday({
    ...(Deno.env.get("FUGLE_SELF_ACCOUNT_GRANTS") === "true"
      ? { authorizeSecondary: (account: string, signal: AbortSignal) => mayUseFugleAsSecondary(database, adminId, account, signal) }
      : {}),
    now: () => Date.now(), fetcher: (url, init) => fetch(url, init), key: () => Deno.env.get("FUGLE_API_KEY"),
    shared: async (args, signal) => {
      const {data,error} = await database.rpc("atlas_fugle_index_cache", args).abortSignal(signal);
      if (error) throw new Error("unavailable");
      return data;
    },
    claim: async (signal) => {
      const { data, error } = await database.rpc("atlas_claim_fugle_request", {}).abortSignal(signal);
      if (error) throw new Error("shared admission unavailable");
      return data === true;
    },
  });
  const auth = () => createMarketChartGate({
    resolveUser: async (token, bearer = false) =>
      requireAccountKey(await resolveAccount(
        database,
        { token, bearer },
        (idToken) => verifyLineIdTokenWith(idToken, { channelId }),
      )),
    getStorageMode: async (userId) =>
      (await getStorageAccess(database, userId, adminId)).storageMode,
    consumeQuota: (request) => consumeQuotaRpc(database, request),
    adminId,
  });
  // The listed-stock flow follows the same owner as Fugle: the admin, and the one secondary
  // account the admin granted to themself (only while that grant feature is switched on).
  const listedOwner = async (account: string) => {
    if (account === adminId) return true;
    if (Deno.env.get("FUGLE_SELF_ACCOUNT_GRANTS") !== "true") return false;
    try {
      return await mayUseFugleAsSecondary(database, adminId, account, AbortSignal.timeout(DATABASE_TIMEOUT_MS));
    } catch {
      return false;
    }
  };
  const volumeGrant = async (account: string) => {
    if (account === adminId) return "allowed";
    if (Deno.env.get("FUGLE_SELF_ACCOUNT_GRANTS") !== "true") return "denied";
    return proveFugleSecondaryGrant(database, adminId, account, AbortSignal.timeout(DATABASE_TIMEOUT_MS));
  };
  // Private flow re-verifies the credential on each request, never using the ordinary chart identity cache.
  return { check: auth().check, freshGate: auth, realtime, listedOwner, volumeGrant };
}
const gate = createGate();
async function mayReadListedFlow(accounts: string[], account: string): Promise<boolean> {
  return accounts.includes(account) || (await gate?.listedOwner(account)) === true;
}
const analystEps = createAnalystEps({ fetcher: (url, init) => fetch(url, init), now: () => Date.now(), userAgent: USER_AGENT });
const GATE_UNAVAILABLE: GateFailure = {
  ok: false,
  status: 503,
  body: {
    ok: false,
    code: "AUTH_UNAVAILABLE",
    error: "登入驗證服務暫時無法使用，請稍後再試。",
    retryAfterSeconds: 60,
  },
  retryAfterSeconds: 60,
};

function gateResponse(origin: string | null, failure: GateFailure): Response {
  const headers: Record<string, string> = {
    ...corsHeaders(origin, allowedOrigins),
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "private, no-store",
  };
  if (failure.retryAfterSeconds !== undefined) {
    headers["Retry-After"] = String(failure.retryAfterSeconds);
  }
  return new Response(JSON.stringify(failure.body), {
    status: failure.status,
    headers,
  });
}

function errorResponse(
  origin: string | null,
  status: number,
  code: string,
  message: string,
): Response {
  return new Response(JSON.stringify({ error: { code, message } }), {
    status,
    headers: {
      ...corsHeaders(origin, allowedOrigins),
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "private, no-store",
    },
  });
}

type Failure = ReturnType<typeof classifyUpstreamStatus>;
type ChartOutcome = { ok: true; text: string; payload: unknown } | {
  ok: false;
  failure: Failure;
};

/** One Yahoo chart request, query2 first; timeouts, 5xx and 429 retry query1. */
async function fetchChart(request: ChartRequest): Promise<ChartOutcome> {
  let failure = classifyUpstreamStatus(502);
  for (const host of YAHOO_HOSTS) {
    try {
      const upstream = await fetch(buildYahooChartUrl(host, request), {
        headers: {
          "User-Agent": USER_AGENT,
          Accept: "application/json,text/plain,*/*",
          "Accept-Language": "en-US,en;q=0.9",
        },
        signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
      });
      if (!upstream.ok) {
        failure = classifyUpstreamStatus(upstream.status);
        await upstream.body?.cancel();
        if (!failure.retryOtherHost) break;
        continue;
      }
      const text = await upstream.text();
      let payload: unknown;
      try {
        payload = JSON.parse(text);
      } catch {
        failure = classifyUpstreamStatus(502);
        continue;
      }
      if (!isChartPayload(payload)) {
        failure = classifyUpstreamStatus(404);
        break;
      }
      return { ok: true, text, payload };
    } catch {
      // Timeout or network failure: try the next Yahoo host. Details are never echoed to clients.
      failure = classifyUpstreamStatus(502);
    }
  }
  return { ok: false, failure };
}

/** Daily request whose empty recent sessions are rebuilt from 5-minute bars (see validate.ts). */
async function fetchDaily(request: ChartRequest): Promise<ChartOutcome> {
  const outcome = await fetchChart(request);
  if (
    !outcome.ok || request.interval !== "1d" ||
    !needsIntradayFill(outcome.payload)
  ) return outcome;
  const minute = await fetchChart({
    symbol: request.symbol,
    ...INTRADAY_FILL_REQUEST,
    events: false,
  });
  if (!minute.ok) return outcome;
  const { payload, filled } = fillDailyFromIntraday(
    outcome.payload,
    minute.payload,
  );
  if (!filled.length) return outcome;
  console.log(
    `market-chart ${request.symbol} ${request.range}: filled ${
      filled.join(",")
    } from 5m bars`,
  );
  return { ok: true, text: JSON.stringify(payload), payload };
}

// Recent quote rows per symbol, shared by every viewer reaching this instance.
const quoteCache = new Map<string, { at: number; payload: unknown }>();
const QUOTE_CONCURRENCY = 6;
// Yahoo does not serve this index. Keep this exception confined to the live quote
// batch; full charts use their existing history path and never get a lone MIS bar.
const MIS_ONLY_QUOTE_SYMBOL = "^TWOII";
const mis = new TwseMisClient();

async function quoteBatch(
  origin: string | null,
  value: string,
  listedFlow: boolean,
  requestedCloses: string | null,
): Promise<Response> {
  const validation = validateQuotesRequest(value);
  if (!validation.ok) {
    return errorResponse(
      origin,
      validation.status,
      validation.code,
      validation.message,
    );
  }
  const results: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  const now = Date.now();
  // One MIS batch for the Taiwan members; Yahoo history and #224 fills run unchanged in parallel.
  // Intersect with the validated batch; the option cannot add another ticker/upstream.
  const closeSymbols = new Set((requestedCloses ?? "").split(",").filter(symbol => validation.symbols.includes(symbol)));
  const taiwan = mis.get(validation.symbols, closeSymbols, MIS_REFRESH_TIMEOUT_MS);
  const otcClose = validation.symbols.includes(MIS_ONLY_QUOTE_SYMBOL) ? tpexIndexDaily(now) : null;
  const pending = validation.symbols.filter((symbol) => {
    // Filter before reading the Yahoo cache or assigning Yahoo rate-limit errors.
    // When MIS has no fresh quote, omit the symbol without an error or fake close.
    if (symbol === MIS_ONLY_QUOTE_SYMBOL) return false;
    const cached = quoteCache.get(symbol);
    if (cached && now - cached.at < QUOTE_CACHE_SECONDS * 1000) {
      results[symbol] = cached.payload;
    }
    return !(symbol in results);
  });
  let rateLimited = false;
  const worker = async () => {
    for (let symbol = pending.shift(); symbol; symbol = pending.shift()) {
      // After Yahoo rate-limits once, stop asking it for the rest of this batch.
      if (rateLimited) {
        errors[symbol] = "rate_limited";
        continue;
      }
      const outcome = await fetchDaily(quoteChartRequest(symbol));
      if (!outcome.ok) {
        errors[symbol] = outcome.failure.code;
        if (outcome.failure.code === "rate_limited") rateLimited = true;
        continue;
      }
      try {
        const payload = slimChartPayload(outcome.payload);
        quoteCache.set(symbol, { at: Date.now(), payload });
        results[symbol] = payload;
      } catch {
        errors[symbol] = "upstream_error";
      }
    }
  };
  await Promise.all(Array.from({ length: QUOTE_CONCURRENCY }, worker));
  for (const [symbol, snapshot] of await taiwan) {
    const payload = symbol in results
      ? overlayMis(results[symbol], snapshot)
      : misOnlyChart(snapshot);
    if (payload) {
      results[symbol] = payload;
      delete errors[symbol];
    }
  }
  const officialOtc = await otcClose;
  if (officialOtc) results[MIS_ONLY_QUOTE_SYMBOL] = officialOtc;
  if (quoteCache.size > 2000) quoteCache.clear();
  if (Object.keys(errors).length) {
    console.warn(
      `market-chart quotes: ${
        Object.entries(errors).map(([s, c]) => `${s}=${c}`).join(" ")
      }`,
    );
  }
  return new Response(
    JSON.stringify({ asOf: Math.floor(Date.now() / 1000), results, errors, ...(listedFlow ? { listedFlow: true } : {}) }),
    {
      status: 200,
      headers: {
        ...corsHeaders(origin, allowedOrigins),
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": listedFlow ? "private, no-store" : `private, max-age=${QUOTE_CACHE_SECONDS}`,
        Vary: "X-Atlas-Token, Authorization, Origin",
      },
    },
  );
}

Deno.serve(async (req: Request): Promise<Response> => {
  const origin = req.headers.get("Origin");
  // Browsers on other sites get a plain 403. Callers without an Origin still need a valid token below.
  if (origin && !isAllowedOrigin(origin, allowedOrigins)) {
    return errorResponse(null, 403, "origin_not_allowed", "Origin not allowed");
  }
  if (req.method === "OPTIONS") {
    return new Response(null, {
      status: 204,
      headers: corsHeaders(origin, allowedOrigins),
    });
  }
  if (req.method !== "GET") {
    return errorResponse(origin, 405, "method_not_allowed", "Use GET");
  }
  const credential = readAccountCredential(req.headers, req.headers.get(ATLAS_TOKEN_HEADER));
  const params = new URL(req.url).searchParams;
  const volumeProfile = params.has("volumeProfile");
  const indexChart = params.get("twRealtime") === "fugle-v1" &&
    indexSymbol((params.get("symbol") ?? "").trim().toUpperCase());
  const personal = params.has("listedFlow") && !volumeProfile;
  const grant = personal ? listedFlowGrant((name) => Deno.env.get(name)) : null;
  if (personal && !grant) return errorResponse(origin, 403, "denied", "此資料未開放");
  const analysts = params.has("analystEps") && !personal && !volumeProfile;
  const access = gate
    ? await (personal || volumeProfile || analysts || indexChart ? gate.freshGate() : gate).check(credential.token, credential.bearer)
    : GATE_UNAVAILABLE;
  if (!access.ok) return gateResponse(origin, access);

  if (volumeProfile && gate) {
    // Do not let unrelated listed-flow grants, chart flags or a cached identity open this feed.
    const proof = await gate.volumeGrant(access.userId);
    const cors = corsHeaders(origin, allowedOrigins);
    if (proof === "unavailable") return Response.json({ status: "unavailable" }, { status: 503, headers: {
      ...cors, "Cache-Control": "private, no-store", Vary: "X-Atlas-Token, Authorization, Origin", "Retry-After": "60",
    } });
    return gate.realtime.volumeProfile(params, proof === "allowed", cors);
  }
  if (grant) {
    const allowed = await mayReadListedFlow(grant.accounts, access.userId);
    return listedFlowResponse(params, allowed, grant, fetch, Date.now(), corsHeaders(origin, allowedOrigins));
  }
  if (analysts) {
    // The same owner as Fugle: the admin and the one account the admin granted to themself.
    const allowed = (await gate?.listedOwner(access.userId)) === true;
    return analystEps(params, allowed, corsHeaders(origin, allowedOrigins));
  }
  if (params.has("mexcMarket") || params.has("mexcPair")) {
    const request = validateMexcCandleRequest(params);
    if (!request) {
      return errorResponse(origin, 400, "mexc_invalid_request", "MEXC 交易對格式不正確。");
    }
    const outcome = await fetchMexcCandles(request, fetch, Date.now());
    if (!outcome.ok) {
      return outcome.status === 404
        ? errorResponse(origin, 404, "mexc_pair_unavailable", "MEXC 暫無此交易對的日 K 線。")
        : errorResponse(origin, 502, "mexc_unavailable", "MEXC 行情暫時無法取得。");
    }
    return new Response(outcome.text, {
      headers: {
        ...corsHeaders(origin, allowedOrigins),
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "private, max-age=60",
      },
    });
  }
  if (params.has("warrantQuotes")) {
    const validation = validateWarrantQuotesRequest(params);
    if (!validation.ok) {
      return errorResponse(
        origin,
        validation.status,
        validation.code,
        validation.message,
      );
    }
    return new Response(
      JSON.stringify(await mis.getWarrantQuotes(validation.symbols)),
      {
        status: 200,
        headers: {
          ...corsHeaders(origin, allowedOrigins),
          "Content-Type": "application/json; charset=utf-8",
          "Cache-Control": "private, no-store",
        },
      },
    );
  }
  const quotes = params.get("quotes");
  if (quotes !== null) {
    // Availability hint only: ordinary users must not probe a disabled feed or spend an extra request.
    // The data endpoint always verifies the current credential and allowlist again.
    const listedGrant = quotes.split(",").some((symbol) => symbol.endsWith(".TW"))
      ? listedFlowGrant((name) => Deno.env.get(name))
      : null;
    const offered = !!listedGrant && await mayReadListedFlow(listedGrant.accounts, access.userId);
    return quoteBatch(origin, quotes, offered, params.get("twClose"));
  }

  const validation = validateChartRequest(params);
  if (!validation.ok) {
    return errorResponse(
      origin,
      validation.status,
      validation.code,
      validation.message,
    );
  }
  const request = validation.value;
  if (indexChart && gate) {
    const allowed = await gate.volumeGrant(access.userId);
    const cors = corsHeaders(origin, allowedOrigins);
    if (allowed === "unavailable") return Response.json({status:"unavailable"}, {status:503,
      headers:{...cors,"Cache-Control":"private, no-store"}});
    return gate.realtime.indexFeed(request.symbol, request.interval, allowed === "allowed", cors, async () => {
      const source = await fetchChart(request);
      return source.ok ? source.payload : undefined;
    });
  }
  const chartDeadline = Date.now() + REALTIME_REQUEST_BUDGET_MS;
  const taiwan = request.interval === "1d"
    ? mis.get([request.symbol])
    : Promise.resolve(new Map());
  const outcome = await fetchDaily(request);
  const snapshot = (await taiwan).get(request.symbol);
  // A full-history chart request never answers with a lone MIS bar: a failed Yahoo history stays an
  // error so Atlas keeps its cached/archived history. Only the ?quotes= feed (merged) uses misOnlyChart.
  if (outcome.ok) {
    // Preserve the legacy wire shape; opt-in clients get annotations, never replacement volumes.
    const reconciled = request.interval === "5m" && params.get("twVolume") === "v1"
      ? await reconcileTwFiveMinuteVolume(outcome.payload, request.symbol, Math.floor(Date.now() / 1000), async () => {
        const daily = await fetchChart({symbol: request.symbol, interval: "1d", range: "1mo", events: false});
        return daily.ok ? daily.payload : null;
      }) : null;
    const base = reconciled ?? (snapshot ? overlayMis(outcome.payload, snapshot) : null);
    const requested = params.get("twRealtime") === "fugle-v1";
    const realtime = requested && gate ? await gate.realtime(base ?? outcome.payload, request.symbol, request.interval, access, chartDeadline) : null;
    const payload = realtime?.payload ?? base;
    return new Response(
      payload ? JSON.stringify(payload) : outcome.text,
      {
        status: 200,
        headers: {
          ...corsHeaders(origin, allowedOrigins),
          "Content-Type": "application/json; charset=utf-8",
          ...(requested ? { Vary: "X-Atlas-Token, Authorization, Origin" } : {}),
          "Cache-Control": requested ? (realtime?.live ? "private, max-age=15" : "private, no-store") :
            request.interval === "1d" && misChannel(request.symbol) &&
              inMisSession(Date.now())
              ? "private, max-age=15"
              : cacheControlFor(request.interval, request.prepost === true),
        },
      },
    );
  }
  const failure = outcome.failure;
  console.warn(
    `market-chart ${request.symbol} ${request.interval}/${request.range}: ${failure.code}`,
  );
  return errorResponse(origin, failure.status, failure.code, failure.message);
});
