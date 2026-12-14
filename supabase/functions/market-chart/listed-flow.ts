// Optional, personal research only. Never store or return the provider's raw payloads.
import { ACCOUNT_KEY_PATTERN } from "../_shared/accountKeys.ts";

const ISSUERS = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L";
const ENDPOINT = "https://api.finmindtrade.com/api/v4/data";
const FLOW = "TaiwanStockInstitutionalInvestorsBuySell";
const HOLDING = "TaiwanStockShareholding";
const DAY = 86_400_000;
const isoDay = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const validDate = (day: unknown): day is string =>
  typeof day === "string" && /^\d{4}-\d{2}-\d{2}$/.test(day) &&
  Number.isFinite(Date.parse(day)) && isoDay(Date.parse(day)) === day;
const shares = (n: unknown): n is number => typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
type Row = Record<string, unknown>;
type Failure = "quota" | "unavailable";
type Grant = { accounts: string[]; token: string };

export function listedFlowGrant(get: (name: string) => string | undefined): Grant | null {
  if (get("FINMIND_PRIVATE_FLOW_ENABLED") !== "true") return null;
  const token = get("FINMIND_PRIVATE_FLOW_TOKEN")?.trim();
  // Extra accounts are optional: the admin and the admin's own secondary account are
  // authorized by the caller. A malformed list still disables the whole feed.
  const listed = get("FINMIND_PRIVATE_FLOW_ACCOUNTS")?.trim();
  const accounts = listed ? listed.split(",").map((key) => key.trim()) : [];
  if (!token || !accounts.every((key) => ACCOUNT_KEY_PATTERN.test(key))) return null;
  return { token, accounts };
}

// Verify actual TWSE membership, not just the client suffix. A transfer from
// TPEx must not relabel pre-listing records as TWSE activity.
async function listedSince(fetcher: typeof fetch, code: string): Promise<string | null> {
  const response = await fetcher(ISSUERS, { signal: AbortSignal.timeout(5000), redirect: "error" });
  if (!response.ok) throw new Error();
  const rows = await response.json();
  if (!Array.isArray(rows) || !rows.length) throw new Error();
  const matching = rows.filter((row) => row?.["公司代號"] === code);
  if (matching.length !== 1 || Number(matching[0]["產業別"]) === 91) return null;
  const day = String(matching[0]["上市日期"]).replace(/^(\d{4})(\d{2})(\d{2})$/, "$1-$2-$3");
  if (!validDate(day)) throw new Error();
  return day;
}

async function query<T>(fetcher: typeof fetch, token: string, dataset: string, code: string,
  start: string, end: string, project: (row: Row) => T | undefined): Promise<Array<{ date: string } & T> | Failure> {
  const url = new URL(ENDPOINT);
  url.search = new URLSearchParams({ dataset, data_id: code, start_date: start, end_date: end }).toString();
  try {
    const response = await fetcher(url, {
      headers: { Authorization: "Bearer " + token }, redirect: "error", cache: "no-store",
      signal: AbortSignal.timeout(5500),
    });
    if (response.status === 402 || response.status === 429) return "quota";
    if (!response.ok) return "unavailable";
    const result = await response.json();
    if (result.status === 402 || result.status === 429) return "quota";
    if (result.status !== 200 || !Array.isArray(result.data)) return "unavailable";
    const days = new Set<string>();
    const rows = [];
    for (const row of result.data) {
      if (row.stock_id !== code || !validDate(row.date) || row.date < start || row.date > end) return "unavailable";
      const value = project(row);
      if (!value) continue;
      if (days.has(row.date)) return "unavailable";
      days.add(row.date);
      rows.push({ date: row.date as string, ...value });
    }
    return rows.sort((a, b) => a.date.localeCompare(b.date));
  } catch {
    return "unavailable";
  }
}

export async function listedFlowResponse(params: URLSearchParams, allowed: boolean, grant: Grant,
  fetcher: typeof fetch, now: number, cors: Record<string, string>) {
  const respond = (body: unknown, status = 200) => Response.json(body, { status, headers: {
    ...cors, "Cache-Control": "private, no-store", Vary: "X-Atlas-Token, Authorization, Origin",
  } });
  if (!allowed) return respond({ status: "denied" }, 403);
  const symbol = params.get("listedFlow") ?? "";
  if ([...params].length !== 1 || !/^(?!91)[1-9]\d{3}\.TW$/.test(symbol)) return respond({ status: "invalid" }, 400);
  const code = symbol.slice(0, 4);
  const end = isoDay(now + 8 * 3_600_000); // Asia/Taipei
  const earliest = isoDay(Date.parse(end) - 365 * DAY);
  try {
    const since = await listedSince(fetcher, code);
    if (!since || since > end) return respond({ status: "not_listed" }, 404);
    const start = since > earliest ? since : earliest;
    const flow = await query(fetcher, grant.token, FLOW, code, start, end, (row) => {
      if (row.name !== "Foreign_Investor") return;
      if (!shares(row.buy) || !shares(row.sell)) throw new Error();
      return { net: row.buy - row.sell };
    });
    // No retries or second dataset after a failed request, especially a free-plan limit.
    if (typeof flow === "string") return respond({ symbol, status: flow });
    if (!flow.length) return respond({ symbol, status: "empty" });
    const holdings = await query(fetcher, grant.token, HOLDING, code, start, end, (row) => {
      const count = row.ForeignInvestmentShares, pct = row.ForeignInvestmentSharesRatio;
      if (!shares(count)) return;
      return { count, pct: typeof pct === "number" && pct >= 0 && pct <= 100 ? pct : null };
    });
    return respond({ symbol, status: "ok", flow, holdings });
  } catch {
    return respond({ symbol, status: "unavailable" });
  }
}
