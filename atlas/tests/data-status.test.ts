import { describe, expect, it } from "vitest";
import {
  dataStatusSnapshotExpiresAt,
  fetchDataStatus,
  formatWorkflowInterval,
  WORKFLOW_CADENCE_LABELS,
  WORKFLOW_DELIVERY_LABELS,
  groupDataStatus,
  parseDataStatus,
  statusSummary,
  snapshotStatusSummary,
  isOutsideKnownExtendedWindow, sourceDeadlineText,
  workflowLabel,
  workflowDeliveryEvidence,
} from "../src/report/dataStatus";

describe("data status snapshot expiry", () => {
  it("uses the 10h, 5h and overnight 9h schedule intervals, anchored at actual publication", () => {
    expect(dataStatusSnapshotExpiresAt("2026-12-16T00:42:00Z")).toBe(Date.parse("2026-12-16T10:42:00Z"));
    expect(dataStatusSnapshotExpiresAt("2026-12-16T10:42:00Z")).toBe(Date.parse("2026-12-16T15:42:00Z"));
    expect(dataStatusSnapshotExpiresAt("2026-12-15T15:42:31Z")).toBe(Date.parse("2026-12-16T00:42:31Z"));
    expect(dataStatusSnapshotExpiresAt("2026-12-16T10:34:00Z")).toBe(Date.parse("2026-12-16T20:34:00Z"));
    expect(dataStatusSnapshotExpiresAt("not an instant")).toBeNull();
  });
});

