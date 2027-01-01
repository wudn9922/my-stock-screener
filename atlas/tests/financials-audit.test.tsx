import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { financialsAuditSchema } from "../src/report/financialsAudit";
import { parseDataStatus } from "../src/report/dataStatus";
import { FinancialsAuditSection } from "../src/ui/FinancialsAuditSection";

const at = "2026-12-22T00:35:00+00:00";
const lane = (id: string) => ({
  id, status: "ok", checkedOn: "2026-12-21", total: 10, warnings: [] as { level: string; text: string }[],
  groups: { stuck: 1, queued: 3, none: 2, complete: 4 },
  reasons: { stuck: [["已存的數字和 SEC 不一致", 1]], queued: [["季報過期，等系統補", 3]], none: [["那一期的報表沒有列這個數字", 2]] },
  stuck: [["AAPL", "已存的數字和 SEC 不一致"]],
  before: { date: "2026-12-15", queued: 8 },
});
const unchecked = { id: "tw", status: "unchecked", checkedOn: null, total: 1964, groups: null, reasons: null, stuck: [], warnings: [] };
const audit = { version: 1, checkedAt: at, unquoted: { US: 259, TW: 31 }, lanes: [lane("us"), lane("foreign"), unchecked] };
const render = (value: unknown) => renderToStaticMarkup(<FinancialsAuditSection audit={financialsAuditSchema.parse(value)} navigate={() => {}} />);

describe("financial statement audit", () => {
  it("shows the four groups, the trend and a collapsed list of stuck stocks", () => {
    const html = render(audit);
    expect(html).toContain("美國公司 10 檔");
    expect(html).toContain("<dt>排隊中，系統會補</dt><dd>3</dd>");
    expect(html).toContain("排隊 12/15 時 8 檔，現在 3 檔");
    expect(html).toContain("卡住的股票（1 檔）");
    expect(html).toContain('href="?page=financials&amp;symbol=AAPL">AAPL</a><span>已存的數字和 SEC 不一致</span>');
    expect(html).not.toContain("<details open");
    expect(html).toContain("美股 259 檔、台股 31 檔近期沒有成交或行情");
  });

  it("shows depth for quarterly foreign filers without counting them complete", () => {
    const foreign = { ...lane("foreign"), groups: { ...lane("foreign").groups, complete: 3, short: 1 },
      shortHistory: [["TSM", 6, 11]] };
    const html = render({ ...audit, lanes: [lane("us"), foreign, unchecked] });
    expect(html).toContain("歷史太短");
    expect(html).toContain("<b>TSM</b><span>6 季、11 年</span>");
    expect(financialsAuditSchema.safeParse({ ...audit, lanes: [lane("us"), { ...foreign, shortHistory: [] }, unchecked] }).success).toBe(false);
  });

  it("lists the 50 largest of a long short-history list", () => {
    const row = (_: unknown, i: number): [string, number, number] => [`S${i}`, 6, 11];
    const foreign = { ...lane("foreign"), groups: { ...lane("foreign").groups, complete: 0, short: 503 } };
    const total = foreign.groups.complete + foreign.groups.queued + foreign.groups.none + foreign.groups.stuck + 503;
    const at = (n: number) => ({ ...audit, lanes: [lane("us"), { ...foreign, total, shortHistory: Array.from({ length: n }, row) }, unchecked] });
    for (const listed of [50, 503]) {     // a report made before the limit lists all 503
      const html = render(at(listed));
      expect(html).toContain("歷史太短的季報公司（市值最大的 50 家）");
      expect(html).toContain("<b>S49</b>");
      expect(html).not.toContain("<b>S50</b>");
    }
    expect(financialsAuditSchema.safeParse(at(49)).success).toBe(false);
  });

  it("shows an unchecked market as unchecked, never as zero gaps", () => {
    const html = render({ ...audit, lanes: [unchecked, { ...unchecked, id: "us" }, { ...unchecked, id: "foreign", total: null }] });
    expect(html.match(/尚未檢查/g)).toHaveLength(3);
    expect(html).not.toContain("<dd>");
  });

  it("carries the warning level and text", () => {
    const html = render({ ...audit, lanes: [{ ...lane("us"), status: "stale", warnings: [{ level: "stale", text: "自動補件已經 5 個交易日沒有執行" }] }, lane("foreign"), unchecked] });
    expect(html).toContain('data-status-badge is-stale">補件停擺');
    expect(html).toContain("自動補件已經 5 個交易日沒有執行");
  });

  it("drops totals that do not reconcile without losing the status page", () => {
    const source = { id: "x", name: "x", market: "TW", status: "ok", reason: "正常", dataDate: null, generatedAt: null, expectedDate: null, lagTradingDays: null };
    const raw = { version: 1, generatedAt: at, workflows: [], sources: [source] };
    const parsed = (value: unknown) => {
      const result = parseDataStatus({ ...raw, financialsAudit: value });
      return result.status === "ok" ? result.data.financialsAudit : "error";
    };
    expect(parsed(audit)).toBeDefined();
    expect(parsed({ ...audit, lanes: [{ ...lane("us"), total: 11 }, lane("foreign"), unchecked] })).toBeUndefined();
    expect(parsed({ ...audit, lanes: [{ ...unchecked, checkedOn: "2026-12-21" }, lane("foreign"), unchecked] })).toBeUndefined();
    expect(parseDataStatus(raw).status).toBe("ok");
  });
});
