import { requireDigestTrigger, runEventDigest } from './eventDigest.ts';
import { eventDigestStore, eventPreference } from './eventDigestStore.ts';
import { findStorageAccounts } from './adminAccountSearch.ts';
import { breakoutLinePreference, configuredBreakoutMonitor, notifyBreakoutLine, writeListAlertSettings } from "./breakoutLine.ts";
import { AccountIdentityError, readAccountCredential, requireAccountKey, resolveAccount, handleAccountAction, resolveLineRecipient } from "../_shared/accountIdentity.ts";
import { handleSinopac } from './sinopac.ts';
import { handleStatement } from './statement.ts';
import { handleTradeReview } from './tradeReview.ts';
import { createClient } from "@supabase/supabase-js";
import { HoldingsError, handleHoldings } from "./holdings.ts";
import { MexcError, handleMexc } from "./mexc.ts";
import { LineHandoffError, lineLoginHandoff } from "../_shared/lineLoginHandoff.ts";
import { validateWatchlist, watchlistId, watchlistVersion } from "./watchlists.ts";
import { ALERT_SETTINGS_DEFAULT, validateAlertSettings } from "./alertSettings.ts";
import { DeviceSessionError, createDeviceSession, revokeDeviceSession } from "../_shared/deviceSession.ts";
import { WebPushError, handlePushAction, handlePushNotify, requirePushServerKey, type PushDeps } from "./webPush.ts";
import { createOwnerVolume } from "./ownerVolume.ts";
import { manageFugleSelfGrant } from "../_shared/fugleSelfGrant.ts";
import { StorageAccessError, adminLineId, getStorageAccess, listStorageGrants, parseStorageUserId, requireCloudStorage, saveStorageGrant } from "../_shared/storageAccess.ts";
import { LineIdTokenError, verifyLineIdTokenWith } from "../_shared/lineIdToken.ts";

/**
 * 自選股設定頁（my-stock-backend/index.html）的讀寫入口。
 *
 * 瀏覽器只能用 publishable key，無法證明自己是哪個 LINE 使用者，所以 groups / stocks /
 * index_configs 的寫入改由這裡處理：先向 LINE 驗證 LIFF ID Token，再用 service role
 * 只操作該使用者自己的資料列。資料表本身不再開放 anon 寫入。
 *
 * POST JSON { idToken, action, ... } → { ok: true, data } 或 { ok: false, error }
 *   groups.list
 *   groups.create { name }
 *   groups.rename { id, name }
 *   groups.delete { id }
 *   stocks.list
 *   stocks.save   { id?, ticker, groupId, mas: number[], timeframeMas? }  有 id 為修改，否則新增（同代號同分組則覆蓋均線）
 *                 timeframeMas：{ "1W"?: number[], "1M"?: number[], empty?: ("1D"|"1W"|"1M")[] } 或 null，存入 stocks.timeframe_mas；
 *                 省略則保留原值（舊版前端）。日線仍只存 ma1～ma4；empty 含 "1D" 或另有週／月均線時 mas 可為 []。
 *                 groupId：tw_g1…us_g4 或 custom_<groups.id>
 *   stocks.delete { id }
 *   alerts.settings.get / alerts.settings.save { settings }  每份清單的均線／畫線通知（atlas_alert_settings）
 *   index.list                                            公開、免登入：所有人讀取大盤均線（ticker、ma1～ma4、timeframe_mas）
 *   admin.index.list                                      僅管理員（回傳目前已設定的大盤均線，含名稱）
 *   admin.index.save { ticker, name, mas: number[], timeframeMas? }  僅管理員；timeframeMas 同 stocks.save，存入
 *                 index_configs.timeframe_mas，省略則保留原值。日線仍為 1～4 條（Python 圖表／提醒讀 ma1～ma4）。
 *   device.session.create                                 以 LINE ID Token 記住這台裝置（回傳 deviceToken）
 *   device.session.revoke                                 以 deviceToken 登出這台裝置
 *   push.subscribe / push.unsubscribe / push.status / push.test   手機通知（見 webPush.ts）
 *   push.notify / push.notifyStable                       僅限 Cloud Run 提醒服務（service-role key，不用 idToken）
 *   holdings.statement.status / link / apply / skip / unlink     僅擁有者：Email 對帳單同步（見 statement.ts）
 *   holdings.review                                       僅擁有者：匿名交易統計的 AI 檢討（見 tradeReview.ts）
 *
 * 信箱登入以 Authorization: Bearer 傳送。LINE 登入仍用 idToken 或 atlasdev. 裝置 token。
 */

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": [
    "authorization",
    "x-client-info",
    "apikey",
    "content-type",
  ].join(", "),
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};

