import { z } from "zod";

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const count = z.number().int().nonnegative().max(1_000_000);
const text = z.string().min(1).max(200);
const reasons = z.array(z.tuple([text, count])).max(60);

/** The largest 50; a report made before that limit lists every one. */
const shortHistoryFits = (listed: number, short: number) => listed <= short && listed >= Math.min(short, 50);
const lane = z.object({
  id: z.enum(["us", "foreign", "tw"]),
  status: z.enum(["ok", "late", "stale", "unchecked"]),
  checkedOn: day.nullable(),
  total: count.nullable(),
  groups: z.object({ stuck: count, queued: count, none: count, complete: count, short: count.optional() }).nullable(),
  reasons: z.object({ stuck: reasons, queued: reasons, none: reasons }).nullable(),
  shortHistory: z.array(z.tuple([z.string().regex(/^[A-Z0-9-]{1,12}$/), count, count])).optional(),
  stuck: z.array(z.tuple([z.string().regex(/^(?:[A-Z0-9-]{1,12}|[0-9]{4,6}[A-Z]?\.TWO?)$/), text])).max(50),
  warnings: z.array(z.object({ level: z.enum(["late", "stale"]), text })).max(10),
  before: z.object({ date: day, queued: count }).nullish(),
}).refine(({ checkedOn, total, groups, reasons: why, stuck, shortHistory, id }) => {
  if (!groups || !why) return !groups && !why && checkedOn === null;
  // One group per stock: a sum that does not match the list must not be shown as a complete check.
  return checkedOn !== null && groups.stuck + groups.queued + groups.none + groups.complete + (groups.short ?? 0) === total
    && (!groups.short || id === "foreign") && shortHistoryFits(shortHistory?.length ?? 0, groups.short ?? 0)
    && (["stuck", "queued", "none"] as const).every(group =>
      why[group].reduce((sum, [, n]) => sum + n, 0) === groups[group])
    && stuck.length === Math.min(groups.stuck, 50);
});

/** Written by scripts/financials_audit.py, which also words every reason and warning. */
export const financialsAuditSchema = z.object({
  version: z.literal(1),
  checkedAt: z.string().refine(value => Number.isFinite(Date.parse(value))),
  lanes: z.array(lane).length(3),
  unquoted: z.object({ US: count, TW: count }).optional(),
});
export type FinancialsAudit = z.infer<typeof financialsAuditSchema>;
