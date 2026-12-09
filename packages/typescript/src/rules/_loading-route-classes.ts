/** @fileoverview _loading-route-classes — collect JSX class lists from one route segment and its direct imports. */

import { existsSync } from "node:fs";
import { basename, dirname, extname, join, relative, resolve } from "node:path";

import type { ESTree, Node } from "../types.js";
import { forEachOwnAstChild } from "../utils/ast.js";
import { fullyStaticClasses, jsxClassName } from "../utils/jsx-class-names.js";

import { fileFingerprint, findPackageRoot, findShadcnProject, isWithin, parsedProjectModule, realpathOrOriginal, resolveAlias } from "./_shadcn-project.js";

const ROUTE_MODULES = ["page", "layout", "default"] as const;
const SCRIPT_EXTENSIONS: readonly string[] = [".tsx", ".jsx", ".ts", ".js"];
const SHARED_MODULE_PATH = /(?:^|[/\\])(?:components[/\\]ui|node_modules)(?:[/\\]|$)/u;
const LOADING_MODULE = /^loading\.[jt]sx?$/u;
const MODULE_ANALYSES = new Map<string, ModuleAnalysis>();

interface ClassList {
  readonly key: string;
  readonly count: number;
}

interface ModuleAnalysis {
  readonly fingerprint: string;
  readonly classes: readonly ClassList[];
  readonly imports: readonly string[];
}

export function routeClassList(node: ESTree.JSXOpeningElement): ClassList | null {
  if (node.name.type !== "JSXIdentifier" || !/^[a-z]/u.test(node.name.name)) return null;
  const tokens = [...new Set(fullyStaticClasses(jsxClassName(node)))].sort();
  return tokens.length === 0 ? null : { key: tokens.join(" "), count: tokens.length };
}

export function routeClassSources(filename: string, minimumClasses: number): ReadonlyMap<string, string> {
  const segment = dirname(filename);
  const root = findPackageRoot(segment);
  if (root === null) return new Map();
  const packageRoot = realpathOrOriginal(root);
  const uiRoot = findShadcnProject(filename)?.uiRoot ?? null;
  const routeFiles = ROUTE_MODULES.flatMap((stem) =>
    SCRIPT_EXTENSIONS.map((extension) => join(segment, stem + extension)).filter(existsSync).slice(0, 1));
  const matches = new Map<string, string>();
  const imports = new Set<string>();
  for (const file of routeFiles) {
    const absolute = realpathOrOriginal(file);
    if (!isWithin(packageRoot, absolute)) continue;
    const analysis = analyzeModule(absolute);
    if (analysis === null) return new Map();
    addClassSources(matches, analysis, relative(segment, file), minimumClasses);
    for (const specifier of analysis.imports) {
      const path = appImport(file, specifier, packageRoot, uiRoot);
      if (path !== null) imports.add(path);
    }
  }
  for (const path of imports) {
    const analysis = analyzeModule(path);
    if (analysis !== null) addClassSources(matches, analysis, relative(segment, path), minimumClasses);
  }
  return matches;
}

function addClassSources(matches: Map<string, string>, analysis: ModuleAnalysis, file: string, minimum: number): void {
  for (const { key, count } of analysis.classes) {
    if (count >= minimum && !matches.has(key)) matches.set(key, file.replaceAll("\\", "/"));
  }
}

function appImport(file: string, specifier: string, root: string, uiRoot: string | null): string | null {
  const base = specifier.startsWith(".") ? resolve(dirname(file), specifier) : resolveAlias(root, specifier);
  if (base === null || !isWithin(root, base)) return null;
  const candidates = SCRIPT_EXTENSIONS.includes(extname(base)) ? [base] :
    SCRIPT_EXTENSIONS.flatMap((extension) => [base + extension, join(base, "index" + extension)]);
  const found = candidates.find(existsSync);
  if (found === undefined) return null;
  const path = realpathOrOriginal(found);
  if (!isWithin(root, path) || (uiRoot !== null && isWithin(uiRoot, path)) ||
    SHARED_MODULE_PATH.test(path) || LOADING_MODULE.test(basename(path))) return null;
  return path;
}

function analyzeModule(path: string): ModuleAnalysis | null {
  const fingerprint = fileFingerprint(path);
  const cached = MODULE_ANALYSES.get(path);
  if (cached?.fingerprint === fingerprint) return cached;
  const program = parsedProjectModule(path);
  if (program === null) return null;
  const imports = program.body.flatMap((statement) =>
    statement.type === "ImportDeclaration" && statement.importKind !== "type" &&
    statement.specifiers.some((specifier) => specifier.type !== "ImportSpecifier" || specifier.importKind !== "type")
      ? [statement.source.value] : []);
  const classes: ClassList[] = [];
  collectClasses(program, classes);
  const facts = { fingerprint, classes, imports };
  MODULE_ANALYSES.set(path, facts);
  return facts;
}

function collectClasses(node: Node, classes: ClassList[]): void {
  if (node.type === "JSXOpeningElement") {
    const list = routeClassList(node);
    if (list !== null) classes.push(list);
  }
  forEachOwnAstChild(node, (child) => { collectClasses(child, classes); });
}
