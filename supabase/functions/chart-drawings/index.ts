import { AccountIdentityError, readAccountCredential, requireAccountKey, resolveAccount } from "../_shared/accountIdentity.ts";
import { createClient } from "@supabase/supabase-js";
import { readBoundedPages } from "../_shared/readBoundedPages.ts";
import { DeviceSessionError } from "../_shared/deviceSession.ts";
import { StorageAccessError, adminLineId, requireCloudStorage } from "../_shared/storageAccess.ts";
import { LineIdTokenError, verifyLineIdTokenWith } from "../_shared/lineIdToken.ts";

/**
 * 圖表畫線的雲端儲存（LINE 使用者各自一份，先向 LINE 驗證 LIFF ID Token，再用 service role 存取）。
 *
 * Atlas 網站（atlas/src/cloud/）：
 *   atlas.list                              → { ok, records: [{ symbol, drawings, updatedAt }] }
 *   atlas.save { symbol, drawings, updatedAt } → { ok: true, updatedAt }
 *                                             或 { ok: false, conflict: {...} }（雲端版本不符）
 *     可另帶 baseUpdatedAt：用戶端上次同步到的雲端 updatedAt，null 表示沒看過雲端紀錄。
 *     有帶時，雲端版本與它不同就回 conflict，由用戶端合併後重存，不比較時鐘。
 *     沒帶時（舊版網站）維持原規則：以編輯時間較新者為準。
 *   每檔股票一列（timeframe = "atlas"），drawings 是 Atlas 所有週期的畫線；每次儲存 updatedAt 必定往前。
 * 舊版報告（已停用）：load / save，timeframe 1d / 1w 的水平線段。
 */

