import assert from "node:assert/strict";
import test from "node:test";
import { listSiteFiles, playwrightArgs, validateInventory } from "./site-ci.mjs";

const fixture = () => ({
  required: ["required.spec.ts"],
  focused: { "focused.spec.ts": { projects: ["iphone-webkit"], reason: "Phone contract." } },
  auxiliary: { "extra.spec.ts": { projects: ["desktop-chromium", "iphone-webkit"], reason: "Mock key." } },
  excluded: { "legacy.spec.ts": "Revalidate the retired entry point." },
});
const files = ["required.spec.ts", "focused.spec.ts", "extra.spec.ts", "legacy.spec.ts"];
test("requires exactly one classification for every discovered spec", () => {
  assert.doesNotThrow(() => validateInventory(fixture(), files));
  assert.throws(() => validateInventory(fixture(), [...files, "new.spec.ts"]), /unclassified.*new\.spec\.ts/i);
  assert.throws(() => validateInventory(fixture(), files.slice(0, 3)), /stale.*legacy\.spec\.ts/i);
  const duplicate = fixture();
  duplicate.required.push("extra.spec.ts");
  assert.throws(() => validateInventory(duplicate, files), /multiply classified.*extra\.spec\.ts/i);
  assert.ok(listSiteFiles().includes("startup-watchlist.spec.ts"));
});
test("requires reasons and bounded browser assignments for special lanes", () => {
  for (const bad of [{ projects: [], reason: "No browsers." }, { projects: ["not-a-project"], reason: "Typo." },
    { projects: ["iphone-webkit", "iphone-webkit"], reason: "Duplicate browser." }]) {
    const plan = fixture();
    plan.focused["focused.spec.ts"] = bad;
    assert.throws(() => validateInventory(plan, files), /invalid focused/i);
  }
  const plan = fixture();
  plan.excluded["legacy.spec.ts"] = " ";
  assert.throws(() => validateInventory(plan, files), /exclusion needs a reason/i);
});
test("normal shards contain only required or focused files and auxiliary keeps named projects", () => {
  const regular = playwrightArgs(fixture(), "required", ["--shard=2/6"]);
  assert.equal(regular[1], "--config=e2e-site/playwright.ci.config.ts");
  assert.ok(regular.includes("--shard=2/6"));
  assert.deepEqual(regular.slice(2, -1).map(value => new RegExp(value).test("/repo/required.spec.ts")), [true, false]);
  assert.ok(!regular.some(value => value.includes("legacy") || value.includes("extra")));
  assert.deepEqual(playwrightArgs(fixture(), "auxiliary", ["extra.spec.ts"]).slice(-2),
    ["--project=desktop-chromium", "--project=iphone-webkit"]);
  assert.throws(() => playwrightArgs(fixture(), "auxiliary", ["required.spec.ts"]), /not an auxiliary site spec/i);
});