// 與原本 RLS policy 相同的管理員與可修改的大盤代號
const ADMIN_INDEX_TICKERS = new Set([
  "^TWII",
  "^TWOII",
  "^GSPC",
  "^DJI",
  "^IXIC",
  "^RUT",
  "^SOX",
  "^FCHI",
  "^FTSE",
  "^GDAXI",
  "^N225",
  "^KS11",
]);
const FIXED_GROUP_IDS = new Set([
  "tw_g1",
  "tw_g2",
  "us_g1",
  "us_g2",
  "us_g3",
  "us_g4",
]);
const ADMIN_GROUP_ID = "admin_index";
// A persistent preference, excluded from report/monitor membership by both consumers.
const FIXED_STOCK_GROUP_ID = "ungrouped";
const TICKER_PATTERN = /^[A-Z0-9.^_-]{1,30}$/;
const GROUP_NAME_MAX = 30;
const MAX_GROUPS_PER_USER = 50;
const MAX_STOCKS_PER_USER = 500;

class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

function jsonResponse(
  body: Record<string, unknown>,
  status = 200,
) {
  return new Response(
    JSON.stringify(body),
    {
      status,
      headers: {
        ...corsHeaders,
        "Content-Type": "application/json; charset=utf-8",
      },
    },
  );
}

function verifyLineIdToken(idToken: string) {
  return verifyLineIdTokenWith(idToken, { channelId: Deno.env.get("LINE_LOGIN_CHANNEL_ID"), fetcher: fetch });
}

function parseId(value: unknown) {
  const id = Number(value);

  if (!Number.isSafeInteger(id) || id <= 0) {
    throw new HttpError(400, "Invalid id");
  }

  return id;
}

function parseGroupName(value: unknown) {
  const name = String(value ?? "").trim();

  if (!name || name.length > GROUP_NAME_MAX) {
    throw new HttpError(
      400,
      `分組名稱需為 1～${GROUP_NAME_MAX} 個字`,
    );
  }

  return name;
}

function parseTicker(value: unknown) {
  const ticker = String(value ?? "").trim().toUpperCase();

  if (!TICKER_PATTERN.test(ticker)) {
    throw new HttpError(400, "股票代號格式不正確");
  }

  return ticker;
}

const PARAMETER_TIMEFRAMES = ["1D", "1W", "1M"];
type TimeframeMas = { "1W"?: number[]; "1M"?: number[]; empty?: string[]; resetDaily?: true };

/**
 * stocks.timeframe_mas：週／月均線與「刻意清空」的週期（不再顯示預設 MA20）。
 * undefined＝未傳（保留原值），null＝清除。與 Atlas stockTimeframeParameters.parseTimeframeMas 相同規則。
 */
function parseTimeframeMas(value: unknown): TimeframeMas | null | undefined {
  if (value === undefined) return undefined;
  if (value === null) return null;
  if (typeof value !== "object" || Array.isArray(value)) throw new HttpError(400, "週／月均線格式不正確");
  const record = value as Record<string, unknown>;
  if (Object.keys(record).some((key) => key !== "1W" && key !== "1M" && key !== "empty" && key !== "resetDaily")) {
    throw new HttpError(400, "週／月均線格式不正確");
  }
  const result: TimeframeMas = {};
  for (const timeframe of ["1W", "1M"] as const) {
    const periods = record[timeframe];
    if (periods === undefined) continue;
    if (!Array.isArray(periods) || periods.length > 4) throw new HttpError(400, "週／月均線需為 0～4 組");
    const numbers = periods.map(Number);
    if (numbers.some((number) => !Number.isInteger(number) || number <= 0 || number > 1000) || new Set(numbers).size !== numbers.length) {
      throw new HttpError(400, "週／月均線必須是不重複的 1～1000 正整數");
    }
    if (numbers.length) result[timeframe] = numbers;
  }
  if (record.resetDaily !== undefined && record.resetDaily !== true) throw new HttpError(400, "均線重設格式不正確");
  if (record.resetDaily === true) result.resetDaily = true;
  if (record.empty !== undefined) {
    const empty = record.empty;
    if (!Array.isArray(empty) || new Set(empty).size !== empty.length || empty.some((entry) => typeof entry !== "string" || !PARAMETER_TIMEFRAMES.includes(entry))) {
      throw new HttpError(400, "週／月均線格式不正確");
    }
    if (empty.length) result.empty = empty as string[];
  }
  return Object.keys(result).length ? result : null;
}

/** The column is added by supabase/manual/stocks_timeframe_mas.sql; older databases do not have it yet. */
function missingTimeframeColumn(error: unknown) {
  const { code, message } = (error ?? {}) as { code?: string; message?: string };
  return code === "42703" || code === "PGRST204"
    || /timeframe_mas.*(does not exist|schema cache)/i.test(String(message ?? ""));
}

/**
 * index_configs rows, with the weekly/monthly column when it exists (supabase/manual/index_configs_timeframe_mas.sql).
 * Only the listed columns are returned, so the public read never carries other index_configs fields.
 */
