import { z } from "zod";
import { reportUrl } from "./loadReport";
import { archiveHealthSchema } from "./archiveHealth";
import { financialsAuditSchema } from "./financialsAudit";
import { statementCrossCheckSchema } from "./statementCrossCheck";
import { extendedWindowAt, type SessionCalendar } from "../market-data/extendedMarketHours";
import { getMarketProfile, sessionDate } from "../market-data/MarketProfile";

// Expected UTC slots in data-status.yml (08:35 / 18:35 / 23:35 Taipei).
const STATUS_SLOT_MINUTES = [35, 10 * 60 + 35, 15 * 60 + 35] as const;
const UTC_DAY_MS = 86_400_000;

/**
 * A snapshot keeps its freshness for one scheduled interval, not a fixed 15 hours.
 * Anchor the interval to the actual snapshot time so event-driven or queued
 * publications just before/after a scheduled slot do not become stale immediately.
 */
export function dataStatusSnapshotExpiresAt(generatedAt: string): number | null {
  const snapshot = Date.parse(generatedAt);
  if (!Number.isFinite(snapshot)) return null;
  const utcDay = Math.floor(snapshot / UTC_DAY_MS) * UTC_DAY_MS;
  const slots = [-1, 0, 1].flatMap(offset =>
    STATUS_SLOT_MINUTES.map(minutes => utcDay + offset * UTC_DAY_MS + minutes * 60_000));
  const preceding = slots.filter(slot => slot <= snapshot).at(-1);
  const following = slots.find(slot => slot > snapshot);
  return preceding === undefined || following === undefined ? null : snapshot + following - preceding;
}

/** Out-of-session is a presentation state, never evidence that a timed quote is fresh. */
export function isOutsideKnownExtendedWindow(now: number, calendar: SessionCalendar): boolean {
  if (!Number.isFinite(now)) return false;
  const time = now / 1000;
  const day = sessionDate(time, getMarketProfile('^GSPC'));
  return calendar.sessionForDate('US', day) !== undefined && extendedWindowAt(time, calendar) === null;
}

export const DATA_STATUS_LABELS = {
  ok: "正常",
  partial: "部分缺漏",
  late: "延遲",
  stale: "過期",
  retained: "更新失敗、資料仍有效",
  missing: "缺少",
} as const;
export const STATUS_MARKETS = ["TW", "US", "全球", "無"] as const;
export const STATUS_MARKET_LABELS = {
  TW: "台股",
  US: "美股",
  全球: "全球",
  無: "其他",
} as const;
const date = z
  .string()
  .regex(/^\d{4}-\d{2}-\d{2}$/)
  .refine((value) => {
    const parsed = new Date(`${value}T00:00:00Z`);
    return (
      Number.isFinite(parsed.getTime()) &&
      parsed.toISOString().slice(0, 10) === value
    );
  });
const timestamp = z
  .string()
  .refine(
    (value) =>
      /^\d{4}-\d{2}-\d{2}T/.test(value) && Number.isFinite(Date.parse(value)),
  );
