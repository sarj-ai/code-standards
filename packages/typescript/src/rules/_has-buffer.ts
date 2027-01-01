/** @fileoverview _has-buffer — whether a file provably runs where Node's `Buffer` exists. */

import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";

import { parse as parseJsonc } from "jsonc-parser/lib/esm/main.js";

import { type Context, type SourceCode, tsReference } from "../types.js";
import { declaresPackage, FRONTEND_PACKAGES } from "../utils/is-frontend-source.js";
import { hasNodeRuntimeProof, scopedFilename } from "../utils/paths.js";
import { typeOnlyReference } from "../utils/stable-value-binding.js";
import { hasServerBoundary, isTypeOnlyImport } from "./_import-binding.js";

interface WorkerConfig {
  readonly hasBuffer: boolean;
  readonly servesAssets: boolean;
}

const WRANGLER_FILES = ["wrangler.jsonc", "wrangler.json"] as const;
/** From this compatibility date on, `nodejs_compat` also provides the global `Buffer`. */
const GLOBAL_BUFFER_DATE = "2024-09-23";
const BROWSER_GLOBALS: ReadonlySet<string> = new Set(["window", "document", "localStorage", "sessionStorage"]);
const SERVER_FOLDER = /\/(?:src|lib)\/server\//u;
/** Other frameworks also call a page's module `route.ts` and load it in the browser. */
const NEXT_ROUTE = /\/app\/(?:.*\/)?route\.ts$|\/pages\/api\//u;
const NEXT: ReadonlySet<string> = new Set(["next"]);
const PRIVATE_KEY_IMPORT = /\bimportKey\(\s*["']pkcs8["']/u;
const SERVICE_ACCOUNT = /\bprivate_key\b|grant-type:jwt-bearer/u;

/** Browser bundles, shared helpers and Workers without `nodejs_compat` have no `Buffer`, so without proof the answer is no. */
export function hasBuffer(context: Pick<Context, "cwd" | "filename" | "sourceCode">): boolean {
  const { filename, sourceCode } = context;
  if (sourceCode.ast.body.some((statement) => statement.type === "ExpressionStatement" && statement.directive === "use client")) return false;
  const globals = sourceCode.scopeManager.globalScope?.through.map(tsReference) ?? [];
  if (globals.some((reference) => BROWSER_GLOBALS.has(reference.identifier.name) && !typeOnlyReference(reference))) return false;
  const worker = workerConfig(filename);
  if (worker?.hasBuffer === false) return false;
  const path = scopedFilename(context);
  return SERVER_FOLDER.test(path) || NEXT_ROUTE.test(path) && declaresPackage(filename, NEXT) ||
    hasServerBoundary(sourceCode.ast) || hasNodeRuntimeProof(sourceCode) || imports(sourceCode, "next/headers") ||
    worker !== null && imports(sourceCode, "cloudflare:") || signsWithServiceAccount(sourceCode) ||
    worker !== null && !worker.servesAssets && !filename.endsWith("x") && !declaresPackage(filename, FRONTEND_PACKAGES);
}

/** Modules that a browser bundle cannot load. Types and packages such as `next/server` are no proof, because client code can import them. */
function imports(sourceCode: SourceCode, module: string): boolean {
  return sourceCode.ast.body.some((statement) => statement.type === "ImportDeclaration" && !isTypeOnlyImport(statement) && statement.source.value.startsWith(module));
}

/** The private key of a service account never belongs in a browser. */
function signsWithServiceAccount(sourceCode: SourceCode): boolean {
  if (!PRIVATE_KEY_IMPORT.test(sourceCode.text)) return false;
  const code = sourceCode.getAllComments().reduceRight((text, { range }) => text.slice(0, range[0]) + text.slice(range[1]), sourceCode.text);
  return PRIVATE_KEY_IMPORT.test(code) && SERVICE_ACCOUNT.test(code);
}

/** The Wrangler configuration beside the file or above it, up to the root of its package. TOML is not read, so it proves nothing. */
function workerConfig(filename: string): WorkerConfig | null {
  let directory = dirname(resolve(filename));
  for (;;) {
    for (const name of WRANGLER_FILES) {
      const text = readText(join(directory, name));
      if (text !== null) return jsonConfig(text);
    }
    if (readText(join(directory, "wrangler.toml")) !== null) return { hasBuffer: false, servesAssets: false };
    const parent = dirname(directory);
    if (parent === directory || readText(join(directory, "package.json")) !== null) return null;
    directory = parent;
  }
}

function jsonConfig(text: string): WorkerConfig {
  const config: unknown = parseJsonc(text, [], { allowTrailingComma: true });
  const environments = setting(config, "env");
  const overrides: readonly unknown[] = typeof environments === "object" && environments !== null ? Object.values(environments) : [];
  return {
    hasBuffer: [{}, ...overrides].every((environment) => providesBuffer(
      setting(environment, "compatibility_flags") ?? setting(config, "compatibility_flags"),
      setting(environment, "compatibility_date") ?? setting(config, "compatibility_date"),
    )),
    servesAssets: ["assets", "site", "pages_build_output_dir"].some((name) => setting(config, name) !== undefined),
  };
}

function setting(config: unknown, name: string): unknown {
  return typeof config === "object" && config !== null ? Reflect.get(config, name) : undefined;
}

function providesBuffer(flags: unknown, date: unknown): boolean {
  return Array.isArray(flags) && flags.includes("nodejs_compat") && !flags.includes("no_nodejs_compat_v2") &&
    typeof date === "string" && date >= GLOBAL_BUFFER_DATE;
}

function readText(path: string): string | null {
  return existsSync(path) ? readFileSync(path, "utf8") : null;
}