async function listIndexConfigs(database: ReturnType<typeof createClient>, withName: boolean) {
  const base = withName ? "ticker, name, ma1, ma2, ma3, ma4" : "ticker, ma1, ma2, ma3, ma4";
  const list = (columns: string) => database.from("index_configs").select(columns).order("ticker", { ascending: true });
  let { data, error } = await list(`${base}, timeframe_mas`);
  if (error && missingTimeframeColumn(error)) ({ data, error } = await list(base));
  if (error) throw error;
  return ((data ?? []) as Record<string, unknown>[]).map((row) => ({
    ticker: row.ticker,
    ...(withName ? { name: row.name } : {}),
    ma1: row.ma1, ma2: row.ma2, ma3: row.ma3, ma4: row.ma4,
    timeframe_mas: row.timeframe_mas ?? null,
  }));
}

/** 與設定頁 parseMovingAverages 相同：1～4 個、不重複、1～1000 的整數（allowEmpty：只有週／月或清空選擇時可為 0 個）。 */
function parseMovingAverages(value: unknown, allowEmpty = false) {
  if (!Array.isArray(value) || value.length < (allowEmpty ? 0 : 1) || value.length > 4) {
    throw new HttpError(400, "均線參數需為 1～4 組");
  }

  const mas = value.map(Number);

  if (
    mas.some((number) =>
      !Number.isInteger(number) || number <= 0 || number > 1000
    )
  ) {
    throw new HttpError(400, "均線必須是 1～1000 的正整數");
  }

  if (new Set(mas).size !== mas.length) {
    throw new HttpError(400, "均線參數不可重複");
  }

  return {
    ma1: mas[0] ?? 0,
    ma2: mas[1] ?? 0,
    ma3: mas[2] ?? 0,
    ma4: mas[3] ?? 0,
  };
}

// Kept between requests so that one stock's alerts share its licensed reads (see ownerVolume.ts).
let ownerVolume: ReturnType<typeof createOwnerVolume> | undefined;