export const HOLD_REASON_LABELS = {
  "us-source-revision": "美股來源修正比對未通過",
  "verification-required": "需要進一步驗證",
  "archive-unusable": "封存交易日不可用",
  "insufficient-budget": "本輪時間不足",
  "history-unavailable": "無法取得日 K 歷史",
  "incomplete-history": "日 K 歷史不完整",
  "inconsistent-history": "來源或封存證據不一致",
  "awaiting-confirmation": "等待第二次有效觀測",
  "invalid-currency": "幣別代碼待確認",
  "insufficient-history": "財報歷史覆蓋不足",
  "stale-history": "財報期間落後",
  "conflicting-currency": "同期間仍有原幣別證據",
} as const;
const holdReason = z.enum(Object.keys(HOLD_REASON_LABELS) as (keyof typeof HOLD_REASON_LABELS)[]);
const holdCount = z.number().int().nonnegative().max(1_000_000);
const heldInput = z.object({
  observedAt: timestamp,
  count: holdCount,
  reasonCounts: z.partialRecord(holdReason, holdCount),
  samples: z.array(z.object({
    symbol: z.string().regex(/^(?:[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,6})?|[0-9]{4,6}[A-Z]?\.(?:TW|TWO))$/),
    reason: holdReason,
  })).max(5),
  change: z.object({
    previousObservedAt: timestamp,
    previousCount: holdCount,
    delta: z.number().int(),
  }).nullable(),
}).refine(({ observedAt, count, reasonCounts, samples, change }) =>
  Object.values(reasonCounts).every(n => n > 0) &&
  Object.values(reasonCounts).reduce((total, n) => total + n, 0) === count &&
  samples.length === Math.min(count, 5) &&
  new Set(samples.map(sample => sample.symbol)).size === samples.length &&
  samples.every(sample => (reasonCounts[sample.reason] ?? 0) >= samples.filter(s => s.reason === sample.reason).length) &&
  (change === null || (change.delta === count - change.previousCount &&
    Date.parse(change.previousObservedAt) < Date.parse(observedAt))),
);
export const STALE_US_LABELS = {
  ...HOLD_REASON_LABELS,
  "nonpositive-or-nonfinite-price": "曾拒收非正或缺漏價格",
  "nonpositive-or-nonfinite-price; alpaca:no-bar": "曾拒收價格且備援無資料",
  "archive-adjustment-blocked": "封存調整待核對",
  unknown: "尚無足夠紀錄判斷",
} as const;
export const SOURCE_REVISION_LABELS = {
  "legacy-ohl": "舊規則：開高低差異",
  "close-mismatch": "收盤價比對未通過",
  "invalid-row": "來源或封存資料列無效",
  "history-gap": "歷史交易日不完整",
  "split-evidence": "拆併股比例或生效日待核對",
  "source-evidence": "來源證據不足",
  unclassified: "尚無細分紀錄",
} as const;
const sourceRevision = z.object({
  reasonCounts: z.partialRecord(z.enum(Object.keys(SOURCE_REVISION_LABELS) as (keyof typeof SOURCE_REVISION_LABELS)[]), holdCount),
  cooldown: holdCount, due: holdCount, legacyEligible: holdCount,
});
const staleUS = z.object({
  observedAt: timestamp, count: holdCount, signalOnly: holdCount, unknownIndex: holdCount,
  scanSessions: holdCount.max(21),
  reasonCounts: z.partialRecord(z.enum(Object.keys(STALE_US_LABELS) as (keyof typeof STALE_US_LABELS)[]), holdCount),
  sourceRevision: sourceRevision.optional().catch(undefined),
}).refine(({ count, signalOnly, reasonCounts }) =>
  signalOnly <= count && Object.values(reasonCounts).every(n => n > 0) &&
  Object.values(reasonCounts).reduce((total, n) => total + n, 0) === count,
).transform(audit => {
  const detail = audit.sourceRevision;
  const total = audit.reasonCounts["us-source-revision"] ?? 0;
  if (!detail) return audit;
  const counts = Object.values(detail.reasonCounts);
  return counts.every(n => n > 0) && counts.reduce((sum, n) => sum + n, 0) === total
    && detail.cooldown + detail.due <= total && detail.legacyEligible <= detail.cooldown
    && detail.legacyEligible <= (detail.reasonCounts["legacy-ohl"] ?? 0)
    ? audit : { ...audit, sourceRevision: undefined };
});
const optionalHeldInput = heldInput.nullable().optional().catch(null);
const knownCadence = z.object({
  cron: z.array(z.string().regex(/^[0-9*,/ -]+$/).max(60)).min(1).max(12),
  expectedIntervalMinutes: z.number().int().positive().max(580_000),
  lastSuccessAt: timestamp.nullable(),
  status: z.enum(["ok", "late", "missing", "unknown", "not_due"]),
});
const workflowCadence = z.union([knownCadence, knownCadence.extend({
  cron: z.array(z.string().min(1).max(60)).min(1).max(12),
  expectedIntervalMinutes: z.null(),
  status: z.literal("unknown"),
})]).optional().catch(undefined);

