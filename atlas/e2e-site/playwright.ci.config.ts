import { defineConfig } from "@playwright/test";
import base from "./playwright.config";
import { readFileSync } from "node:fs";

const { focused }: { focused: Record<string, { projects: string[] }> } =
  JSON.parse(readFileSync(new URL("./ci-specs.json", import.meta.url), "utf8"));

const exactFile = (name: string) => new RegExp(`(^|[\\\\/])${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`);
export default defineConfig({
  ...base,
  projects: base.projects?.map(project => {
    const extraIgnores = Object.entries(focused)
      .filter(([, entry]) => !entry.projects.includes(project.name ?? ""))
      .map(([file]) => exactFile(file));
    const inherited = project.testIgnore ?? base.testIgnore ?? [];
    return { ...project, testIgnore: [...(Array.isArray(inherited) ? inherited : [inherited]), ...extraIgnores] };
  }),
});
