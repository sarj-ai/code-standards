import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-redundant-cloudflare-env-read.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "cloudflare-env-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function app(name: string, files: Readonly<Record<string, string>>): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  for (const [file, text] of Object.entries({ "package.json": "{}", ...files })) writeFileSync(join(directory, file), text);
  return join(directory, "src/lib/env.ts");
}

const APP = app("app", { "next.config.mjs": "export default {};" });
const WITH_DEV_SETUP = app("with-dev-setup", { "next.config.ts": 'import { initOpenNextCloudflareForDev } from "@opennextjs/cloudflare";\nvoid initOpenNextCloudflareForDev();\nexport default {};' });
const WITHOUT_NEXT = app("without-next", {});

const IMPORT = 'import { getCloudflareContext } from "@opennextjs/cloudflare";\n';
const reader = (fallback: string, first = "process.env[key]") =>
  `export function read(key: string) { if (${first}) return ${first}; try { ${fallback} } catch {} return undefined; }`;
const DIRECT = IMPORT + reader("return getCloudflareContext().env[key];");

const silent = (name: string, code: string, filename = APP) => ({ name, code, filename });
const second = (name: string, code: string, count = 1) => ({ name, code, filename: APP, errors: Array.from({ length: count }, () => ({ messageId: "secondRead" })) });

ruleTester().run("no-redundant-cloudflare-env-read", rule, {
  valid: [
    silent("the context has the values of .dev.vars under next dev", DIRECT, WITH_DEV_SETUP),
    silent("package without a Next config", DIRECT, WITHOUT_NEXT),
    silent("test file", DIRECT, APP.replace("env.ts", "env.test.ts")),
    silent("a binding is only in the context", `${IMPORT}export const db = () => { if (process.env.MODE) return null; return getCloudflareContext().env.DB; };`),
    silent("another variable", `${IMPORT}${reader("return getCloudflareContext().env[other];")}\nconst other = "A";`),
    silent("reads in two functions", `${IMPORT}const a = () => process.env.API_KEY;\nconst b = () => getCloudflareContext().env.API_KEY;`),
    silent("async context, which next dev finds without the setup", `${IMPORT}export async function read() { return process.env.API_KEY ?? (await getCloudflareContext({ async: true })).env.API_KEY; }`),
    silent("getter of another module", `import { getCloudflareContext } from "./context";\n${reader("return getCloudflareContext().env[key];")}`),
    silent("another export of the adapter", `import { other as getCloudflareContext } from "@opennextjs/cloudflare";\n${reader("return getCloudflareContext().env[key];")}`),
    silent("require of another module", reader('return require("./adapter").getCloudflareContext().env[key];')),
    silent("local function named require", `const require = load;\n${reader('return require("@opennextjs/cloudflare").getCloudflareContext().env[key];')}`),
    silent("another part of the context", `${IMPORT}${reader("return getCloudflareContext().cf[key];")}`),
    silent("object that is not the environment", `${IMPORT}export const read = (key: string, env: Env) => { getCloudflareContext(); return process.env[key] ?? env[key]; };`),
    silent("local object named process", `${IMPORT}const process = { env: load() };\n${reader("return getCloudflareContext().env[key];")}`),
    silent("key that changes between the reads", `${IMPORT}export function read(key: string) { const first = process.env[key]; key = key.toLowerCase(); return first ?? getCloudflareContext().env[key]; }`),
    silent("value that the build writes into process.env.NEXT_PUBLIC_*", `${IMPORT}export const read = () => process.env.NEXT_PUBLIC_URL ?? getCloudflareContext().env.NEXT_PUBLIC_URL;`),
    silent("constant that refers to itself", "export const getCloudflareContext = () => { const env = env.env; return process.env.API_KEY ?? env.API_KEY; };"),
    silent("write to process.env", `${IMPORT}export function copy() { process.env.API_KEY = getCloudflareContext().env.API_KEY; }`),
    silent("context that is assigned again", `${IMPORT}export function read() { let env = getCloudflareContext().env; env = load(); return process.env.API_KEY ?? env.API_KEY; }`),
  ],
  invalid: [
    second("imported getter", DIRECT),
    second("renamed import", `import { getCloudflareContext as context } from "@opennextjs/cloudflare";\n${reader("return context().env[key];")}`),
    second("namespace import", `import * as adapter from "@opennextjs/cloudflare";\n${reader("return adapter.getCloudflareContext().env[key];")}`),
    second("fixed name", `${IMPORT}export const read = () => process.env.API_KEY ?? getCloudflareContext().env.API_KEY;`),
    second("fixed name in brackets", `${IMPORT}export const read = () => process.env["API_KEY"] ?? getCloudflareContext().env.API_KEY;`),
    second("process import", `import process from "node:process";\n${DIRECT}`),
    second("require with optional calls and a cast", reader('const mod = require("@opennextjs/cloudflare") as any; const env = mod?.getCloudflareContext?.()?.env; if (env?.[key]) return env[key] as string;')),
    second("dynamic import", 'export async function read(key: string) { if (process.env[key]) return process.env[key]; const { getCloudflareContext } = await import("@opennextjs/cloudflare"); const { env } = getCloudflareContext(); return env[key]; }'),
    second("renamed environment", `${IMPORT}${reader("const { env: worker } = getCloudflareContext(); return worker[key];")}`),
    second("checked step by step", reader('const mod: unknown = require("@opennextjs/cloudflare"); if (!isRecord(mod) || !isGetter(mod.getCloudflareContext)) return undefined; const ctx: unknown = mod.getCloudflareContext(); if (!isRecord(ctx) || !isRecord(ctx.env)) return undefined; return parse(ctx.env[key]);', "parse(process.env[key])")),
    second("context before process.env", `${IMPORT}export function read(key: string) { try { const value = getCloudflareContext().env[key]; if (value) return value; } catch {} return process.env[key]; }`),
    second("one finding for each variable", `${IMPORT}export const read = () => { const { env } = getCloudflareContext(); return [process.env.A ?? env.A, process.env.B ?? env.B, env.A]; };`, 2),
  ],
});