const source = (id: string, market: string, status: string) => ({
  id,
  name: id,
  market,
  status,
  dataDate: status === "missing" ? null : "2026-10-27",
  generatedAt: null,
  expectedDate: "2026-10-28",
  lagTradingDays: null,
  reason: "測試原因",
});
export const statusFixture = {
  version: 1,
  generatedAt: "2026-10-28T10:00:00Z",
  summary: { ok: 999, late: 0, stale: 0, missing: 0 },
  sources: [
    source("全市場台股", "TW", "ok"),
    source("全市場美股", "US", "late"),
    source("利率", "全球", "stale"),
    source("成長財務", "無", "missing"),
  ],
  workflows: [
    {
      file: "schedule.yml",
      name: "每日報告",
      status: "completed",
      conclusion: "failure",
      startedAt: "2026-10-28T00:00:00Z",
      updatedAt: "2026-10-28T01:00:00Z",
      url: "https://github.com/wudn9922/my-stock-screener/actions/runs/123",
    },
  ],
};
describe("data status contract", () => {
  it("keeps a verified FinMind season and tolerates legacy or malformed optional season labels", () => {
    for (const [season, expected] of [["2026Q3", "2026Q3"], [null, null], [undefined, undefined], ["2026Q5", undefined]] as const) {
      const result = parseDataStatus({
        ...statusFixture, sources: [{ ...source("tw-finmind", "TW", "ok"), dataSeason: season }],
      });
      expect(result.status).toBe("ok");
      if (result.status === "ok") expect(result.data.sources[0].dataSeason).toBe(expected);
    }
  });

  it("reconciles US stale archive counts and isolates invalid audit data", () => {
    const audit = { observedAt: statusFixture.generatedAt, count: 7, signalOnly: 1, unknownIndex: 3,
      scanSessions: 19, reasonCounts: { "us-source-revision": 5, unknown: 2 } };
    const read = (value: unknown) => {
      const result = parseDataStatus({ ...statusFixture, archiveStaleUS: value });
      if (result.status !== "ok") throw new Error("unrelated inventory must stay available");
      return result.data.archiveStaleUS;
    };
    expect(read(audit)).toEqual(audit);
    for (const patch of [{ count: 6 }, { signalOnly: 8 }, { scanSessions: 22 }, { reasonCounts: { private: 7 } }])
      expect(read({ ...audit, ...patch })).toBeNull();
    expect(read(undefined)).toBeUndefined();
    const sourceRevision = { reasonCounts: { "legacy-ohl": 3, "close-mismatch": 1, unclassified: 1 },
      cooldown: 4, due: 1, legacyEligible: 2 };
    expect(read({ ...audit, sourceRevision })?.sourceRevision).toEqual(sourceRevision);
    for (const patch of [{ due: 2 }, { legacyEligible: 4 }, { reasonCounts: { private: 5 } },
      { reasonCounts: { "close-mismatch": 4 } }, { reasonCounts: { "close-mismatch": 5, "legacy-ohl": 0 } }]) {
      const result = read({ ...audit, sourceRevision: { ...sourceRevision, ...patch } });
      expect(result?.sourceRevision).toBeUndefined();
      expect(result?.count).toBe(7);
    }
  });

  it("accepts old status JSON and distinguishes missing, unknown and unconfigured external delivery", () => {
    const old = parseDataStatus(statusFixture);
    expect(old.status).toBe("ok");
    if (old.status === "ok") expect(old.data.workflows[0].delivery).toBeUndefined();
    const delivery = {
      status: "missing",
      lastDispatchAt: "2026-10-26T17:15:00Z",
      lastReceiptSlot: "2026-10-26T16:47:00Z",
      missingSlots: ["2026-10-27T08:47:00Z"],
    };
    for (const [status, label] of [
      ["missing", "外部觸發未抵達"], ["unknown", "無法判定"], ["not_expected", "未設定外部觸發"], ["not_configured", "未設定外部觸發，或尚未收到首次觸發"],
    ] as const) {
      const value = status === "not_expected" || status === "not_configured"
        ? { status, lastDispatchAt: null, lastReceiptSlot: null, missingSlots: [] }
        : { ...delivery, status, missingSlots: status === "missing" ? delivery.missingSlots : [] };
      const parsed = parseDataStatus({
        ...statusFixture, workflows: [{ ...statusFixture.workflows[0], delivery: value }],
      });
      expect(parsed.status).toBe("ok");
      if (parsed.status === "ok") {
        expect(parsed.data.workflows[0].delivery).toEqual(value);
        expect(WORKFLOW_DELIVERY_LABELS[parsed.data.workflows[0].delivery!.status]).toBe(label);
      }
    }
  });

  it("distinguishes no observed insider dispatch, an observed dispatch, and a successful receipt", () => {
    const file = "insider-buys-us.yml";
    const empty = { status: "not_configured", lastDispatchAt: null, lastReceiptSlot: null, missingSlots: [] } as const;
    expect(workflowDeliveryEvidence({ file, delivery: { ...empty, missingSlots: [] } })).toEqual({
      badge: "未設定外部觸發，或尚未收到首次觸發", receiptPending: null,
    });
    const observed = { status: "ok", lastDispatchAt: "2026-12-16T08:13:02Z", lastReceiptSlot: null, missingSlots: [] } as const;
    expect(workflowDeliveryEvidence({ file, delivery: { ...observed, missingSlots: [] } })).toEqual({
      badge: "已收到外部觸發", receiptPending: "尚未收到成功收據",
    });
    expect(workflowDeliveryEvidence({ file, delivery: { ...observed, status: "missing", missingSlots: [] } })).toEqual({
      badge: "外部觸發未抵達", receiptPending: "尚未收到成功收據",
    });
    expect(workflowDeliveryEvidence({ file, delivery: { ...observed, lastReceiptSlot: "2026-12-16T08:13:00Z", missingSlots: [] } })).toEqual({
      badge: "外部觸發或排程已抵達", receiptPending: null,
    });
    expect(workflowDeliveryEvidence({ file: "schedule.yml", delivery: { ...observed, missingSlots: [] } })).toEqual({
      badge: "外部觸發或排程已抵達", receiptPending: null,
    });
  });

  it("labels old in-progress snapshots at their Taipei cutoff instead of claiming live status", () => {
    const base = statusFixture.workflows[0];
    const inProgress = { ...base, status: "in_progress", conclusion: null };
    const cutoff = "2026-12-15T09:36:00Z";
    expect(workflowLabel(inProgress, cutoff, Date.parse("2026-12-15T10:06:00Z"))).toBe("執行中");
    expect(workflowLabel(inProgress, cutoff, Date.parse("2026-12-15T10:20:00Z")))
      .toBe("執行中（狀態截至 17:36，可能已完成）");
    expect(workflowLabel({ ...inProgress, status: "self_check" }, cutoff, Date.parse("2026-12-15T10:20:00Z"))).toBe("本次檢查");
  });

  it("distinguishes the last successful schedule from the latest run", () => {
    const cadence = {
      cron: ["47 8 * * 0-5"], expectedIntervalMinutes: 2_880,
      lastSuccessAt: "2026-10-26T17:15:00Z", status: "late",
    };
    const run = { ...statusFixture.workflows[0], cadence };
    const parsed = parseDataStatus({ ...statusFixture, workflows: [run] });
    expect(parsed.status).toBe("ok");
    if (parsed.status !== "ok") return;
    expect(parsed.data.workflows[0].cadence).toEqual(cadence);
    expect(workflowLabel(parsed.data.workflows[0])).toBe("失敗");
    expect(WORKFLOW_CADENCE_LABELS[parsed.data.workflows[0].cadence!.status]).toBe("排程延遲");
    expect(formatWorkflowInterval(2_880)).toBe("2 天");
    expect(formatWorkflowInterval(110)).toBe("1 小時 50 分鐘");
    const invalid = parseDataStatus({
      ...statusFixture, workflows: [{ ...run, cadence: { ...cadence, expectedIntervalMinutes: -1 } }],
    });
    expect(invalid.status).toBe("ok");
    if (invalid.status === "ok") expect(invalid.data.workflows[0].cadence).toBeUndefined();
  });
  it("keeps an unsupported schedule visible without inventing an interval", () => {
    const cadence = { cron: ["0 8 * * MON"], expectedIntervalMinutes: null,
      status: "unknown", lastSuccessAt: null };
    const parsed = parseDataStatus({ ...statusFixture,
      workflows: [{ ...statusFixture.workflows[0], cadence }] });
    expect(parsed.status).toBe("ok");
    if (parsed.status === "ok") expect(parsed.data.workflows[0].cadence).toEqual(cadence);
  });
  it("counts partial independently of late, stale and complete sources", () => {
    const parsed = parseDataStatus({ ...statusFixture, sources: [source("us-insider-buys", "US", "partial"), ...statusFixture.sources] });
    expect(parsed.status).toBe("ok");
    if (parsed.status === "ok") expect(statusSummary(parsed.data.sources)).toEqual({ ok: 1, partial: 1, late: 1, stale: 1, missing: 1, retained: 0 });
  });
  it("counts retained current radar separately from stale data", () => {
    const parsed = parseDataStatus({ ...statusFixture, sources: [source("sec-radar", "US", "retained")] });
    expect(parsed.status).toBe("ok");
    if (parsed.status === "ok") {
      expect(statusSummary(parsed.data.sources)).toEqual({ ok: 0, partial: 0, late: 0, stale: 0, missing: 0, retained: 1 });
    }
  });
  it("preserves date-only refresh precision", () => {
    const parsed = parseDataStatus({
      ...statusFixture,
      sources: [{ ...statusFixture.sources[0], generatedAt: "2026-10-27" }],
    });
    expect(parsed.status).toBe("ok");
    if (parsed.status === "ok")
      expect(parsed.data.sources[0].generatedAt).toBe("2026-10-27");
  });
  it("groups in market order and computes summary from validated rows", () => {
    const parsed = parseDataStatus(statusFixture);
    expect(parsed.status).toBe("ok");
    if (parsed.status !== "ok") return;
    expect(
      groupDataStatus(parsed.data.sources).map((group) => [
        group.label,
        group.sources.length,
      ]),
    ).toEqual([
      ["台股", 1],
      ["美股", 1],
      ["全球", 1],
      ["其他", 1],
    ]);
    expect(statusSummary(parsed.data.sources)).toEqual({
      ok: 1,
      partial: 0,
      late: 1,
      stale: 1,
      missing: 1,
      retained: 0,
    });
    expect(workflowLabel(parsed.data.workflows[0])).toBe("失敗");
  });
  it("reads independent chip source dates and weekly calendar age without requiring new fields in old reports", () => {
    const chips = [
      { ...source("chips-twse", "TW", "ok"), dataDate: "2026-10-28", lagTradingDays: 0 },
      { ...source("chips-tpex", "TW", "stale"), dataDate: "2026-10-27", lagTradingDays: 1 },
      { ...source("chips-tdcc", "TW", "ok"), dataDate: "2026-10-08", expectedDate: "2026-10-08", ageCalendarDays: 8 },
    ];
    const parsed = parseDataStatus({ ...statusFixture, sources: chips });
    expect(parsed.status).toBe("ok");
    if (parsed.status !== "ok") return;
    expect(parsed.data.sources.map(row => [row.id, row.dataDate, row.status, row.generatedAt])).toEqual([
      ["chips-twse", "2026-10-28", "ok", null],
      ["chips-tpex", "2026-10-27", "stale", null],
      ["chips-tdcc", "2026-10-08", "ok", null],
    ]);
    expect(parsed.data.sources[2]).toMatchObject({ ageCalendarDays: 8, lagTradingDays: null, expectedDate: "2026-10-08" });
    expect(statusSummary(parsed.data.sources)).toEqual({ ok: 2, partial: 0, late: 0, stale: 1, missing: 0, retained: 0 });
    const legacy = parseDataStatus({ ...statusFixture, sources: [source("chips", "TW", "ok")] });
    expect(legacy.status).toBe("ok");
    if (legacy.status === "ok") {
      expect(legacy.data.sources).toHaveLength(1);
      expect(legacy.data.sources[0].ageCalendarDays).toBeUndefined();
    }
  });
  it("distinguishes observed zero, unavailable and unsafe optional holds", () => {
    const zero = { count: 0, observedAt: "2026-10-28T08:00:00Z", reasonCounts: {}, samples: [], change: null };
    const valid = {
      ...zero, count: 1, reasonCounts: { "awaiting-confirmation": 1 },
      samples: [{ symbol: "ASML", reason: "awaiting-confirmation" }],
      change: { previousCount: 0, delta: 1, previousObservedAt: "2026-10-27T08:00:00Z" },
    };
    const legacy = parseDataStatus(statusFixture);
    expect(legacy).toMatchObject({ status: "ok" });
    if (legacy.status === "ok") expect(legacy.data.heldInputs).toBeUndefined();
    for (const broken of [
      { ...valid, reasonCounts: { "private-full-url": 1 } },
      { ...valid, samples: [{ symbol: "https://secret", reason: "awaiting-confirmation" }] },
      { ...valid, change: { ...valid.change, delta: 5 } },
      { ...valid, count: 2 },
    ]) {
      const parsed = parseDataStatus({
        ...statusFixture, heldInputs: { archiveTW: zero, archiveUS: broken, financialCurrency: valid },
      });
      expect(parsed.status).toBe("ok");
      if (parsed.status === "ok") {
        expect(parsed.data.heldInputs).toEqual({ archiveTW: zero, archiveUS: null, financialCurrency: valid });
        expect(JSON.stringify(parsed.data)).not.toMatch(/private-full-url|https:\/\/secret/);
      }
    }
  });
  it("rejects malformed dates, duplicate ids, unsafe links and unknown state", () => {
    for (const patch of [
      { status: "good" },
      { dataDate: "2026-02-30" },
      { lagTradingDays: -1 },
      { ageCalendarDays: -1 },
    ]) {
      expect(
        parseDataStatus({
          ...statusFixture,
          sources: [{ ...statusFixture.sources[0], ...patch }],
        }).status,
      ).toBe("error");
    }
    expect(
      parseDataStatus({
        ...statusFixture,
        sources: [statusFixture.sources[0], statusFixture.sources[0]],
      }).status,
    ).toBe("error");
    expect(
      parseDataStatus({
        ...statusFixture,
        workflows: [
          { ...statusFixture.workflows[0], url: "javascript:alert(1)" },
        ],
      }).status,
    ).toBe("error");
  });
  it("only reads the small status file and reports HTTP, malformed JSON and network errors", async () => {
    const paths: string[] = [];
    expect(
      (
        await fetchDataStatus(undefined, async (input) => {
          paths.push(String(input));
          return new Response(JSON.stringify(statusFixture));
        })
      ).status,
    ).toBe("ok");
    expect(paths).toHaveLength(1);
    expect(paths[0]).toMatch(/\/report\/data-status\.json$/);
    for (const fetcher of [
      async () => new Response("", { status: 404 }),
      async () => new Response("<html>"),
      async () => {
        throw new Error("offline");
      },
    ]) {
      expect((await fetchDataStatus(undefined, fetcher)).status).toBe("error");
    }
  });
});


