/** @fileoverview _relative-module — read the top-level bindings of a relatively imported module without type information. */

import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";

import type { ESTree, Node } from "../types.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isZodModule } from "../utils/zod.js";
import { fileFingerprint, parseModuleSource, parsedProjectModule, readSmallRegularFile } from "./_shadcn-project.js";

const SOURCE_EXTENSIONS = [".ts", ".tsx", ".mts", ".js", ".jsx", ".mjs"] as const;

export interface ModuleImport {
  readonly path: string;
  readonly imported: string;
}

export interface RelativeModule {
  readonly path: string;
  /** Local names bound to a Zod namespace import. */
  readonly zodNames: ReadonlySet<string>;
  /** Initializers of top-level `const` declarations by local name. */
  readonly constants: ReadonlyMap<string, Node>;
  /** Top-level `const` declarations that carry an explicit type annotation on their binding identifier. */
  readonly annotatedConstants: ReadonlySet<string>;
  /** Exported name to local name, or to the module it re-exports from. */
  readonly exports: ReadonlyMap<string, string | ModuleImport>;
  /** Local names imported from other relative modules. */
  readonly imports: ReadonlyMap<string, ModuleImport>;
  /** The name of a named function or class declared as the default export. */
  readonly defaultName: string | null;
}

const modules = new Map<string, { readonly fingerprint: string; readonly module: RelativeModule | null }>();
const defaultNames = new Map<string, { readonly fingerprint: string; readonly name: string | null }>();

/** The source file a relative specifier names, trying TypeScript sources for `.js` specifiers and `index` files. */
export function relativeModulePath(fromFile: string, specifier: string): string | null {
  if (!specifier.startsWith("./") && !specifier.startsWith("../")) return null;
  const base = resolve(dirname(fromFile), specifier);
  const stem = base.replace(/\.(?:[cm]?js|jsx)$/u, "");
  const candidates = [
    ...(stem === base ? [] : SOURCE_EXTENSIONS.map((extension) => stem + extension)),
    ...SOURCE_EXTENSIONS.map((extension) => base + extension),
    ...SOURCE_EXTENSIONS.map((extension) => resolve(base, `index${extension}`)),
  ];
  return candidates.find((candidate) => existsSync(candidate)) ?? null;
}

export function relativeModule(path: string): RelativeModule | null {
  const fingerprint = fileFingerprint(path);
  const cached = modules.get(path);
  if (cached?.fingerprint === fingerprint) return cached.module;
  const program = parsedProjectModule(path);
  const module = program === null ? null : readModule(path, program);
  modules.set(path, { fingerprint, module });
  return module;
}

/** Fast lookup of a module's named default export without resolving its imports or loading `oxc-parser` unnecessarily. */
export function relativeModuleDefaultName(path: string): string | null {
  const fingerprint = fileFingerprint(path);
  const fullCached = modules.get(path);
  if (fullCached?.fingerprint === fingerprint) return fullCached.module?.defaultName ?? null;
  const cached = defaultNames.get(path);
  if (cached?.fingerprint === fingerprint) return cached.name;
  const source = readSmallRegularFile(path);
  let name: string | null = null;
  if (source !== null && source.includes("default") && (source.includes("function") || source.includes("class"))) {
    const program = parseModuleSource({ path, source });
    if (program !== null) {
      for (const statement of program.body) {
        if (statement.type === "ExportDefaultDeclaration") name = declaredName(statement.declaration);
      }
    }
  }
  defaultNames.set(path, { fingerprint, name });
  return name;
}

interface MutableModule {
  readonly path: string;
  readonly zodNames: Set<string>;
  readonly constants: Map<string, Node>;
  readonly annotatedConstants: Set<string>;
  readonly exports: Map<string, string | ModuleImport>;
  readonly imports: Map<string, ModuleImport>;
  defaultName: string | null;
}

function readModule(path: string, program: ESTree.Program): RelativeModule {
  const module: MutableModule = {
    path,
    zodNames: new Set(),
    constants: new Map(),
    annotatedConstants: new Set(),
    exports: new Map(),
    imports: new Map(),
    defaultName: null,
  };
  for (const statement of program.body) {
    if (statement.type === "ImportDeclaration") readImport(module, statement);
    else if (statement.type === "VariableDeclaration") readConstants(module, statement, false);
    else if (statement.type === "ExportNamedDeclaration") readNamedExport(module, statement);
    else if (statement.type === "ExportDefaultDeclaration") module.defaultName = declaredName(statement.declaration);
  }
  return module;
}

function readImport(module: MutableModule, statement: ESTree.ImportDeclaration): void {
  const source = statement.source.value;
  if (statement.importKind === "type") return;
  if (isZodModule(source)) {
    for (const specifier of statement.specifiers) {
      if (specifier.type !== "ImportSpecifier" || importSpecifierName(specifier) === "z") module.zodNames.add(specifier.local.name);
    }
    return;
  }
  const target = relativeModulePath(module.path, source);
  for (const specifier of statement.specifiers) {
    if (target !== null && specifier.type === "ImportSpecifier" && specifier.importKind !== "type")
      module.imports.set(specifier.local.name, { path: target, imported: importSpecifierName(specifier) });
  }
}

function readConstants(module: MutableModule, declaration: ESTree.Declaration | null, exported: boolean): void {
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return;
  for (const { id, init } of declaration.declarations) {
    if (id.type !== "Identifier" || init === null) continue;
    module.constants.set(id.name, init);
    if (id.typeAnnotation != null) module.annotatedConstants.add(id.name);
    if (exported) module.exports.set(id.name, id.name);
  }
}

function readNamedExport(module: MutableModule, statement: ESTree.ExportNamedDeclaration): void {
  if (statement.exportKind === "type") return;
  readConstants(module, statement.declaration, true);
  const target = statement.source === null ? null : relativeModulePath(module.path, statement.source.value);
  for (const specifier of statement.specifiers) {
    if (specifier.exportKind === "type" || specifier.exported.type !== "Identifier" || specifier.local.type !== "Identifier") continue;
    if (statement.source === null) module.exports.set(specifier.exported.name, specifier.local.name);
    else if (target !== null) module.exports.set(specifier.exported.name, { path: target, imported: specifier.local.name });
  }
}

function declaredName(declaration: ESTree.ExportDefaultDeclaration["declaration"]): string | null {
  return (declaration.type === "FunctionDeclaration" || declaration.type === "ClassDeclaration") && declaration.id !== null ? declaration.id.name : null;
}