const ATLAS_TIMEFRAME = "atlas";
const ATLAS_SYMBOL_PATTERN = /^[A-Z0-9.^=_-]{1,30}$/;
const ATLAS_MAX_DRAWINGS = 300;
const ATLAS_MAX_BYTES = 300000;
const ATLAS_MAX_RECORDS = 2000;
const ATLAS_SAVE_ATTEMPTS = 3;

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
    const body = await request.json();

    const action = String(
      body.action ?? "",
    ).trim();

    const credential = readAccountCredential(request.headers, body.idToken);

    const ticker = String(
      body.ticker ?? "",
    ).trim().toUpperCase();

    const timeframe = String(
      body.timeframe ?? "",
    ).trim();

    const marketKey = String(
      body.marketKey ?? "",
    ).trim();

    if (!credential.token) {
      return jsonResponse(
        {
          ok: false,
          error: "Missing LIFF ID Token",
        },
        401,
      );
    }

    const legacyAction = action === "load" || action === "save";

    if (
      legacyAction
      && (!ticker || !/^[A-Z0-9.^_-]{1,30}$/.test(ticker))
    ) {
      return jsonResponse(
        {
          ok: false,
          error: "Invalid ticker",
        },
        400,
      );
    }

    if (legacyAction && !["1d", "1w"].includes(timeframe)) {
      return jsonResponse(
        {
          ok: false,
          error: "Invalid timeframe",
        },
        400,
      );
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

    // A remembered-device token resolves to its LINE account; the grant check below still applies.
    const accountKey = requireAccountKey(await resolveAccount(supabase, credential, verifyLineIdToken));

    // Shared with user-settings: legacy and Atlas routes cannot bypass an owner's grant.
    await requireCloudStorage(supabase, accountKey, adminLineId(Deno.env.get("ADMIN_LINE_USER_ID")));

    if (action === "atlas.list") {
      const data = await readBoundedPages<{ ticker: string; drawings: unknown; updated_at: string }>(
        ATLAS_MAX_RECORDS,
        (row) => row.ticker,
        async (after, limit) => {
          // (line_user_id, ticker, timeframe) is unique; here only ticker varies.
          let query = supabase
            .from("chart_drawings")
            .select("ticker, drawings, updated_at")
            .eq("line_user_id", accountKey)
            .eq("timeframe", ATLAS_TIMEFRAME)
            .order("ticker", { ascending: true });
          if (after !== undefined) query = query.gt("ticker", after);
          const { data, error } = await query.limit(limit);
          if (error) throw new Error("Atlas drawing list page failed");
          return data;
        },
      );

      if (data === null) {
        return jsonResponse({ ok: false, error: "雲端畫線超過 2,000 檔，未載入部分資料。", code: "ATLAS_DRAWINGS_LIMIT" }, 409);
      }

      return jsonResponse({
        ok: true,
        records: data.map((row) => ({
          symbol: row.ticker,
          drawings: row.drawings ?? [],
          updatedAt: Date.parse(row.updated_at),
        })),
      });
    }

    if (action === "atlas.save") {
      const symbol = String(body.symbol ?? "").trim();
      const drawings = body.drawings;
      const requested = Number(body.updatedAt);

      if (!ATLAS_SYMBOL_PATTERN.test(symbol)) {
        return jsonResponse({ ok: false, error: "Invalid symbol" }, 400);
      }

      if (
        !Array.isArray(drawings)
        || drawings.length > ATLAS_MAX_DRAWINGS
        || drawings.some((drawing) =>
          !drawing || typeof drawing !== "object" || Array.isArray(drawing)
          || typeof (drawing as { id?: unknown }).id !== "string"
          || (drawing as { symbol?: unknown }).symbol !== symbol
        )
      ) {
        return jsonResponse({ ok: false, error: "Invalid drawings" }, 400);
      }

      if (JSON.stringify(drawings).length > ATLAS_MAX_BYTES) {
        return jsonResponse({ ok: false, error: "Drawing data is too large" }, 400);
      }

      if (!Number.isFinite(requested) || requested <= 0) {
        return jsonResponse({ ok: false, error: "Invalid updatedAt" }, 400);
      }

      const base = body.baseUpdatedAt;
      if (base !== undefined && base !== null && (typeof base !== "number" || !Number.isFinite(base))) {
        return jsonResponse({ ok: false, error: "Invalid baseUpdatedAt" }, 400);
      }

      // 用戶端時鐘超前時不能讓未來時間永遠勝出
      const updatedAt = Math.min(requested, Date.now());

      // 讀到的版本若在寫入前被別的請求改掉，條件寫入會落空，重讀後再判斷一次
      for (let attempt = 0; attempt < ATLAS_SAVE_ATTEMPTS; attempt++) {
        const { data: existing, error: readError } = await supabase
          .from("chart_drawings")
          .select("drawings, updated_at")
          .eq("line_user_id", accountKey)
          .eq("ticker", symbol)
          .eq("timeframe", ATLAS_TIMEFRAME)
          .maybeSingle();

        if (readError) {
          throw readError;
        }

        // 版本以毫秒比較，與 atlas.list 回傳的值相同
        const stored = existing ? Date.parse(existing.updated_at) : null;

        if (stored !== null && (base === undefined ? stored > updatedAt : stored !== base)) {
          return jsonResponse({
            ok: false,
            conflict: {
              symbol,
              drawings: existing?.drawings ?? [],
              updatedAt: stored,
            },
          });
        }

        const values = {
          market_key: null,
          drawings,
          updated_at: new Date(stored === null ? updatedAt : Math.max(updatedAt, stored + 1)).toISOString(),
        };

        const { data: written, error } = existing
          ? await supabase
            .from("chart_drawings")
            .update(values)
            .eq("line_user_id", accountKey)
            .eq("ticker", symbol)
            .eq("timeframe", ATLAS_TIMEFRAME)
            // 用資料庫回傳的原字串，保留微秒精度
            .eq("updated_at", existing.updated_at)
            .select("updated_at")
          : await supabase
            .from("chart_drawings")
            .upsert(
              { line_user_id: accountKey, ticker: symbol, timeframe: ATLAS_TIMEFRAME, ...values },
              { onConflict: "line_user_id,ticker,timeframe", ignoreDuplicates: true },
            )
            .select("updated_at");

        if (error) {
          throw error;
        }

        if (written?.length) {
          return jsonResponse({ ok: true, updatedAt: Date.parse(written[0].updated_at) });
        }
      }

      throw new Error("chart_drawings row kept changing during save");
    }

    if (action === "load") {
      const { data, error } = await supabase
        .from("chart_drawings")
        .select(
          "drawings, updated_at, market_key",
        )
        .eq("line_user_id", accountKey)
        .eq("ticker", ticker)
        .eq("timeframe", timeframe)
        .maybeSingle();

      if (error) {
        throw error;
      }

      return jsonResponse({
        ok: true,
        drawings: data?.drawings ?? [],
        updatedAt: data?.updated_at ?? null,
        marketKey: data?.market_key ?? null,
      });
    }

    if (action === "save") {
      const drawings = body.drawings;

      if (!Array.isArray(drawings)) {
        return jsonResponse(
          {
            ok: false,
            error: "drawings must be an array",
          },
          400,
        );
      }

      if (drawings.length > 200) {
        return jsonResponse(
          {
            ok: false,
            error: "Too many drawings",
          },
          400,
        );
      }

      const serializedDrawings =
        JSON.stringify(drawings);

      if (serializedDrawings.length > 200000) {
        return jsonResponse(
          {
            ok: false,
            error: "Drawing data is too large",
          },
          400,
        );
      }

      const updatedAt = new Date().toISOString();

      const { error } = await supabase
        .from("chart_drawings")
        .upsert(
          {
            line_user_id: accountKey,
            ticker,
            timeframe,
            market_key: marketKey || null,
            drawings,
            updated_at: updatedAt,
          },
          {
            onConflict:
              "line_user_id,ticker,timeframe",
          },
        );

      if (error) {
        throw error;
      }

      return jsonResponse({
        ok: true,
        updatedAt,
      });
    }

    return jsonResponse(
      {
        ok: false,
        error: "Invalid action",
      },
      400,
    );
  } catch (error) {
    if (error instanceof AccountIdentityError)
      return jsonResponse({ ok: false, error: error.message, code: error.code }, error.status);
    if (error instanceof StorageAccessError) {
      return jsonResponse({ ok: false, error: error.message, code: error.code }, error.status);
    }
    if (error instanceof LineIdTokenError) {
      return jsonResponse({ ok: false, error: error.legacyMessage }, error.status);
    }
    if (error instanceof DeviceSessionError) {
      return jsonResponse({ ok: false, error: error.message, code: "device_session" }, error.status);
    }
    console.error(error);

    return jsonResponse(
      {
        ok: false,
        error: "Server error",
      },
      500,
    );
  }
});
