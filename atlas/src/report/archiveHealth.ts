import { z } from "zod";

const count = z.number().int().nonnegative().max(20_000_000);
const reason = z.enum([
  "archive-unavailable", "scope-insufficient", "producer-unavailable", "coverage-unavailable", "coverage-partial",
  "baseline-insufficient", "baseline-coverage-unavailable",
]);
function measure(numeric: typeof count) {
  return z.object({
    value: numeric.nullable(),
    threshold: numeric,
    state: z.enum(["ok", "warning", "unavailable"]),
    reason: reason.nullable(),
  }).refine(({ value, threshold, state }) =>
    state === (value === null ? "unavailable" : value > threshold ? "warning" : "ok"));
}
const percentage = z.number().min(0).max(1);
const baseline = z.object({
  start: z.iso.date(), through: z.iso.date(), sessions: count.max(80).positive(), rate: percentage.nullable(),
}).refine(value => value.start <= value.through && (value.rate === null || value.sessions === 80));
const noTrade = z.object({
  value: percentage.nullable(),
  threshold: percentage.nullable(),
  state: z.enum(["ok", "warning", "unavailable"]),
  reason: reason.nullable(),
  // Missing on the original fixed-threshold reports, null for an unobservable window.
  baseline: baseline.nullable().optional(),
}).refine(metric => {
  if (metric.threshold === null) return metric.state === "unavailable" && metric.reason !== null;
  if (metric.baseline !== undefined && (!metric.baseline || metric.baseline.rate === null || metric.value === null)) return false;
  return metric.state === (metric.value === null ? "unavailable" : metric.value > metric.threshold ? "warning" : "ok");
});
export const archiveHealthSchema = z.object({
  version: z.literal(1),
  market: z.literal("TW"),
  observedAt: z.iso.datetime({ offset: true }),
  window: z.object({
    start: z.iso.date(), through: z.iso.date(), sessions: count.max(20).positive(),
  }).refine(value => value.start <= value.through).nullable(),
  metrics: z.object({
    splitCandidates: measure(count),
    badSegments: measure(count),
    missingSymbols: measure(count),
    noTradeFlatFraction: noTrade,
  }),
  missingIndexedFiles: count.nullable(),
  knownVolumeRows: count.nullable(),
  flatZeroRows: count.nullable(),
}).refine(value => {
  const prior = value.metrics.noTradeFlatFraction.baseline;
  return !prior || !!value.window && prior.through < value.window.start;
});
export type ArchiveHealth = z.infer<typeof archiveHealthSchema>;
