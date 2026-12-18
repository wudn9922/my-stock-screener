/** Official cash-index table already used by scripts/archive_tpex_index.py.
 * Does not use either the total-return index or aggregate OTC turnover. */
const URL = "https://www.tpex.org.tw/web/stock/iNdex_info/inxh/Inx_result.php";
const fields = [["日期", "Date"], ["開市", "開盤", "Open"], ["最高", "High"], ["最低", "Low"], ["收市", "收盤", "Close"]];
const dayFormat = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit" });
const raw = (value: unknown): Record<string, unknown> => typeof value === "object" && value !== null ? value as Record<string, unknown> : {};
function date(value: unknown) {
  const parts = /^(\d{2,4})[/\-](\d{1,2})[/\-](\d{1,2})$/.exec(String(value).trim());
  if (!parts) return null;
  const year = Number(parts[1]);
  const day = [year < 1911 ? year + 1911 : year, parts[2]!.padStart(2, "0"), parts[3]!.padStart(2, "0")].join("-");
  const ms = Date.parse(day + "T00:00:00Z");
  return Number.isFinite(ms) && new Date(ms).toISOString().startsWith(day) ? day : null;
}
export interface TpexIndexDailyRow {
  day: string;
  open: number;
  high: number;
  low: number;
  close: number;
}
export function parseTpexIndexDaily(payload: unknown): TpexIndexDailyRow[] {
  const data = raw(payload);
  const tables = Array.isArray(data.tables) ? data.tables :
    Array.isArray(data.aaData) && (!data.stat || data.stat === "OK" || data.stat === "ok")
      ? [{ fields: ["日期", "開市", "最高", "最低", "收市"], data: data.aaData }] : [];
  for (const item of tables) {
    const table = raw(item);
    if (/報酬|return/i.test(String(table.title ?? "")) || !Array.isArray(table.fields) || !Array.isArray(table.data)) continue;
    const columns = table.fields as unknown[];
    const positions = fields.map(names => columns.findIndex(field => names.includes(String(field).trim())));
    if (positions.includes(-1)) continue;
    const out = new Map<string, TpexIndexDailyRow>();
    for (const row of table.data) {
      if (!Array.isArray(row)) return [];
      const day = date(row[positions[0]!]);
      const [open, high, low, close] = positions.slice(1).map(i => {
        const value = String(row[i]).trim();
        return /^\d+(?:,\d{3})*(?:\.\d+)?$/.test(value) ? Number(value.replaceAll(",", "")) : NaN;
      });
      if (!day || out.has(day) || open === undefined || high === undefined || low === undefined || close === undefined ||
          ![open, high, low, close].every(value => Number.isFinite(value) && value > 0) ||
          low > Math.min(open, close) || high < Math.max(open, close)) return [];
      out.set(day, { day, open, high, low, close });
    }
    if (out.size) return [...out.values()].sort((a, b) => a.day.localeCompare(b.day));
  }
  return [];
}

const monthCache = new Map<string, { expires: number; rows: Promise<TpexIndexDailyRow[]> }>();
async function monthRows(month: string, now: number, fetcher: typeof fetch) {
  const cached = monthCache.get(month);
  if (cached && now < cached.expires) return await cached.rows;
  const [year, mm] = month.split("-");
  const params = new URLSearchParams({ l: "zh-tw", d: `${Number(year) - 1911}/${mm}`, o: "json" });
  const rows = (async () => {
    try {
      const response = await fetcher(`${URL}?${params}`, { signal: AbortSignal.timeout(2300), headers: { Accept: "application/json" } });
      if (!response.ok) return [];
      return parseTpexIndexDaily(await response.json()).filter(row => row.day.startsWith(month + "-"));
    } catch { return []; }
  })();
  monthCache.set(month, { expires: now + 120_000, rows });
  for (const key of monthCache.keys()) {
    if (monthCache.size <= 3) break;
    monthCache.delete(key);
  }
  return await rows;
}

/** Exact dated official OHLC, not a synthetic candle or live trade timestamp. */
export async function tpexIndexDaily(now: number, fetcher: typeof fetch = fetch) {
  const day = dayFormat.format(now);
  if (now < Date.parse(day + "T13:30:00+08:00") || [0, 6].includes(new Date(day + "T00:00:00Z").getUTCDay())) return null;
  const month = day.slice(0, 7);
  const rows = (await monthRows(month, now, fetcher)).filter(row => row.day <= day);
  const latest = rows.at(-1);
  if (!latest || latest.day !== day) return null;
  let previous = rows.at(-2);
  if (!previous) {
    const previousMonth = new Date(Date.parse(month + "-01T00:00:00Z") - 86_400_000).toISOString().slice(0, 7);
    previous = (await monthRows(previousMonth, now, fetcher)).at(-1);
  }
  return previous ? { atlasTpexIndexDaily: [previous, latest] } : null;
}
