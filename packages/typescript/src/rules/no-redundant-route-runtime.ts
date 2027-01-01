/** @fileoverview no-redundant-route-runtime — report Next.js App Router segments that select the default runtime. */

import { existsSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, isAbsolute, join, relative, resolve } from "node:path";

import type { Fix, Fixer } from "@oxlint/plugins";
import type { ParserOptions } from "oxc-parser";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { findVariable, staticString } from "../utils/static-string.js";

const NAME = "no-redundant-route-runtime";
const CONTINUES_LINE = /^[(`[+\-*/<,.]/u;
const SEGMENT_FILE = /^(?<kind>route|page|layout|default)\.[jt]sx?$/u;
const LAYOUT_FILES: readonly string[] = ["layout.ts", "layout.tsx", "layout.js", "layout.jsx"];
const NEXT_CONFIG_FILES: readonly string[] = ["next.config.ts", "next.config.mts", "next.config.js", "next.config.mjs", "next.config.cjs"];

type ParseModule = (
  filename: string,
  sourceText: string,
  options?: ParserOptions,
) => { readonly errors: readonly unknown[]; readonly program: ESTree.Program };

interface CachedManifest {
  readonly fingerprint: string;
  readonly hasNext: boolean;
}

interface CachedLayout {
  readonly fingerprint: string;
  readonly overrides: boolean;
}

interface SegmentLocation {
  readonly appRoot: string;
  readonly kind: "default" | "layout" | "page" | "route";
}

const MANIFEST_CACHE = new Map<string, CachedManifest>();
const LAYOUT_CACHE = new Map<string, CachedLayout>();
let cachedParser: ParseModule | null | undefined;

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: 'Remove redundant `runtime = "nodejs"` from Next.js App Router segments.',
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      redundantRuntime:
        "Remove this export. Next.js App Router segments already run on Node.js by default, and Cache Components does not support the `runtime` export.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const resolved = resolve(context.cwd, context.filename);
        const location = segmentLocation(resolved);
        if (location === null || (location.kind !== "route" && hasAncestorRuntimeOverride(resolved, location))) return false;
      },
      ExportNamedDeclaration(statement): void {
        if (statement.parent.type !== "Program" || statement.declaration?.type !== "VariableDeclaration" || statement.declaration.kind !== "const") return;
        const { declarations } = statement.declaration;
        for (const { id, init } of declarations) {
          if (id.type !== "Identifier" || id.name !== "runtime" || staticString(init) !== "nodejs") continue;
          const fix = declarations.length === 1 ? removal(statement, context.sourceCode) : null;
          context.report({ node: id, messageId: "redundantRuntime", ...(fix !== null && { fix }) });
        }
      },
    };
  },
});

function segmentLocation(resolved: string): SegmentLocation | null {
  const match = SEGMENT_FILE.exec(resolved.slice(Math.max(resolved.lastIndexOf("/"), resolved.lastIndexOf("\\")) + 1));
  const kind = match?.groups?.["kind"];
  if (kind !== "route" && kind !== "page" && kind !== "layout" && kind !== "default") return null;

  const packageRoot = findNextPackageRoot(resolved);
  if (packageRoot === null) return null;

  const rel = relative(packageRoot, resolved).replaceAll("\\", "/");
  if (rel.startsWith("../") || rel === "..") return null;

  const parts = rel.split("/");
  const appIndex = findAppDirectoryIndex(packageRoot, parts);
  if (appIndex === -1) return null;

  const innerSegments = parts.slice(appIndex + 1, -1);
  if (innerSegments.some((segment) => segment.startsWith("_"))) return null;

  return { appRoot: join(packageRoot, ...parts.slice(0, appIndex + 1)), kind };
}

function findAppDirectoryIndex(packageRoot: string, parts: readonly string[]): number {
  if (parts[0] === "app") return 0;
  if (parts[0] === "src" && parts[1] === "app") return 1;
  const directories = parts.slice(0, -1);
  for (let i = 0; i < directories.length; i++) {
    if (directories[i] !== "app") continue;
    const appParentSegments = i > 0 && directories[i - 1] === "src" ? directories.slice(0, i - 1) : directories.slice(0, i);
    if (hasNextConfig(join(packageRoot, ...appParentSegments))) return i;
  }
  return -1;
}

function hasNextConfig(directory: string): boolean {
  return NEXT_CONFIG_FILES.some((file) => existsSync(join(directory, file)));
}

function findNextPackageRoot(resolved: string): string | null {
  let directory = dirname(resolved);
  while (true) {
    const manifestPath = join(directory, "package.json");
    if (existsSync(manifestPath)) return manifestHasNext(manifestPath) ? directory : null;
    const parent = dirname(directory);
    if (parent === directory) return null;
    directory = parent;
  }
}

function manifestHasNext(manifestPath: string): boolean {
  try {
    const stats = statSync(manifestPath);
    if (!stats.isFile()) return false;
    const fingerprint = `${stats.mtimeMs}:${stats.size}`;
    const cached = MANIFEST_CACHE.get(manifestPath);
    if (cached !== undefined && cached.fingerprint === fingerprint) return cached.hasNext;
    const parsed = JSON.parse(readFileSync(manifestPath, "utf8")) as Record<string, unknown>;
    const hasNext =
      hasDependency(parsed["dependencies"]) ||
      hasDependency(parsed["devDependencies"]) ||
      hasDependency(parsed["peerDependencies"]);
    MANIFEST_CACHE.set(manifestPath, { fingerprint, hasNext });
    return hasNext;
  } catch {
    return false;
  }
}

function hasDependency(section: unknown): boolean {
  return typeof section === "object" && section !== null && Object.hasOwn(section, "next");
}

function hasAncestorRuntimeOverride(resolvedFile: string, location: SegmentLocation): boolean {
  const appRoot = resolve(location.appRoot);
  const fileDir = dirname(resolvedFile);
  let directory = location.kind === "layout" ? dirname(fileDir) : fileDir;
  while (isInsideOrEqual(directory, appRoot)) {
    for (const candidate of LAYOUT_FILES) {
      const layoutPath = join(directory, candidate);
      if (existsSync(layoutPath) && layoutOverridesRuntime(layoutPath)) return true;
    }
    if (directory === appRoot) break;
    const parent = dirname(directory);
    if (parent === directory) break;
    directory = parent;
  }
  return false;
}

function isInsideOrEqual(candidate: string, root: string): boolean {
  const rel = relative(root, candidate);
  return rel === "" || (!rel.startsWith("..") && !isAbsolute(rel));
}

function layoutOverridesRuntime(layoutPath: string): boolean {
  try {
    const stats = statSync(layoutPath);
    if (!stats.isFile()) return false;
    const fingerprint = `${stats.mtimeMs}:${stats.size}`;
    const cached = LAYOUT_CACHE.get(layoutPath);
    if (cached !== undefined && cached.fingerprint === fingerprint) return cached.overrides;
    const source = readFileSync(layoutPath, "utf8");
    const overrides = source.includes("runtime") && parseLayoutOverridesRuntime({ layoutPath, source });
    LAYOUT_CACHE.set(layoutPath, { fingerprint, overrides });
    return overrides;
  } catch {
    return true;
  }
}

function parseLayoutOverridesRuntime({ layoutPath, source }: { readonly layoutPath: string; readonly source: string }): boolean {
  const parse = moduleParser();
  if (parse === null) return true;
  const parsed = parse(layoutPath, source, {
    preserveParens: false,
    ...(layoutPath.endsWith(".js") && { lang: "jsx" }),
  });
  if (parsed.errors.length > 0) return true;
  return programOverridesRuntime(parsed.program);
}

function moduleParser(): ParseModule | null {
  if (cachedParser !== undefined) return cachedParser;
  try {
    const loaded = createRequire(import.meta.url)("oxc-parser") as { parseSync: ParseModule };
    cachedParser = loaded.parseSync;
  } catch {
    cachedParser = null;
  }
  return cachedParser;
}

function programOverridesRuntime(program: ESTree.Program): boolean {
  for (const statement of program.body) {
    if (statement.type === "ExportAllDeclaration") {
      if (statement.exportKind !== "type" && statement.exported !== null && exportedName(statement.exported) === "runtime") return true;
      continue;
    }
    if (statement.type !== "ExportNamedDeclaration" || statement.exportKind === "type") continue;
    if (
      declarationOverridesRuntime(statement.declaration) ||
      statement.specifiers.some((specifier) => specifier.exportKind !== "type" && exportedName(specifier.exported) === "runtime")
    ) return true;
  }
  return false;
}

function declarationOverridesRuntime(declaration: ESTree.ExportNamedDeclaration["declaration"]): boolean {
  if (declaration === null) return false;
  if (declaration.type === "VariableDeclaration") {
    return declaration.declarations.some(
      (declarator) =>
        patternBindsName(declarator.id, "runtime") &&
        (declaration.kind !== "const" || declarator.id.type !== "Identifier" || staticString(declarator.init) !== "nodejs"),
    );
  }
  return (declaration.type === "FunctionDeclaration" || declaration.type === "ClassDeclaration") && declaration.id?.name === "runtime";
}

function patternBindsName(pattern: Node, target: string): boolean {
  switch (pattern.type) {
    case "Identifier":
      return pattern.name === target;
    case "ObjectPattern":
      return pattern.properties.some((property) =>
        property.type === "RestElement" ? patternBindsName(property.argument, target) : patternBindsName(property.value, target));
    case "ArrayPattern":
      return pattern.elements.some((element) => element !== null && patternBindsName(element, target));
    case "RestElement":
      return patternBindsName(pattern.argument, target);
    case "AssignmentPattern":
      return patternBindsName(pattern.left, target);
    default:
      return false;
  }
}

function exportedName(node: Node): string | null {
  if (node.type === "Identifier") return node.name;
  return node.type === "Literal" && typeof node.value === "string" ? node.value : null;
}

function removal(statement: ESTree.ExportNamedDeclaration, sourceCode: SourceCode): ((fixer: Fixer) => Fix) | null {
  const { text } = sourceCode;
  const [start, end] = statement.range;
  const lineStart = text.lastIndexOf("\n", start - 1) + 1;
  const lineBreak = /^[\t ]*(?:\r?\n|$)/u.exec(text.slice(end));
  const before = sourceCode.getTokenBefore(statement);
  const after = sourceCode.getTokenAfter(statement);
  const references = findVariable(sourceCode.getScope(statement), "runtime")?.references ?? [];
  if (lineBreak === null || text.slice(lineStart, start).trim() !== "" ||
      (before !== null && before.value !== ";" && after !== null && CONTINUES_LINE.test(after.value)) ||
      references.some((reference) => !reference.init) ||
      sourceCode.getCommentsInside(statement).length > 0 ||
      sourceCode.getCommentsBefore(statement).some((comment) => comment.loc.end.line >= statement.loc.start.line - 1)) return null;
  return (fixer) => fixer.removeRange([lineStart, end + lineBreak[0].length]);
}