Deno.serve(async (request: Request) => {
  if (request.method === "OPTIONS") {
    return new Response("ok", {
      headers: corsHeaders,
    });
  }

  if (request.method !== "POST") {
    return jsonResponse(
      {
        ok: false,
        error: "Method not allowed",
      },
      405,
    );
  }

  try {
    let body: Record<string, unknown>;

    try {
      body = await request.json();
    } catch {
      throw new HttpError(400, "Invalid JSON");
    }

    const action = String(
      body.action ?? "",
    ).trim();

    // Anonymous begin/poll/cancel require random one-use proofs; completion also
    // independently verifies LINE. They never read/write personal settings or grants.
    if (action.startsWith('line.login.')) {
      const url = Deno.env.get('SUPABASE_URL'), secret = Deno.env.get('SUPABASE_SERVICE_ROLE_KEY');
      if (!url || !secret) throw new LineHandoffError(503, '登入交接服務尚未就緒。');
      const database = createClient(url, secret, { auth: { persistSession: false, autoRefreshToken: false } });
      const data = await lineLoginHandoff(database, body, secret, request.headers, verifyLineIdToken);
      return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
    }

    // Phone notifications: errors stay inside this branch with their own generic messages.
    const pushResponse = (run: () => Promise<unknown>) => run().then(
      (data) => ({ status: 200, body: { ok: true, data } }),
      (error) => {
        const known = error instanceof WebPushError || error instanceof StorageAccessError || error instanceof DeviceSessionError;
        if (!known) console.error("Web push action failed", error instanceof Error ? error.name : "unknown");
        return {
          status: known ? error.status : 503,
          body: { ok: false, error: known ? error.message : "手機通知暫時無法使用，請稍後再試。", code: error instanceof WebPushError ? error.code : error instanceof StorageAccessError ? error.code : "service" },
        };
      },
    ).then((result) => new Response(JSON.stringify(result.body), { status: result.status, headers: { ...corsHeaders, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } }));
    const pushDeps = (db: PushDeps["db"]): PushDeps => ({ db, env: (name) => Deno.env.get(name), fetch: (input, init) => fetch(input, init) });

    // The scheduled digest token is deliberately not a Supabase or LINE credential.
    if (action === "push.eventDigest.run") return pushResponse(async () => {
      await requireDigestTrigger(request.headers.get("x-atlas-event-digest"), Deno.env.get("ATLAS_EVENT_DIGEST_TRIGGER_SECRET"));
      const url = Deno.env.get("SUPABASE_URL"), secret = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
      if (!url || !secret) throw new WebPushError(503, "事件通知服務尚未就緒。", "event_state");
      const database = createClient(url, secret, { auth: { persistSession: false, autoRefreshToken: false } });
      const result = await runEventDigest(eventDigestStore(database, pushDeps(database), adminLineId(Deno.env.get("ADMIN_LINE_USER_ID")))).catch((error: unknown) => {
        if (error instanceof WebPushError && error.code === "event_source") console.warn("Atlas event digest health", '{"source":"unavailable"}');
        throw error;
      });
      if (result.unavailable || result.partial || result.source === "aged" || result.agedDeliveries || result.ambiguousDeliveries)
        console.warn("Atlas event digest health", JSON.stringify({ source: result.source, unavailable: result.unavailable,
          partial: result.partial, agedDeliveries: result.agedDeliveries, ambiguousDeliveries: result.ambiguousDeliveries }));
      return result;
    });

    // Scheduled notification services authenticate with their existing service-role key.
    if (action === "push.notify" || action === "push.notifyStable" || action === "push.lineRecipient") {
      return pushResponse(async () => {
        const url = Deno.env.get("SUPABASE_URL"), secret = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
        if (!url || !secret) throw new WebPushError(503, "手機通知服務尚未就緒。");
        const database = createClient(url, secret, { auth: { persistSession: false, autoRefreshToken: false } });
        const dependencies = pushDeps(database);
        if (action === "push.lineRecipient") {
          await requirePushServerKey(request, dependencies);
          return { lineUserId: await resolveLineRecipient(database, parseStorageUserId(body.accountKey)) };
        }
        const adminId = adminLineId(Deno.env.get("ADMIN_LINE_USER_ID"));
        const lineToken = Deno.env.get("ATLAS_LINE_CHANNEL_ACCESS_TOKEN");
        const monitorOwner = Deno.env.get("ATLAS_BREAKOUT_MONITOR_OWNER");
        return handlePushNotify(request, body, dependencies,
          (accountKey) => requireCloudStorage(database, accountKey, adminId),
          lineToken ? (accountKey, message, stableEventId, sessionStartAt) =>
            configuredBreakoutMonitor(accountKey, monitorOwner)
              ? notifyBreakoutLine(database, accountKey, message, lineToken, fetch,
                stableEventId ? { stableEventId, sessionStartAt } : undefined)
              : Promise.resolve("no-target") : undefined,
          (accountKey, symbol, limitMs) => (ownerVolume ??= createOwnerVolume({ database, ownerId: adminId,
            env: (name) => Deno.env.get(name), fetch: (input, init) => fetch(input, init) }))(accountKey, symbol, limitMs));
      });
    }

    // Index MA settings are shared market configuration, not personal data: everyone (also signed-out
    // visitors) reads them without a credential, so no LINE verification or account lookup runs here.
    if (action === "index.list") {
      const url = Deno.env.get("SUPABASE_URL"), secret = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
      if (!url || !secret) throw new HttpError(503, "大盤均線設定暫時無法讀取");
      const database = createClient(url, secret, { auth: { persistSession: false, autoRefreshToken: false } });
      const data = await listIndexConfigs(database, false);
      return new Response(JSON.stringify({ ok: true, data }), {
        headers: { ...corsHeaders, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "public, max-age=60" },
      });
    }

    const credential = readAccountCredential(request.headers, body.idToken);

    if (!credential.token) {
      throw new HttpError(401, "Missing LIFF ID Token");
    }

    const supabaseUrl = Deno.env.get(
      "SUPABASE_URL",
    );

    const serviceRoleKey = Deno.env.get(
      "SUPABASE_SERVICE_ROLE_KEY",
    );

    if (!supabaseUrl || !serviceRoleKey) {
      throw new Error(
        "Supabase server configuration is missing",
      );
    }

    const supabase = createClient(
      supabaseUrl,
      serviceRoleKey,
      {
        auth: {
          persistSession: false,
          autoRefreshToken: false,
        },
      },
    );

    if (action.startsWith("account.")) {
      const data = await handleAccountAction(supabase, credential, verifyLineIdToken, action, body);
      return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
    }

    // Remembering a device proves the LINE account only; it never reads or changes a grant.
    if (action === "device.session.create") {
      if (credential.bearer) throw new HttpError(400, "請先使用 LINE 登入，再記住這台裝置。");
      const data = await createDeviceSession(supabase, credential.token, verifyLineIdToken, request.headers.get("user-agent"));
      return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" } });
    }
    if (action === "device.session.revoke") {
      const data = await revokeDeviceSession(supabase, credential.bearer ? "" : credential.token);
      return jsonResponse({ ok: true, data });
    }

    const accountKey = requireAccountKey(await resolveAccount(supabase, credential, verifyLineIdToken));

    const adminId = adminLineId(Deno.env.get("ADMIN_LINE_USER_ID"));
    // Login/access discovery is read-only. An ungranted user is never enrolled automatically.
    if (action === "access.get") {
      const data = await getStorageAccess(supabase, accountKey, adminId);
      const breakoutMonitoring = data.storageMode === "cloud"
        && configuredBreakoutMonitor(accountKey, Deno.env.get("ATLAS_BREAKOUT_MONITOR_OWNER"));
      return jsonResponse({ ok: true, data: { ...data, breakoutMonitoring } });
    }
    if (action === "admin.fugle.get" || action === "admin.fugle.save") {
      const data = await manageFugleSelfGrant(supabase, accountKey, adminId,
        Deno.env.get("FUGLE_SELF_ACCOUNT_GRANTS") === "true", action === "admin.fugle.save" ? body : undefined);
      return new Response(JSON.stringify({ ok: true, data }), {
        headers: { ...corsHeaders, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "private, no-store" },
      });
    }
    // Policy administration is independent of the owner's personal data storage mode.
    if (action === "admin.access.list") {
      const data = await listStorageGrants(supabase, accountKey, adminId);
      return jsonResponse({ ok: true, data });
    }
    if (action === "admin.access.search") {
      const data = await findStorageAccounts(supabase, accountKey, adminId, body.query);
      return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "private, no-store" } });
    }
    if (action === "admin.access.save") {
      const data = await saveStorageGrant(supabase, accountKey, adminId, body);
      return jsonResponse({ ok: true, data });
    }
    // This gate also covers legacy clients and reads of former cloud data after revocation.
    // It is intentionally checked on every request, not cached at login.
    await requireCloudStorage(supabase, accountKey, adminId);

    if (action === "push.eventDigest.status") return pushResponse(() => eventPreference(supabase, accountKey));
    if (action === "push.eventDigest.save") {
      return pushResponse(async () => {
        if (typeof body.enabled !== "boolean") throw new WebPushError(400, "無效的提醒設定。", "event_preference");
        return eventPreference(supabase, accountKey, body.enabled);
      });
    }

    if (action === "push.breakoutLine.status" || action === "push.breakoutLine.save") {
      const available = !!Deno.env.get("ATLAS_LINE_CHANNEL_ACCESS_TOKEN")
        && configuredBreakoutMonitor(accountKey, Deno.env.get("ATLAS_BREAKOUT_MONITOR_OWNER"));
      return pushResponse(() => breakoutLinePreference(supabase, accountKey, available,
        action === "push.breakoutLine.save", body));
    }

    if (action.startsWith("push.")) {
      return pushResponse(() => handlePushAction(action, accountKey, body, pushDeps(supabase)));
    }

    if (action.startsWith('holdings.sinopac.')) {
      try {
        const data = await handleSinopac(supabase, accountKey, body);
        return new Response(JSON.stringify({ok:true,data}), {headers:{...corsHeaders,'Content-Type':'application/json','Cache-Control':'no-store'}});
      } catch (error) {
        const known = error instanceof HoldingsError;
        return new Response(JSON.stringify({ok:false,error:known ? error.message : '永豐同步暫時無法使用'}), {status:known ? error.status : 503,headers:{...corsHeaders,'Content-Type':'application/json','Cache-Control':'no-store'}});
      }
    }

    if (action.startsWith('holdings.statement.')) {
      try {
        const data = await handleStatement(supabase, accountKey, adminId, body);
        return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
      } catch (error) {
        // Trades and positions never reach the generic logger.
        const known = error instanceof HoldingsError;
        return new Response(JSON.stringify({ ok: false, error: known ? error.message : '對帳單同步暫時無法使用。' }), {
          status: known ? error.status : 503, headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
        });
      }
    }

    if (action === 'holdings.review') {
      try {
        const data = await handleTradeReview(accountKey, adminId, body, (name) => Deno.env.get(name));
        return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
      } catch (error) {
        // Statistics, prompts and provider replies never reach the generic logger.
        const known = error instanceof HoldingsError;
        return new Response(JSON.stringify({ ok: false, error: known ? error.message : 'AI 檢討暫時無法使用。' }), {
          status: known ? error.status : 503, headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
        });
      }
    }

    if (action.startsWith('holdings.mexc.')) {
      try {
        const data = await handleMexc(supabase, accountKey, body, Deno.env.get('HOLDINGS_ENCRYPTION_KEY'),
          () => requireCloudStorage(supabase, accountKey, adminId));
        return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
      } catch (error) {
        // Never pass credentials, upstream signed URLs or balances to the generic logger.
        const known = error instanceof MexcError;
        return new Response(JSON.stringify({ ok: false, error: known ? error.message : 'MEXC 操作無法完成，請重新載入確認。',
          code: known ? error.code : 'service' }), { status: known ? error.status : 400,
          headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store',
            ...(known && error.retryAfter ? { 'Retry-After': String(error.retryAfter) } : {}) } });
      }
    }

    if (action.startsWith('holdings.')) {
      // Personal positions never enter generic database-error logging. POST-only,
      // no-store, normalized payloads; the RPC transaction owns limits and CAS.
      try {
        const data = await handleHoldings(supabase, accountKey, body);
        return new Response(JSON.stringify({ ok: true, data }), { headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
      } catch (error) {
        const known = error instanceof HoldingsError;
        return new Response(JSON.stringify({ ok: false, error: known ? error.message : '持股服務暫時無法使用，請稍後重試。' }), {
          status: known ? error.status : 503, headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' },
        });
      }
    }

    // 固定分組，或使用者自己的自訂分組（stocks.group_id 存成 custom_<groups.id>）
    const ownsGroup = async (groupId: string) => {
      if (FIXED_GROUP_IDS.has(groupId) || groupId === FIXED_STOCK_GROUP_ID) {
        return true;
      }

      const match = /^custom_(\d{1,18})$/.exec(groupId);

      if (!match) {
        return false;
      }

      const { data, error } = await supabase
        .from("groups")
        .select("id")
        .eq("id", Number(match[1]))
        .eq("line_user_id", accountKey)
        .maybeSingle();

      if (error) {
        throw error;
      }

      return !!data;
    };

    // Per-list 均線／畫線 notification choices; absent row = every list notifies (today's behaviour).
    if (action === "alerts.settings.get" || action === "alerts.settings.save") {
      const tableError = (error: { code?: string }) => {
        if (error.code === "42P01" || error.code === "PGRST205") throw new HttpError(503, "通知設定資料表尚未部署，請先套用 atlas_alert_settings.sql");
        throw error;
      };
      if (action === "alerts.settings.get") {
        const { data, error } = await supabase.from("atlas_alert_settings").select("settings,updated_at")
          .eq("line_user_id", accountKey).maybeSingle();
        if (error) tableError(error);
        let settings: unknown = ALERT_SETTINGS_DEFAULT;
        try { if (data?.settings) settings = validateAlertSettings(data.settings); } catch { settings = ALERT_SETTINGS_DEFAULT; }
        return jsonResponse({ ok: true, data: { settings, updated_at: data?.updated_at ?? null } });
      }
      let settings: ReturnType<typeof validateAlertSettings>;
      try { settings = validateAlertSettings(body.settings); }
      catch (error) { throw new HttpError(400, error instanceof Error ? error.message : "通知設定格式不正確"); }
      return pushResponse(() => writeListAlertSettings(supabase, accountKey, settings));
    }

    if (action.startsWith("watchlists.")) {
      const dbError = (error: { code?: string; message?: string }) => {
        if (error.code === "42P01" || error.code === "PGRST205") throw new HttpError(503, "雲端清單資料表尚未部署，請先套用 atlas_watchlists.sql");
        if (error.code === "23505") throw new HttpError(409, "雲端已有這組清單，請先載入雲端版本再同步");
        throw error;
      };
      if (action === "watchlists.list") {
        let id: string | undefined;
        try {
          id = body.id === undefined ? undefined : watchlistId(body.id);
        } catch {
          throw new HttpError(400, "清單 ID 不正確");
        }
        const metadataOnly = id !== undefined && body.metadataOnly === true;
        let query = supabase.from("atlas_watchlists")
          .select(metadataOnly ? "id,updated_at" : "id,definition,updated_at")
          .eq("line_user_id", accountKey);
        if (id !== undefined) query = query.eq("id", id);
        const { data, error } = await query.order("updated_at", { ascending: false });
        if (error) dbError(error);
        return jsonResponse({ ok: true, data: data ?? [] });
      }
      if (action === "watchlists.save") {
        let definition: ReturnType<typeof validateWatchlist>;
        let expected: string | null;
        try { definition = validateWatchlist(body.definition); expected = body.expectedUpdatedAt == null ? null : watchlistVersion(body.expectedUpdatedAt); }
        catch (error) { throw new HttpError(400, error instanceof Error ? error.message : "清單格式不正確"); }
        if (expected === null) {
          const { count, error: countError } = await supabase.from("atlas_watchlists").select("id", { count: "exact", head: true }).eq("line_user_id", accountKey);
          if (countError) dbError(countError);
          if ((count ?? 0) >= 30) throw new HttpError(400, "雲端清單最多 30 組");
          const { data, error } = await supabase.from("atlas_watchlists").insert({ id: definition.id, line_user_id: accountKey, definition }).select("id,updated_at").single();
          if (error) dbError(error);
          return jsonResponse({ ok: true, data });
        }
        const { data, error } = await supabase.from("atlas_watchlists").update({ definition })
          .eq("line_user_id", accountKey).eq("id", definition.id).eq("updated_at", expected).select("id,updated_at").maybeSingle();
        if (error) dbError(error);
        if (!data) throw new HttpError(409, "雲端清單已在其他裝置更新；本機資料未覆寫，請先載入雲端版本");
        return jsonResponse({ ok: true, data });
      }
      if (action === "watchlists.delete") {
        let id: string, expected: string;
        try { id = watchlistId(body.id); expected = watchlistVersion(body.expectedUpdatedAt); }
        catch (error) { throw new HttpError(400, error instanceof Error ? error.message : "版本不正確"); }
        const { data, error } = await supabase.from("atlas_watchlists").delete().eq("line_user_id", accountKey)
          .eq("id", id).eq("updated_at", expected).select("id");
        if (error) dbError(error);
        if (!data?.length) {
          const { data: current, error: readError } = await supabase.from("atlas_watchlists").select("id")
            .eq("line_user_id", accountKey).eq("id", id).maybeSingle();
          if (readError) dbError(readError);
          if (current) throw new HttpError(409, "雲端版本已變更，請重新載入再刪除");
          // A list already deleted on another device is successfully absent.
        }
        return jsonResponse({ ok: true, data });
      }
      throw new HttpError(400, "Unknown watchlist action");
    }

    if (action === "groups.list") {
      const { data, error } = await supabase
        .from("groups")
        .select("id, name, line_user_id, ma1, ma2, ma3, ma4")
        .eq("line_user_id", accountKey)
        .order("created_at", { ascending: true });

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true, data: data ?? [] });
    }

    if (action === "groups.create") {
      const name = parseGroupName(body.name);

      const { count, error: countError } = await supabase
        .from("groups")
        .select("id", { count: "exact", head: true })
        .eq("line_user_id", accountKey);

      if (countError) {
        throw countError;
      }

      if ((count ?? 0) >= MAX_GROUPS_PER_USER) {
        throw new HttpError(400, "分組數量已達上限");
      }

      const { data, error } = await supabase
        .from("groups")
        .insert({
          name,
          line_user_id: accountKey,
          ma1: 5,
          ma2: 10,
          ma3: 20,
          ma4: 60,
        })
        .select("id, name, line_user_id, ma1, ma2, ma3, ma4")
        .single();

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true, data });
    }

    if (action === "groups.rename") {
      const id = parseId(body.id);
      const name = parseGroupName(body.name);

      const { data, error } = await supabase
        .from("groups")
        .update({ name })
        .eq("id", id)
        .eq("line_user_id", accountKey)
        .select("id, name");

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true, data: data ?? [] });
    }

    if (action === "groups.delete") {
      const id = parseId(body.id);
      const { count, error: countError } = await supabase
        .from("stocks")
        .select("id", { count: "exact", head: true })
        .eq("line_user_id", accountKey)
        .eq("group_id", `custom_${id}`);

      if (countError) {
        throw countError;
      }

      if ((count ?? 0) > 0) {
        throw new HttpError(409, "分組內仍有股票，請先移除");
      }

      const { data, error } = await supabase
        .from("groups")
        .delete()
        .eq("id", id)
        .eq("line_user_id", accountKey)
        .select("id");

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true, data: data ?? [] });
    }

    if (action === "stocks.list") {
      const list = (columns: string) => supabase
        .from("stocks")
        .select(columns)
        .eq("line_user_id", accountKey)
        .neq("group_id", ADMIN_GROUP_ID)
        .order("ticker", { ascending: true });
      let { data, error } = await list("id, ticker, group_id, ma1, ma2, ma3, ma4, timeframe_mas");
      // Until the timeframe_mas column exists, keep serving the daily parameters.
      if (error && missingTimeframeColumn(error)) ({ data, error } = await list("id, ticker, group_id, ma1, ma2, ma3, ma4"));

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true, data: data ?? [] });
    }

    if (action === "stocks.save") {
      const ticker = parseTicker(body.ticker);
      const groupId = String(body.groupId ?? "").trim();
      const timeframeMas = parseTimeframeMas(body.timeframeMas);
      const mas = parseMovingAverages(body.mas, !!timeframeMas);
      if (timeframeMas?.resetDaily) {
        if (mas.ma1 || mas.ma2 || mas.ma3 || mas.ma4) throw new HttpError(400, "重設後不能同時儲存日線均線");
        // Deploy the MA alert consumer before allowing a reset that would otherwise fall back to group defaults.
        if (Deno.env.get("ATLAS_STOCK_MA_RESET_ENABLED") !== "1") {
          throw new HttpError(503, "均線重設尚未啟用；未變更原有均線和提醒");
        }
      }
      // Older monitor builds treat unknown groups as active. Enable only after both
      // consumers have been deployed with explicit dormant-row exclusion.
      if (groupId === FIXED_STOCK_GROUP_ID && Deno.env.get("ATLAS_FIXED_PARAMETERS_ENABLED") !== "1") {
        throw new HttpError(503, "個股固定參數尚未啟用，需先完成服務更新；目前未儲存");
      }

      if (!groupId || groupId === ADMIN_GROUP_ID || !(await ownsGroup(groupId))) {
        throw new HttpError(400, "分組不存在或沒有權限");
      }

      const baseData = {
        line_user_id: accountKey,
        ticker,
        group_id: groupId,
        ...mas,
      };
      // Omitted by older clients: the stored weekly/monthly sets stay as they are.
      let saveData: Record<string, unknown> = timeframeMas === undefined ? baseData : { ...baseData, timeframe_mas: timeframeMas };
      // Before the column exists, clearing it (null) is a no-op; real weekly/monthly data must not be dropped silently.
      const withoutMissingColumn = (error: unknown) => {
        if (!missingTimeframeColumn(error) || !("timeframe_mas" in saveData)) return false;
        if (timeframeMas !== null) throw new HttpError(503, "週／月均線欄位尚未建立，需先完成資料庫更新；目前未儲存");
        saveData = baseData;
        return true;
      };

      if (body.id !== undefined && body.id !== null && body.id !== "") {
        const id = parseId(body.id);

        const update = () => supabase
          .from("stocks")
          .update(saveData)
          .eq("id", id)
          .eq("line_user_id", accountKey)
          .neq("group_id", ADMIN_GROUP_ID)
          .select("id");
        let { data, error } = await update();
        if (error && withoutMissingColumn(error)) ({ data, error } = await update());

        if (error) {
          throw error;
        }
        if (!data?.length) throw new HttpError(404, "這筆股票參數不存在或沒有權限");
        return jsonResponse({ ok: true, data: data ?? [] });
      }

      // An existing preference remains editable even when the stock limit is reached.
      const { data: existing, error: existingError } = await supabase.from("stocks").select("id")
        .eq("line_user_id", accountKey).eq("ticker", ticker).eq("group_id", groupId).maybeSingle();
      if (existingError) throw existingError;
      const { count, error: countError } = await supabase
        .from("stocks")
        .select("id", { count: "exact", head: true })
        .eq("line_user_id", accountKey);

      if (countError) {
        throw countError;
      }

      if (!existing && (count ?? 0) >= MAX_STOCKS_PER_USER) {
        throw new HttpError(400, "自選股數量已達上限");
      }

      const upsert = () => supabase
        .from("stocks")
        .upsert(saveData, {
          onConflict: "line_user_id,ticker,group_id",
        })
        .select("id");
      let { data, error } = await upsert();
      if (error && withoutMissingColumn(error)) ({ data, error } = await upsert());

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true, data: data ?? [] });
    }

    if (action === "stocks.delete") {
      const id = parseId(body.id);

      const { data, error } = await supabase
        .from("stocks")
        .delete()
        .eq("id", id)
        .eq("line_user_id", accountKey)
        .neq("group_id", ADMIN_GROUP_ID)
        .select("id");

      if (error) {
        throw error;
      }
      if (!data?.length) throw new HttpError(404, "這筆股票參數不存在或已刪除");
      return jsonResponse({ ok: true, data: data ?? [] });
    }

    if (action === "admin.index.list") {
      if (accountKey !== adminId) {
        throw new HttpError(403, "僅管理員可查看大盤參數");
      }

      return jsonResponse({ ok: true, data: await listIndexConfigs(supabase, true) });
    }

    if (action === "admin.index.save") {
      if (accountKey !== adminId) {
        throw new HttpError(403, "僅管理員可修改大盤參數");
      }

      const ticker = String(body.ticker ?? "").trim().toUpperCase();

      if (!ADMIN_INDEX_TICKERS.has(ticker)) {
        throw new HttpError(400, "不支援的大盤代號");
      }

      const name = String(body.name ?? "").trim();

      if (!name || name.length > 50) {
        throw new HttpError(400, "大盤名稱格式不正確");
      }

      // Daily stays 1–4 MAs: Python index charts, the report and breakout alerts read ma1–ma4.
      const mas = parseMovingAverages(body.mas);
      const timeframeMas = parseTimeframeMas(body.timeframeMas);
      if (timeframeMas?.resetDaily) throw new HttpError(400, "指數不適用個股均線重設");
      if (timeframeMas?.empty?.includes("1D")) throw new HttpError(400, "指數日線至少需保留 1 條均線");

      const baseData = { ticker, name, ...mas };
      // Omitted (ParameterConsole, older clients): the stored weekly/monthly sets stay as they are.
      let saveData: Record<string, unknown> = timeframeMas === undefined ? baseData : { ...baseData, timeframe_mas: timeframeMas };
      const upsert = () => supabase.from("index_configs").upsert(saveData, { onConflict: "ticker" });
      let { error } = await upsert();
      // Before supabase/manual/index_configs_timeframe_mas.sql: daily saves still work, weekly/monthly data is not dropped silently.
      if (error && missingTimeframeColumn(error) && "timeframe_mas" in saveData) {
        if (timeframeMas !== null) throw new HttpError(503, "週／月均線欄位尚未建立，需先完成資料庫更新；目前未儲存");
        saveData = baseData;
        ({ error } = await upsert());
      }

      if (error) {
        throw error;
      }

      return jsonResponse({ ok: true });
    }

    throw new HttpError(400, "Invalid action");
  } catch (error) {
    if (error instanceof AccountIdentityError)
      return jsonResponse({ ok: false, error: error.message, code: error.code }, error.status);
    if (error instanceof LineHandoffError) return new Response(JSON.stringify({ ok: false, error: error.message }), { status: error.status, headers: { ...corsHeaders, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
    if (error instanceof StorageAccessError) {
      return jsonResponse({ ok: false, error: error.message, code: error.code }, error.status);
    }
    if (error instanceof LineIdTokenError) {
      return jsonResponse({ ok: false, error: error.legacyMessage }, error.status);
    }
    if (error instanceof DeviceSessionError) {
      return jsonResponse({ ok: false, error: error.message, code: "device_session" }, error.status);
    }
    if (error instanceof HttpError) {
      return jsonResponse(
        { ok: false, error: error.message },
        error.status,
      );
    }

    console.error("User settings operation failed", error && typeof error === "object" && "code" in error ? error.code : undefined);

    // 資料庫錯誤只回傳通用訊息，細節留在函式記錄
    if (
      error && typeof error === "object" && "code" in error &&
      (error as { code?: string }).code === "23505"
    ) {
      return jsonResponse(
        { ok: false, error: "這檔股票已經在你的自選清單中" },
        409,
      );
    }

    return jsonResponse(
      {
        ok: false,
        error: "Server error",
      },
      500,
    );
  }
});
