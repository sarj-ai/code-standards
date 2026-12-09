/** @fileoverview _shadcn-project — Resolve package-local shadcn projects and inspect their runtime modules. */

import { existsSync, lstatSync, readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, isAbsolute, join, parse as parsePath, relative, resolve, sep } from "node:path";
// Use the ESM build so esbuild can bundle it without dynamic requires.
import { parse as parseJsonc, type ParseError } from "jsonc-parser/lib/esm/main.js";
import type { ParserOptions } from "oxc-parser";

import type { ESTree } from "../types.js";

const MAX_PROJECT_FILE_BYTES = 1_048_576;

export function findShadcnProject(filename: string): { readonly packageRoot: string; readonly uiRoot: string } | null {
  const packageRoot = findPackageRoot(dirname(filename));
  if (packageRoot === null) return null;

  const manifest = readJsonc(join(packageRoot, "components.json"));
  const alias = stringProperty(manifest, "aliases", "ui");
  const unresolvedUiRoot = alias === null ? null : resolveAlias(packageRoot, alias);
  if (unresolvedUiRoot === null) return null;
  const uiRoot = safeContainedDirectory(packageRoot, unresolvedUiRoot);
  if (uiRoot === null) {
    return null;
  }

  return { packageRoot, uiRoot };
}

export function fileFingerprint(path: string): string {
  try {
    const stat = lstatSync(path);
    return stat.isFile() ? `${path}:${stat.size}:${stat.mtimeMs}` : `${path}:excluded`;
  } catch {
    return `${path}:missing`;
  }
}

export function isWithin(root: string, candidate: string): boolean {
  const path = relative(root, candidate);
  return path === "" || (!path.startsWith(`..${sep}`) && path !== ".." && !isAbsolute(path));
}

export function safeContainedDirectory(root: string, candidate: string): string | null {
  try {
    if (!lstatSync(candidate).isDirectory()) return null;
    const realRoot = realpathSync(root);
    const realCandidate = realpathSync(candidate);
    return isWithin(realRoot, realCandidate) ? realCandidate : null;
  } catch {
    return null;
  }
}

export function findPackageRoot(startDir: string): string | null {
  let dir = startDir;
  const filesystemRoot = parsePath(dir).root;
  for (;;) {
    if (existsSync(join(dir, "package.json"))) return dir;
    const parent = dirname(dir);
    if (dir === filesystemRoot || parent === dir) return null;
    dir = parent;
  }
}

function readJsonc(path: string): unknown {
  try {
    const source = readSmallRegularFile(path);
    if (source === null) return null;
    const errors: ParseError[] = [];
    const value: unknown = parseJsonc(source, errors, {
      allowTrailingComma: true,
      disallowComments: false,
    });
    return errors.length === 0 ? value : null;
  } catch {
    return null;
  }
}

function readSmallRegularFile(path: string): string | null {
  try {
    const stat = lstatSync(path);
    if (!stat.isFile() || stat.size > MAX_PROJECT_FILE_BYTES) return null;
    return readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

function stringProperty(value: unknown, ...keys: string[]): string | null {
  let current = value;
  for (const key of keys) {
    if (typeof current !== "object" || current === null || !(key in current)) return null;
    current = (current as Record<string, unknown>)[key];
  }
  return typeof current === "string" && current.trim() !== "" ? current : null;
}

export function resolveAlias(packageRoot: string, alias: string): string | null {
  if (isAbsolute(alias)) return null;
  if (alias.startsWith(".")) return resolve(packageRoot, alias);

  const configPath = ["tsconfig.json", "jsconfig.json"]
    .map((name) => join(packageRoot, name))
    .find(existsSync);
  if (configPath === undefined) return null;
  const config = readJsonc(configPath);
  if (typeof config !== "object" || config === null) return null;
  const compilerOptions = (config as Record<string, unknown>)["compilerOptions"];
  if (typeof compilerOptions !== "object" || compilerOptions === null) return null;
  const options = compilerOptions as Record<string, unknown>;
  const baseUrl = typeof options["baseUrl"] === "string" ? options["baseUrl"] : ".";
  const paths = options["paths"];
  if (typeof paths !== "object" || paths === null) return null;

  const matches = matchingAliasTargets(paths as Record<string, unknown>, alias);
  const [match] = matches;
  if (matches.length !== 1 || match === undefined) return null;
  return resolve(packageRoot, baseUrl, match);
}

interface OxcParseResult {
  readonly program: ESTree.Program;
  readonly errors: readonly unknown[];
}
type ParseModule = (filename: string, source: string, options: ParserOptions) => OxcParseResult;

let parseModule: ParseModule | null | undefined;

export function parsedProjectModule(path: string, options?: Pick<ParserOptions, "preserveParens">): ESTree.Program | null {
  try {
    const source = readSmallRegularFile(path);
    const parse = moduleParser();
    if (source === null || parse === null) return null;
    const { program, errors } = parse(path, source, { lang: "tsx", sourceType: "module", ...options });
    return errors.length === 0 ? program : null;
  } catch {
    return null;
  }
}

export function componentModuleCandidates(uiRoot: string, moduleName: string): readonly string[] {
  return ["tsx", "ts", "jsx", "js"].flatMap((extension) => [
    join(uiRoot, `${moduleName}.${extension}`),
    join(uiRoot, moduleName, `index.${extension}`),
  ]);
}

export function moduleExports(path: string, exportName: string): boolean {
  return parsedProjectModule(path)?.body.some((statement) => exportsName(statement, exportName)) === true;
}

function exportsName(statement: ESTree.Statement, exportName: string): boolean {
  if (statement.type !== "ExportNamedDeclaration" || statement.exportKind === "type") return false;
  return statement.specifiers.some((specifier) =>
    specifier.exportKind !== "type" && specifier.exported.type === "Identifier" && specifier.exported.name === exportName
  ) || declarationExportsName(statement.declaration, exportName);
}

function declarationExportsName(declaration: ESTree.ExportNamedDeclaration["declaration"], exportName: string): boolean {
  if (declaration?.type === "VariableDeclaration") {
    return declaration.declarations.some((item) => item.id.type === "Identifier" && item.id.name === exportName);
  }
  return (declaration?.type === "FunctionDeclaration" || declaration?.type === "ClassDeclaration") &&
    declaration.id?.name === exportName;
}

/** `oxc-parser`, loaded once on first use; null when it is not installed. */
function moduleParser(): ParseModule | null {
  if (parseModule !== undefined) return parseModule;
  try {
    const loaded = createRequire(import.meta.url)("oxc-parser") as { parseSync: ParseModule };
    parseModule = loaded.parseSync;
  } catch {
    parseModule = null;
  }
  return parseModule;
}

export function realpathOrOriginal(path: string): string {
  try {
    return realpathSync(path);
  } catch {
    return path;
  }
}

function matchingAliasTargets(paths: Record<string, unknown>, alias: string): string[] {
  const matches: string[] = [];
  for (const [pattern, rawTargets] of Object.entries(paths)) {
    if (!Array.isArray(rawTargets) || rawTargets.length !== 1) {
      continue;
    }
    const [target] = rawTargets as unknown[];
    if (typeof target !== "string") continue;
    const star = pattern.indexOf("*");
    if (star === -1) {
      if (pattern === alias) matches.push(target);
      continue;
    }
    const prefix = pattern.slice(0, star);
    const suffix = pattern.slice(star + 1);
    if (!alias.startsWith(prefix) || !alias.endsWith(suffix)) continue;
    const substitution = alias.slice(prefix.length, alias.length - suffix.length);
    matches.push(target.replaceAll("*", () => substitution));
  }
  return matches;
}