it("only reports recognized current artifact outcomes without weakening the snapshot contract", () => {
  const receipt = {
    status: "kept", checkedAt: "2026-10-29T00:00:00Z",
    artifactGeneratedAt: "2026-10-28T00:00:00Z", reason: "invalid-input",
  };
  const kept = parseDataStatus({ ...statusFixture, artifactOutcomes: { stockDigest: { ...receipt, raw: "internal" } } });
  expect(kept.status === "ok" && kept.data.artifactOutcomes?.stockDigest).toEqual(receipt);
  for (const override of [{ reason: "internal" }, { status: "refused" }, { status: "updated" }, { artifactGeneratedAt: null }]) {
    const invalid = parseDataStatus({ ...statusFixture, artifactOutcomes: { stockDigest: { ...receipt, ...override } } });
    expect(invalid.status === "ok" && invalid.data.artifactOutcomes?.stockDigest).toBeNull();
  }
  const missing = parseDataStatus(statusFixture);
  expect(missing.status === "ok" && missing.data.artifactOutcomes).toBeUndefined();
});

it("labels a missed Saturday publication separately from a manual preview",()=>{
 const parsed=parseDataStatus({...statusFixture,generatedAt:"2026-12-20T04:00:00Z",workflows:[{...statusFixture.workflows[0],file:"schedule-us-saturday.yml",status:"late",conclusion:null}]});
 expect(parsed.status==="ok"&&workflowLabel(parsed.data.workflows[0])).toBe("上週六未交付");
});

