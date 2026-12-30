import { deepEqual, equal, rejects } from "node:assert/strict";
import { readBoundedPages } from "./readBoundedPages.ts";

for (const [count, limits] of [
  [999, [1000]], [1000, [1000, 1000]], [1001, [1000, 1000]], [2000, [1000, 1000, 1]], [2001, [1000, 1000, 1]],
] as const) {
  Deno.test(`complete keyset read at ${count} rows`, async () => {
    const keys = Array.from({ length: count }, (_, i) => String(i).padStart(4, "0"));
    const calls: number[] = [];
    const actual = await readBoundedPages<string>(2000, row => row, async (after, limit) => {
      calls.push(limit);
      return keys.filter(key => after === undefined || key > after).slice(0, limit);
    });
    deepEqual(calls, limits);
    deepEqual(actual, count <= 2000 ? keys : null);
  });
}

Deno.test("page-two failure rejects the complete list", async () => {
  let calls = 0;
  await rejects(() => readBoundedPages<string>(2000, row => row, async () => {
    if (++calls === 2) throw new Error("Unavailable");
    return Array.from({ length: 1000 }, (_, i) => String(i));
  }), /Unavailable/);
  equal(calls, 2);
});

Deno.test("null and repeated cursor pages cannot masquerade as complete lists", async () => {
  await rejects(() => readBoundedPages<string>(2000, row => row, async () => null), /Invalid row page/);
  await rejects(() => readBoundedPages<string>(2000, row => row, async () => ["duplicate", "duplicate"]), /Invalid row page key/);
});
