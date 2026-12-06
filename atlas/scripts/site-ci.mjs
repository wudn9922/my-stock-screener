/** CI selection for e2e-site. Local npm test:site and the compact projects keep their own configs. */
import { spawnSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { exactFile, fileArg, siteDirectory, specName } from "./site-spec-file.mjs";

const atlas = fileURLToPath(new URL("../", import.meta.url));
const inventory = () => JSON.parse(readFileSync(join(siteDirectory, "ci-specs.json"), "utf8"));
const browsers = new Set(["desktop-chromium", "mobile-chromium", "iphone-webkit"]);

export const listSiteFiles = () => readdirSync(siteDirectory, { recursive: true, withFileTypes: true })
  .filter(file => file.isFile() && specName.test(file.name))
  .map(file => relative(siteDirectory, join(file.parentPath, file.name)).split(sep).join("/"))
  .sort();

const hasReason = entry => typeof entry === "string" && entry.trim().length > 0;

function browserAssignment(bucket, file, entry) {
  const projects = entry?.projects;
  if (!hasReason(entry?.reason) || !Array.isArray(projects) || projects.length === 0
      || new Set(projects).size !== projects.length || projects.some(project => !browsers.has(project))) {
    throw new Error(`Invalid ${bucket} browser assignment or reason: ${file}`);
  }
  return projects;
}

export function validateInventory(plan, files) {
  const buckets = ["required", "focused", "auxiliary", "excluded"];
  if (!plan || Object.keys(plan).sort().join(",") !== [...buckets].sort().join(",")
      || !Array.isArray(plan.required) || plan.required.length === 0
      || buckets.slice(1).some(key => !plan[key] || typeof plan[key] !== "object" || Array.isArray(plan[key]))) {
    throw new Error("Invalid site spec inventory buckets");
  }
  const seen = new Set();
  const actual = new Set(files);
  for (const bucket of buckets) {
    const entries = bucket === "required" ? plan.required.map(file => [file, null]) : Object.entries(plan[bucket]);
    for (const [file, entry] of entries) {
      exactFile(file);
      if (!actual.has(file)) throw new Error(`Stale site spec in ${bucket}: ${file}`);
      if (seen.has(file)) throw new Error(`Multiply classified site spec: ${file}`);
      seen.add(file);
      if (bucket === "excluded" && !hasReason(entry)) throw new Error(`Exclusion needs a reason: ${file}`);
      if (bucket === "focused" || bucket === "auxiliary") browserAssignment(bucket, file, entry);
    }
  }
  const unclassified = files.filter(file => !seen.has(file));
  if (unclassified.length) throw new Error(`Unclassified site specs: ${unclassified.join(", ")}. Review ci-specs.json.`);
}

function verifyAssignedFile(file) {
  const path = join(siteDirectory, file);
  if (!existsSync(path) || !statSync(path).isFile() || realpathSync(path) !== path) {
    throw new Error(`Missing or noncanonical site spec: ${file}`);
  }
}

export function playwrightArgs(plan, lane, input = [], verifyFile) {
  function verifiedArg(file) {
    const arg = fileArg(file);
    verifyFile?.(file);
    return arg;
  }
  if (lane === "required") {
    if (!Array.isArray(plan.required) || !plan.required.length
        || !plan.focused || typeof plan.focused !== "object" || Array.isArray(plan.focused)) {
      throw new Error("Invalid required or focused site spec bucket");
    }
    for (const [file, entry] of Object.entries(plan.focused)) browserAssignment("focused", file, entry);
    return [
      "test", "--config=e2e-site/playwright.ci.config.ts",
      ...[...plan.required, ...Object.keys(plan.focused)].map(verifiedArg), ...input,
    ];
  }
  if (lane === "auxiliary") {
    const [file, ...options] = input;
    if (!plan.auxiliary || !Object.hasOwn(plan.auxiliary, file)) throw new Error(`Not an auxiliary site spec: ${file}`);
    return [
      "test", "--config=e2e-site/playwright.config.ts", verifiedArg(file),
      ...browserAssignment("auxiliary", file, plan.auxiliary[file]).map(project => `--project=${project}`), ...options,
    ];
  }
  throw new Error(`Unknown site CI lane: ${lane}`);
}

function main() {
  const [lane, ...input] = process.argv.slice(2);
  const plan = inventory();
  if (lane === "check") {
    validateInventory(plan, listSiteFiles());
    console.log(`Site spec inventory: ${plan.required.length} full, ${Object.keys(plan.focused).length} focused, ${Object.keys(plan.auxiliary).length} auxiliary, ${Object.keys(plan.excluded).length} excluded`);
    return;
  }
  const cli = join(atlas, "node_modules", "@playwright", "test", "cli.js");
  const result = spawnSync(process.execPath, [cli, ...playwrightArgs(plan, lane, input, verifyAssignedFile)], {
    cwd: atlas,
    stdio: "inherit",
  });
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
}

if (process.argv[1] && existsSync(process.argv[1]) && fileURLToPath(import.meta.url) === realpathSync(process.argv[1])) {
  try {
    main();
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
