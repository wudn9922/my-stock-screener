import { z } from "zod";

const count = z.number().int().nonnegative().max(1_000_000);
const text = z.string().min(1).max(200);

/** Written by scripts/statement_crosscheck.py; checks is null when that day's comparison could not run. */
export const statementCrossCheckSchema = z.object({
  version: z.literal(1),
  checkedAt: z.string().refine(value => Number.isFinite(Date.parse(value))),
  checks: z.array(z.object({
    id: z.string().regex(/^[a-z-]{1,30}$/),
    label: text,
    compared: count,
    off: count,
    alert: z.object({ since: z.string().regex(/^\d{4}-\d{2}-\d{2}$/), from: count }).nullable(),
    largest: z.array(z.tuple([z.string().regex(/^[A-Z0-9.-]{1,12}$/), text])).max(10),
  }).refine(({ compared, off, largest }) => off <= compared && largest.length === Math.min(off, 10))).max(20).nullable(),
});
export type StatementCrossCheck = z.infer<typeof statementCrossCheckSchema>;
