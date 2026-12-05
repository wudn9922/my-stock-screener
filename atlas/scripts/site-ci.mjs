/** CI selection for e2e-site. Local npm test:site and the compact projects keep their own configs. */
import { spawnSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const atlas = fileURLToPath(new URL("../", import.meta.url));
const directory = join(atlas, "e2e-site");
const inventory = () => JSON.parse(readFileSync(join(directory, "ci-specs.json"), "utf8"));
const specName = /\.(?:spec|test)\.[cm]?[jt]sx?$/;
const browsers = new Set(["desktop-chromium", "mobile-chromium", "iphone-webkit"]);

export const listSiteFiles = () => readdirSync(directory, { recursive: true, withFileTypes: true })
  .filter(file => file.isFile() && specName.test(file.name))
  .map(file => relative(directory, join(file.parentPath, file.name)).replaceAll("\\", "/"))
  .sort();

const hasReason = entry => typeof entry === "string" && entry.trim().length > 0;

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
      if (!actual.has(file)) throw new Error(`Stale site spec in ${bucket}: ${file}`);
      if (seen.has(file)) throw new Error(`Multiply classified site spec: ${file}`);
      seen.add(file);
      if (bucket === "excluded" && !hasReason(entry)) throw new Error(`Exclusion needs a reason: ${file}`);
      if (bucket === "focused" || bucket === "auxiliary") {
        const projects = entry?.projects;
        if (!hasReason(entry?.reason) || !Array.isArray(projects) || projects.length === 0
            || new Set(projects).size !== projects.length || projects.some(project => !browsers.has(project))) {
          throw new Error(`Invalid ${bucket} browser assignment or reason: ${file}`);
        }
      }
    }
  }
  const unclassified = files.filter(file => !seen.has(file));
  if (unclassified.length) throw new Error(`Unclassified site specs: ${unclassified.join(", ")}. Review ci-specs.json.`);
}

const fileArg = name => `(^|[\\\\/])${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`;

export function playwrightArgs(plan, lane, input = []) {
  if (lane === "required") return [
    "test", "--config=e2e-site/playwright.ci.config.ts",
    ...[...plan.required, ...Object.keys(plan.focused)].map(fileArg), ...input,
  ];
  if (lane === "auxiliary") {
    const [file, ...options] = input;
    if (!Object.hasOwn(plan.auxiliary, file)) throw new Error(`Not an auxiliary site spec: ${file}`);
    return [
      "test", "--config=e2e-site/playwright.config.ts", fileArg(file),
      ...plan.auxiliary[file].projects.map(project => `--project=${project}`), ...options,
    ];
  }
  throw new Error(`Unknown site CI lane: ${lane}`);
}

function main() {
  const [lane, ...input] = process.argv.slice(2);
  const plan = inventory();
  validateInventory(plan, listSiteFiles());
  if (lane === "check") {
    console.log(`Site spec inventory: ${plan.required.length} full, ${Object.keys(plan.focused).length} focused, ${Object.keys(plan.auxiliary).length} auxiliary, ${Object.keys(plan.excluded).length} excluded`);
    return;
  }
  const cli = join(atlas, "node_modules", "@playwright", "test", "cli.js");
  const result = spawnSync(process.execPath, [cli, ...playwrightArgs(plan, lane, input)], {
    cwd: atlas,
    stdio: "inherit",
  });
  if (result.error) throw result.error;
  process.exitCode = result.status ?? 1;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  try {
    main();
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
