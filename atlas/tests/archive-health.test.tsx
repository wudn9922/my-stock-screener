import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { archiveHealthSchema } from "../src/report/archiveHealth";
import { parseDataStatus } from "../src/report/dataStatus";
import { ArchiveHealthSection } from "../src/ui/ArchiveHealthSection";

const at = "2026-12-04T14:00:00+00:00";
const metric = (value: number | null, threshold: number, reason: string | null = null) => ({
  value, threshold, reason, state: value === null ? "unavailable" : value > threshold ? "warning" : "ok",
});
const snapshot = {
  version: 1, market: "TW", observedAt: at,
  window: { start: "2026-11-09", through: "2026-12-04", sessions: 20 },
  metrics: {
    splitCandidates: metric(0, 3),
    badSegments: metric(2, 0),
    missingSymbols: metric(null, 20, "producer-unavailable"),
    noTradeFlatFraction: metric(0.012, 0.01),
  },
  missingIndexedFiles: null, knownVolumeRows: 1000, flatZeroRows: 12,
};
const raw = {
  version: 1, generatedAt: at, workflows: [],
  sources: [{ id: "archive-tw", name: "檔案", market: "TW", status: "ok", reason: "正常",
    dataDate: null, generatedAt: null, expectedDate: null, lagTradingDays: null }],
};

describe("archive health status", () => {
  it("parses old snapshots and carries only validated optional health", () => {
    expect(parseDataStatus(raw).status).toBe("ok");
    const withHealth = parseDataStatus({ ...raw, archiveHealth: snapshot });
    expect(withHealth.status === "ok" && withHealth.data.archiveHealth?.metrics.splitCandidates.value).toBe(0);
    const malformed = parseDataStatus({ ...raw, archiveHealth: { ...snapshot, market: "US" } });
    expect(malformed.status === "ok" && malformed.data.archiveHealth).toBeUndefined();
    expect(archiveHealthSchema.safeParse({ ...snapshot, window: { ...snapshot.window, sessions: 21 } }).success).toBe(false);
  });

  const historical = { start: "2026-07-13", through: "2026-11-06", sessions: 80, rate: .0138 };
  const withRatio = (value: number, threshold: number | null, state: string, reason: string | null,
    baseline: Omit<typeof historical, "rate"> & { rate: number | null }) => ({
    ...snapshot, metrics: { ...snapshot.metrics, noTradeFlatFraction: { value, threshold, state, reason, baseline } },
  });

  it("shows the current fraction and disjoint baseline on the same row", () => {
    const data = withRatio(.0121, .0207, "ok", null, historical);
    const parsed = parseDataStatus({ ...raw, archiveHealth: data });
    expect(parsed.status === "ok" && parsed.data.archiveHealth?.metrics.noTradeFlatFraction.value).toBe(.0121);
    const html = renderToStaticMarkup(<ArchiveHealthSection snapshot={archiveHealthSchema.parse(data)} />);
    expect(html).toContain("目前 <b>1.21%</b> / 基準 1.38%");
    expect(html).toContain("基準區間：2026-07-13 至 2026-11-06");
    const spike = withRatio(.025, .0207, "warning", null, historical);
    const warning = renderToStaticMarkup(<ArchiveHealthSection snapshot={archiveHealthSchema.parse(spike)} />);
    expect(warning).toContain("超過警示門檻 2.07%");
    expect(archiveHealthSchema.safeParse(withRatio(.025, .0207, "ok", null, historical)).success).toBe(false);
  });

  it("does not render unavailable history as zero or a warning", () => {
    const data = withRatio(.0121, null, "unavailable", "baseline-insufficient", { ...historical, rate: null });
    const html = renderToStaticMarkup(<ArchiveHealthSection snapshot={archiveHealthSchema.parse(data)} />);
    expect(html).toContain("目前 <b>1.21%</b> / 基準 無法判定");
    expect(html).toContain("已知成交量資料不足，無法建立基準");
    expect(html).not.toContain("超過警示門檻 0%");
    expect(archiveHealthSchema.safeParse(withRatio(.0121, .0207, "ok", null, { ...historical, rate: null })).success)
      .toBe(false);
    expect(archiveHealthSchema.safeParse(withRatio(.0121, .0207, "ok", null, { ...historical, through: "2026-11-10" }))
      .success).toBe(false);
  });

  it("shows value 0, explicit unavailable, ratio and thresholds without treating them as freshness", () => {
    const html = renderToStaticMarkup(<ArchiveHealthSection snapshot={archiveHealthSchema.parse(snapshot)} />);
    expect(html).toContain("疑似分割或面額變更");
    expect(html).toContain("<b>0</b>");
    expect(html).toContain("無法判定");
    expect(html).toContain("對應檢查尚未提供");
    expect(html).toContain("1.2%");
    expect(html).toContain("超過警示門檻");
    expect(html).toContain("12 根平線／1,000 根有已知成交量的日 K");
  });
});