const workflowDelivery = z.object({
  status: z.enum(["ok", "missing", "unknown", "not_expected", "not_configured"]),
  lastDispatchAt: timestamp.nullable(),
  lastReceiptSlot: timestamp.nullable(),
  missingSlots: z.array(timestamp).max(12),
}).optional().catch(undefined);

export const WORKFLOW_DELIVERY_LABELS = {
  ok: "外部觸發或排程已抵達",
  missing: "外部觸發未抵達",
  unknown: "無法判定",
  not_expected: "未設定外部觸發",
  not_configured: "未設定外部觸發，或尚未收到首次觸發",
} as const;

export const WORKFLOW_CADENCE_LABELS = {
  ok: "排程正常",
  late: "排程延遲",
  missing: "缺少成功執行",
  not_due: "尚未到首次排程",
  unknown: "無法確認排程",
} as const;

export function formatWorkflowInterval(minutes: number) {
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const remainder = minutes % 60;
  return [days && `${days} 天`, hours && `${hours} 小時`, remainder && `${remainder} 分鐘`]
    .filter(Boolean).join(" ");
}

const digestOutcome = z.object({
  status: z.enum(["updated", "unchanged", "kept", "refused"]),
  checkedAt: timestamp,
  artifactGeneratedAt: timestamp.nullable(),
  reason: z.enum(["invalid-input", "write-failed"]).nullable(),
}).refine(({ status, checkedAt, artifactGeneratedAt, reason }) =>
  (status === "refused"
    ? artifactGeneratedAt === null
    : artifactGeneratedAt !== null && Date.parse(artifactGeneratedAt) <= Date.parse(checkedAt)) &&
  ((status === "kept" || status === "refused") === (reason !== null)),
);

const schema = z.object({
  version: z.literal(1),
  generatedAt: timestamp,
  archiveHealth: archiveHealthSchema.optional().catch(undefined),
  financialsAudit: financialsAuditSchema.optional().catch(undefined),
  statementCrossCheck: statementCrossCheckSchema.optional().catch(undefined),
  archiveStaleUS: staleUS.nullish().catch(null),
  artifactOutcomes: z.object({ stockDigest: digestOutcome.nullable().catch(null) }).optional().catch(undefined),
  sources: z
    .array(
      z.object({
        id: z.string().min(1),
        name: z.string().min(1),
        market: z.enum(STATUS_MARKETS),
        dataDate: date.nullable(),
        dataSeason: z.string().regex(/^\d{4}Q[1-4]$/).nullable().optional().catch(undefined),
        generatedAt: z.union([timestamp, date]).nullable(),
        expectedDate: date.nullable(),
        lagTradingDays: z.number().int().nonnegative().nullable(),
        // TDCC weekly data uses calendar age, never a trading-day lag.
        ageCalendarDays: z.number().int().nonnegative().nullable().optional(),
        status: z.enum(["ok", "partial", "late", "stale", "missing", "retained"]),
        reason: z.string(),
        counts: z
          .object({
            stale: z.number().nonnegative().nullable().optional(),
            missing: z.number().nonnegative().nullable().optional(),
          })
          .optional(),
      }),
    )
    .min(1)
    .max(200),
  workflows: z
    .array(
      z.object({
        file: z.string(),
        name: z.string(),
        status: z.string(),
        conclusion: z.string().nullable(),
        startedAt: timestamp.nullable(),
        updatedAt: timestamp.nullable(),
        url: z
          .string()
          .refine((value) =>
            /^https:\/\/github\.com\/wudn9922\/my-stock-screener\/actions\/(?:runs\/\d+|workflows\/[a-z0-9-]+\.yml)$/.test(
              value,
            ),
          ),
        reason: z.string().optional(),
        cadence: workflowCadence,
        delivery: workflowDelivery,
      }),
    )
    .max(30),
  heldInputs: z.object({
    archiveTW: optionalHeldInput,
    archiveUS: optionalHeldInput,
    financialCurrency: optionalHeldInput,
  }).optional().catch(undefined),
});
export type DataStatus = z.infer<typeof schema>;
export type DataSourceStatus = DataStatus["sources"][number];
/** A dispatch was observed independently of a successful publication receipt. */
export function workflowDeliveryEvidence(run: Pick<DataStatus["workflows"][number], "file" | "delivery">) {
  if (!run.delivery) return null;
  const { status, lastDispatchAt, lastReceiptSlot } = run.delivery;
  const insider = run.file === "insider-buys-us.yml";
  return {
    badge: insider && status === "ok" && !lastReceiptSlot
      ? (lastDispatchAt ? "已收到外部觸發" : "無法判定")
      : WORKFLOW_DELIVERY_LABELS[status],
    receiptPending: insider && lastDispatchAt && !lastReceiptSlot ? "尚未收到成功收據" : null,
  };
}

