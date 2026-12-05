import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { listSiteFiles, playwrightArgs, validateInventory } from "./site-ci.mjs";
import { exactFile, fileArg, siteDirectory } from "./site-spec-file.mjs";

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
  assert.deepEqual(regular.slice(2, -1), [fileArg("required.spec.ts"), fileArg("focused.spec.ts")]);
  assert.ok(!regular.some(value => value.includes("legacy") || value.includes("extra")));
  assert.deepEqual(playwrightArgs(fixture(), "auxiliary", ["extra.spec.ts"]).slice(-2),
    ["--project=desktop-chromium", "--project=iphone-webkit"]);
  assert.throws(() => playwrightArgs(fixture(), "auxiliary", ["required.spec.ts"]), /not an auxiliary site spec/i);
});

test("Playwright CLI and project ignore match exactly one literal e2e-site relative path", () => {
  const top = "quotes[us].spec.ts";
  const nested = "alpha/quotes[us].spec.ts";
  const files = [
    join(siteDirectory, top),
    join(siteDirectory, nested),
    join(siteDirectory, "beta", top),
    join(siteDirectory, "alpha", "more", top),
    join(siteDirectory, "Quotes[US].spec.ts"),
    join(siteDirectory, "quotesu.spec.ts"),
    join(siteDirectory, "..", "other", "e2e-site", top),
  ];
  for (const [file, match] of [[top, 0], [nested, 1]]) {
    const expression = fileArg(file);
    assert.ok(expression.startsWith("/") && expression.endsWith("/")); // no implicit /gi
    const cliFilter = new RegExp(expression.slice(1, -1));
    assert.deepEqual(files.filter(path => cliFilter.test(path)), [files[match]]);
    assert.deepEqual(files.filter(path => exactFile(file).test(path)), [files[match]]);
  }
  for (const file of ["../quotes.spec.ts", "alpha/../quotes.spec.ts", "./quotes.spec.ts",
    "/quotes.spec.ts", "alpha\\quotes.spec.ts", "alpha//quotes.spec.ts", "C:/quotes.spec.ts", "quotes.spec.ts:42"]) {
    assert.throws(() => exactFile(file), /invalid site spec path/i);
  }
  const plan = fixture();
  plan.auxiliary = { "alpha/extra.spec.ts": plan.auxiliary["extra.spec.ts"] };
  assert.throws(() => playwrightArgs(plan, "auxiliary", ["extra.spec.ts"]), /not an auxiliary site spec/i);
  assert.equal(playwrightArgs(plan, "auxiliary", ["alpha/extra.spec.ts"])[2], fileArg("alpha/extra.spec.ts"));
});

test("check classifies everything through a CLI symlink; each runner checks only its own files", t => {
  const workspace = mkdtempSync(join(tmpdir(), "atlas-site-ci-"));
  t.after(() => rmSync(workspace, { recursive: true, force: true }));
  const scripts = join(workspace, "scripts");
  const site = join(workspace, "e2e-site");
  const playwright = join(workspace, "node_modules", "@playwright", "test");
  for (const path of [scripts, site, playwright]) mkdirSync(path, { recursive: true });
  for (const file of ["site-ci.mjs", "site-spec-file.mjs"]) copyFileSync(new URL(`./${file}`, import.meta.url), join(scripts, file));
  const symlink = join(workspace, "site-ci.mjs");
  symlinkSync(join(scripts, "site-ci.mjs"), symlink, "file");
  writeFileSync(join(playwright, "cli.js"), 'console.log(JSON.stringify(process.argv.slice(2)));');
  const plan = fixture();
  plan.auxiliary["retired-aux.spec.ts"] = plan.auxiliary["extra.spec.ts"];
  const config = join(site, "ci-specs.json");
  const spec = name => join(site, name);
  writeFileSync(config, JSON.stringify(plan));
  for (const file of [...files, "retired-aux.spec.ts"]) writeFileSync(spec(file), "");
  const run = (...args) => spawnSync(process.execPath, [symlink, ...args], { cwd: workspace, encoding: "utf8" });
  const validCheck = run("check");
  assert.equal(validCheck.status, 0, validCheck.stderr);
  assert.match(validCheck.stdout, /1 full, 1 focused, 2 auxiliary, 1 excluded/);

  mkdirSync(join(site, "nested"));
  writeFileSync(spec("nested/required.spec.ts"), "");
  const unclassified = run("check");
  assert.notEqual(unclassified.status, 0);
  assert.match(unclassified.stderr, /unclassified.*nested\/required\.spec\.ts/i);

  rmSync(spec("retired-aux.spec.ts"));
  rmSync(spec("legacy.spec.ts"));
  const required = run("required", "--shard=1/6");
  assert.equal(required.status, 0, required.stderr);
  assert.ok(JSON.parse(required.stdout).includes("--shard=1/6"));

  rmSync(spec("required.spec.ts"));
  const missingRequired = run("required");
  assert.notEqual(missingRequired.status, 0);
  assert.match(missingRequired.stderr, /missing.*required\.spec\.ts/i); // nested duplicate cannot satisfy it
  const auxiliary = run("auxiliary", "extra.spec.ts");
  assert.equal(auxiliary.status, 0, auxiliary.stderr);
  assert.deepEqual(JSON.parse(auxiliary.stdout).slice(-2), ["--project=desktop-chromium", "--project=iphone-webkit"]);
  const missingAuxiliary = run("auxiliary", "retired-aux.spec.ts");
  assert.notEqual(missingAuxiliary.status, 0);
  assert.match(missingAuxiliary.stderr, /missing.*retired-aux\.spec\.ts/i);
});