it('does not count last week’s success as the current Saturday slot',()=>{
 const parsed=parseDataStatus({...statusFixture,generatedAt:'2026-12-27T04:00:00Z',workflows:[{...statusFixture.workflows[0],file:'schedule-us-saturday.yml',startedAt:'2026-12-19T09:00:00Z',conclusion:'success'}]});
 expect(parsed.status==='ok'&&workflowLabel(parsed.data.workflows[0])).toBe('上週六未交付');
});

it('ignores a saved missed Saturday slot that predated the workflow', () => {
  const parsed = parseDataStatus({ ...statusFixture, generatedAt: '2026-12-13T04:00:00Z',
    workflows: [{ ...statusFixture.workflows[0], file: 'schedule-us-saturday.yml',
      status: 'late', conclusion: null, reason: '2026-12-12 08:47 UTC 時段逾期／未執行（預覽不算交付）' }] });
  expect(parsed.status === 'ok' && parsed.data.workflows[0].status).toBe('not_due');
  expect(parsed.status === 'ok' && statusSummary([], parsed.data.workflows).late).toBe(0);
});


it.each(["ok", "stale", "retained", "missing", "late"] as const)(
  "includes %s extended quotes in the Taipei daytime summary unless only delayed",
  status => {
    const generatedAt = "2026-12-16T14:00:00+08:00"; // 01:00 New York
    const extended = { ...source("extended-quotes", "US", status), lagTradingDays: status === "stale" ? 3 : null };
    const parsed = parseDataStatus({ ...statusFixture, generatedAt, sources: [statusFixture.sources[0], extended] });
    if (parsed.status !== "ok") throw new Error("invalid snapshot");
    const calendar = { sessionForDate: () => ({
      open: Date.parse("2026-12-16T14:30:00Z") / 1000,
      close: Date.parse("2026-12-16T21:00:00Z") / 1000, earlyClose: false,
    }) };
    const { counts, inactive } = snapshotStatusSummary(parsed.data, calendar);
    expect(inactive?.id).toBe(status === "late" ? "extended-quotes" : undefined);
    expect(counts[status]).toBe(status === "late" ? 0 : status === "ok" ? 2 : 1);
  },
);

