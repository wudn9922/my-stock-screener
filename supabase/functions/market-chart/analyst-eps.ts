// Private: EPS as analysts count it, and what they expect, for one US company. Read from Yahoo while the owner looks at the
// page. The provider's terms do not allow passing the figures on: they are never stored, logged, or sent to anyone else.
const HOST = "https://query1.finance.yahoo.com";
const SYMBOL = /^[A-Z]{1,5}(?:-[A-Z]{1,2})?$/;
const PERIODS = ["0q", "+1q", "0y", "+1y"];
const SESSION_MS = 30 * 60_000;
const PAUSE_MS = 15 * 60_000;
type Row = Record<string, any>;

const day = (value: unknown) => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : null;
const number = (value: Row | undefined) => typeof value?.raw === "number" && Number.isFinite(value.raw) ? value.raw : null;

/** Only US dollar figures, and only the fields the page shows. */
export function analystEpsOf(payload: any) {
  const result: Row | undefined = payload?.quoteSummary?.result?.[0];
  const history: Row[] = result?.earningsHistory?.history ?? [], trend: Row[] = result?.earningsTrend?.trend ?? [];
  return {
    quarters: history.flatMap((row) => {
      const end = day(row.quarter?.fmt), actual = number(row.epsActual);
      return end && actual !== null && row.currency === "USD" ? [{ end, actual, estimate: number(row.epsEstimate) }] : [];
    }),
    next: trend.flatMap((row) => {
      const end = day(row.endDate), of: Row = row.earningsEstimate ?? {}, estimate = number(of.avg);
      return end && PERIODS.includes(row.period) && estimate !== null && of.earningsCurrency === "USD"
        ? [{ period: row.period as string, end, estimate, analysts: number(of.numberOfAnalysts) }]
        : [];
    }),
  };
}

export function createAnalystEps(deps: { fetcher: typeof fetch; now: () => number; userAgent: string }) {
  let session: { cookie: string; crumb: string; until: number } | null = null;
  let pausedUntil = 0;
  const get = (url: string, cookie = "") =>
    deps.fetcher(url, {
      headers: { "User-Agent": deps.userAgent, ...(cookie ? { Cookie: cookie } : {}) },
      cache: "no-store",
      signal: AbortSignal.timeout(6000),
    });
  /** Yahoo answers this module only with a cookie and the crumb that belongs to it. */
  const signIn = async () => {
    const first = await get("https://fc.yahoo.com/");
    await first.body?.cancel();
    const cookie = first.headers.getSetCookie().map((line) => line.split(";")[0]).join("; ");
    if (!cookie) return null;
    const answer = await get(HOST + "/v1/test/getcrumb", cookie);
    if (answer.status === 429) pausedUntil = deps.now() + PAUSE_MS;
    const crumb = answer.ok ? (await answer.text()).trim() : "";
    return /^[^\s<>{}]{5,40}$/.test(crumb) ? { cookie, crumb, until: deps.now() + SESSION_MS } : null;
  };
  const read = async (symbol: string) => {
    // The second round is for a crumb that Yahoo no longer accepts. A 429 ends it at once, and pauses every request.
    for (let round = 0; round < 2 && deps.now() >= pausedUntil; round++) {
      if (!session || session.until <= deps.now()) session = await signIn();
      if (!session) return null;
      const query = new URLSearchParams({ modules: "earningsHistory,earningsTrend", crumb: session.crumb });
      const answer = await get(`${HOST}/v10/finance/quoteSummary/${symbol}?${query}`, session.cookie);
      if (answer.ok) return analystEpsOf(await answer.json());
      await answer.body?.cancel();
      if (answer.status === 404) return analystEpsOf(null);
      if (answer.status === 429) pausedUntil = deps.now() + PAUSE_MS;
      if (answer.status !== 401) return null;
      session = null;
    }
    return null;
  };
  return async (params: URLSearchParams, allowed: boolean, cors: Record<string, string>) => {
    const respond = (body: unknown, status = 200) =>
      Response.json(body, {
        status,
        headers: { ...cors, "Cache-Control": "private, no-store", Vary: "X-Atlas-Token, Authorization, Origin" },
      });
    if (!allowed) return respond({ status: "denied" }, 403);
    const symbol = params.get("analystEps") ?? "";
    if ([...params].length !== 1 || !SYMBOL.test(symbol)) return respond({ status: "invalid" }, 400);
    const data = await read(symbol).catch(() => null);
    return data ? respond({ symbol, ...data }) : respond({ status: "unavailable" }, 503);
  };
}
