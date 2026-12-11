import { sep } from "node:path";
import { fileURLToPath } from "node:url";

export const siteDirectory = fileURLToPath(new URL("../e2e-site", import.meta.url));
export const specName = /\.(?:spec|test)\.[cm]?[jt]sx?$/;

const escapeRegExp = value => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function exactFile(file) {
  // An inventory key is a literal path relative to e2e-site, never a basename search.
  const parts = typeof file === "string" ? file.split("/") : [];
  if (!parts.length || parts.some(part => !part || part === "." || part === ".."
      || part.includes("\\") || part.includes(":") || /[\n\r]/.test(part)) || !specName.test(parts.at(-1))) {
    throw new Error(`Invalid site spec path: ${file}`);
  }
  return new RegExp(`^${[...siteDirectory.split(sep), ...parts].map(escapeRegExp).join("[\\\\/]")}$`);
}

// Playwright applies case-insensitive matching to bare CLI regexes, but not to /regex/.
export const fileArg = file => `/${exactFile(file).source}/`;