export type DataStatusResult =
  { status: "ok"; data: DataStatus } | { status: "error"; message: string };

export function parseDataStatus(value: unknown): DataStatusResult {
  const parsed = schema.safeParse(value);
  if (
    !parsed.success ||
    new Set(parsed.data.sources.map((source) => source.id)).size !==
      parsed.data.sources.length
  )
    return {
      status: "error",
      message: "資料狀態檔格式不正確，請稍後重新載入。",
    };
  // A previous successful publication can remain the latest run after a missed week.
  const snapshot = new Date(parsed.data.generatedAt);
  const slot = new Date(snapshot);
  slot.setUTCHours(8,47,0,0); // 16:47 Asia/Taipei
  slot.setUTCDate(slot.getUTCDate() - (slot.getUTCDay()+1)%7);
  if (slot > snapshot) slot.setUTCDate(slot.getUTCDate()-7);
  // #741 reached main on 12/12 at 16:38:17 UTC, after that day's
  // slot. Never reconstruct a missed delivery from a pre-launch snapshot.
  if (slot < new Date('2026-12-19T08:47:00Z')) {
    for (const run of parsed.data.workflows) {
      if (run.file === "schedule-us-saturday.yml" && run.status === "late") {
        run.status = "not_due";
        run.reason = "尚未到首次排程（12/19）";
      }
    }
    return { status: "ok", data: parsed.data };
  }
  for (const run of parsed.data.workflows) {
    if (run.file !== "schedule-us-saturday.yml" || run.status !== "completed" || run.conclusion !== "success") continue;
    const published = run.delivery?.lastReceiptSlot ?? run.startedAt;
    if (published && Date.parse(published) < slot.getTime()-180000) {
      run.status = "late";
      run.conclusion = null;
    }
  }
  return { status: "ok", data: parsed.data };
}
/** A source newer than the minimum required date is not contradictory. */
export function sourceDeadlineText(source: Pick<DataSourceStatus, 'dataDate' | 'expectedDate' | 'lagTradingDays'>) {
  if (source.dataDate && source.expectedDate && source.dataDate > source.expectedDate)
    return `依排程至少應有 ${source.expectedDate} · 已有更新資料`;
  return `應更新至 ${source.expectedDate ?? '無法判定'} · 落後 ${source.lagTradingDays ?? '未知'} 個交易日`;
}

export function statusSummary(sources: readonly DataSourceStatus[], workflows: DataStatus["workflows"] = []) {
  const counts = { ok: 0, partial: 0, late: 0, stale: 0, missing: 0, retained: 0 };
  sources.forEach((source) => counts[source.status]++);
  counts.late += workflows.filter(run => run.status === "late" || missedSaturday(run)).length;
  return counts;
}