it("does not treat US normal hours or a known holiday as expected extended-hour activity", () => {
  const ms = (timestamp: string) => Date.parse(timestamp);
  const cal = { sessionForDate: (_market: 'TW' | 'US', day: string) => {
    if (day === "2026-12-16") return { open: ms("2026-12-16T14:30:00Z") / 1000,
      close: ms("2026-12-16T21:00:00Z") / 1000, earlyClose: false };
    if (day === "2026-12-24") return { open: ms("2026-12-24T14:30:00Z") / 1000,
      close: ms("2026-12-24T18:00:00Z") / 1000, earlyClose: true };
    return day === "2026-12-25" ? null : undefined;
  } };
  expect(isOutsideKnownExtendedWindow(ms("2026-12-16T15:42:00Z"), cal)).toBe(true); // 23:42 Taipei
  expect(isOutsideKnownExtendedWindow(ms("2026-12-16T13:30:00Z"), cal)).toBe(false);
  expect(isOutsideKnownExtendedWindow(ms("2026-12-16T22:03:00Z"), cal)).toBe(false);
  expect(isOutsideKnownExtendedWindow(ms("2026-12-24T21:59:00Z"), cal)).toBe(false);
  expect(isOutsideKnownExtendedWindow(ms("2026-12-24T22:00:00Z"), cal)).toBe(true);
  expect(isOutsideKnownExtendedWindow(ms("2026-12-25T17:00:00Z"), cal)).toBe(true);
  expect(isOutsideKnownExtendedWindow(ms("2026-12-28T17:00:00Z"), cal)).toBe(false);
});

it("labels the scheduled minimum separately when the producer already has newer prices", () => {
  const row = { dataDate: "2026-12-18", expectedDate: "2026-12-17", lagTradingDays: 0 };
  expect(sourceDeadlineText(row)).toBe("依排程至少應有 2026-12-17 · 已有更新資料");
  expect(sourceDeadlineText({ ...row, dataDate: "2026-12-16", lagTradingDays: 1 })).toBe("應更新至 2026-12-17 · 落後 1 個交易日");
});
