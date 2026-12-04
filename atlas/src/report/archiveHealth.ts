import { z } from "zod";

const count = z.number().int().nonnegative().max(20_000_000);
const reason = z.enum([
  "archive-unavailable", "scope-insufficient", "producer-unavailable", "coverage-unavailable", "coverage-partial",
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
    noTradeFlatFraction: measure(percentage),
  }),
  missingIndexedFiles: count.nullable(),
  knownVolumeRows: count.nullable(),
  flatZeroRows: count.nullable(),
});
export type ArchiveHealth = z.infer<typeof archiveHealthSchema>;
