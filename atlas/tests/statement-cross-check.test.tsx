import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { parseDataStatus } from "../src/report/dataStatus";
import { statementCrossCheckSchema } from "../src/report/statementCrossCheck";
import { StatementCrossCheckSection } from "../src/ui/StatementCrossCheckSection";

const at = "2026-12-23T00:35:00+00:00";
const check = (more: object = {}) => ({
  id: "tw-official", label: "台股：全年營收、淨利和公開資訊觀測站不同", compared: 1958, off: 2, alert: null,
  largest: [["5269.TW", "2025 年淨利 66.49 億，官方 54.26 億"], ["4772.TWO", "2025 年淨利 8.39 億，官方 6.20 億"]], ...more,
});
const file = (...checks: object[]) => ({ version: 1, checkedAt: at, checks });
const render = (value: unknown) => renderToStaticMarkup(<StatementCrossCheckSection result={statementCrossCheckSchema.parse(value)} navigate={() => {}} />);

describe("statement cross-check", () => {
  it("shows counts and a collapsed list without a warning on a normal day", () => {
    const html = render(file(check()));
    expect(html).toContain("2 檔不同／比對 1,958 檔");
    expect(html).toContain('href="?page=financials&amp;symbol=5269.TW">5269.TW</a><span>2025 年淨利 66.49 億，官方 54.26 億</span>');
    expect(html).not.toContain("突然變多</span>");
    expect(html).not.toContain("<details open");
  });

  it("marks a sudden rise with its start", () => {
    const html = render(file(check({ alert: { since: "2026-12-23", from: 1 } })));
    expect(html).toContain("突然變多</span>");
    expect(html).toContain("12/23 起從 1 檔增加");
  });

  it("never shows a failed or empty comparison as agreement", () => {
    expect(render({ version: 1, checkedAt: at, checks: null })).toContain("這次核對沒有做完");
    const html = render(file(check({ compared: 0, off: 0, largest: [] })));
    expect(html).toContain("沒有可以比對的資料");
    expect(html).not.toContain("0 檔不同");
  });

  it("drops counts that do not reconcile without losing the status page", () => {
    const source = { id: "x", name: "x", market: "TW", status: "ok", reason: "正常", dataDate: null, generatedAt: null, expectedDate: null, lagTradingDays: null };
    const parsed = (value?: unknown) => {
      const result = parseDataStatus({ version: 1, generatedAt: at, workflows: [], sources: [source], statementCrossCheck: value });
      return result.status === "ok" ? result.data.statementCrossCheck : "error";
    };
    expect(parsed(file(check()))).toBeDefined();
    for (const bad of [file(check({ off: 3 })), file(check({ compared: 1 })), { version: 2 }, undefined]) expect(parsed(bad)).toBeUndefined();
  });
});