/** Only a delay can be explained by the snapshot being taken outside extended hours. */
export function snapshotStatusSummary(
  { generatedAt, sources, workflows }: Pick<DataStatus, "generatedAt" | "sources" | "workflows">,
  calendar: SessionCalendar,
) {
  const inactive = sources.find(source => source.id === "extended-quotes" && source.status === "late"
    && isOutsideKnownExtendedWindow(Date.parse(generatedAt), calendar));
  const counts = statusSummary(sources.filter(source => source !== inactive), workflows);
  return { counts, inactive };
}

export function groupDataStatus(sources: readonly DataSourceStatus[]) {
  return STATUS_MARKETS.map((market) => ({
    market,
    label: STATUS_MARKET_LABELS[market],
    sources: sources.filter((source) => source.market === market),
  }));
}
/** The status view never downloads the universe or source reports to infer freshness. */
export async function fetchDataStatus(
  signal?: AbortSignal,
  fetcher: typeof fetch = fetch,
): Promise<DataStatusResult> {
  try {
    const response = await fetcher(new URL("data-status.json", reportUrl()), {
      cache: "no-cache",
      signal,
    });
    if (!response.ok)
      return {
        status: "error",
        message:
          response.status === 404
            ? "資料狀態檔尚未產生，請等待資料狀態工作流程完成後再試。"
            : `無法讀取資料狀態檔（HTTP ${response.status}），請稍後重試。`,
      };
    return parseDataStatus(await response.json());
  } catch {
    return {
      status: "error",
      message: "無法連線或讀取資料狀態檔，請檢查網路後重新載入。",
    };
  }
}

export function missedSaturday(run: DataStatus["workflows"][number]) {
  return run.file === "schedule-us-saturday.yml" &&
    (run.status === "late" || (run.status === "completed" && run.conclusion !== "success"));
}

export function workflowLabel(run: DataStatus["workflows"][number], snapshotAt?: string, now = Date.now()): string {
  if (missedSaturday(run)) return "上週六未交付";
  if (run.status === "self_check") return "本次檢查";
  if (run.status === "late") return "逾期／未執行";
  if (run.status === "not_due") return "等待排程";
  if (run.status === "queued") return "排隊中";
  if (run.status === "in_progress") {
    const cutoff = Date.parse(snapshotAt ?? "");
    if (!(now - cutoff > 30 * 60_000)) return "執行中";
    const time = new Intl.DateTimeFormat("zh-TW", {
      timeZone: "Asia/Taipei", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).format(cutoff);
    const day = new Intl.DateTimeFormat("zh-TW", { timeZone: "Asia/Taipei", month: "numeric", day: "numeric" });
    return `執行中（狀態截至 ${day.format(now) === day.format(cutoff) ? time : `${day.format(cutoff)} ${time}`}，可能已完成）`;
  }
  return (
    (
      {
        success: "成功",
        failure: "失敗",
        cancelled: "取消",
        skipped: "略過",
        timed_out: "逾時",
        action_required: "需要處理",
        neutral: "中立",
      } as Record<string, string>
    )[run.conclusion ?? ""] ?? "無法取得"
  );
}

/** The Actions conclusion and a published report date are different evidence. */
export function dailyReportPublicationLabel(
  run: Pick<DataStatus['workflows'][number], 'conclusion' | 'startedAt'>,
  source?: Pick<DataSourceStatus, 'dataDate' | 'generatedAt'>,
): string | null {
  const started = Date.parse(run.startedAt ?? '');
  const generated = source?.generatedAt && source.generatedAt.includes('T') ? Date.parse(source.generatedAt) : NaN;
  if (run.conclusion !== 'success' || !source?.dataDate || !(generated < started)) return null;
  return `最近執行成功，但未見新版每日報告；仍顯示 ${source.dataDate} 的已發布報告。盤中檢查或同時段去重可能不產出報告。`;
}
