/** @fileoverview _module-bindings — decide whether a name stands for the same thing in two modules of one package. */

import { basename, dirname, isAbsolute, join, resolve } from "node:path";

import type { ESTree, Node } from "../types.js";
import { forEachOwnAstChild, isErasedExpression, isFunction, unwrapExpression } from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { relativeModulePath } from "./_relative-module.js";
import { fileFingerprint, isWithin, parseModuleSource, readSmallRegularFile, resolveAlias } from "./_shadcn-project.js";
import { type FunctionNode, isPlainName, patternNames, syntaxShape } from "./_syntax-shape.js";
import { NON_SCHEMA_METHODS } from "./_zod-schema.js";

const MUTATORS: ReadonlySet<string> = new Set([
  "add", "clear", "copyWithin", "delete", "fill", "pop", "push", "reverse", "set", "shift", "sort", "splice", "unshift",
]);
const OBJECT_READERS: ReadonlySet<string> = new Set(["entries", "hasOwn", "keys", "values"]);
const MAX_REEXPORTS = 4;
const TYPE_KEYS: ReadonlySet<string> = new Set(["returnType", "typeAnnotation", "typeArguments", "typeParameters"]);

type Binding =
  | { readonly kind: "import"; readonly source: string; readonly imported: string }
  | { readonly kind: "function"; readonly node: FunctionNode }
  | { readonly kind: "constant"; readonly node: ESTree.Expression }
  | { readonly kind: "other" };

export interface ModuleBindings {
  readonly path: string;
  readonly packageRoot: string;
  readonly text: string;
  readonly program: ESTree.Program;
  readonly byName: ReadonlyMap<string, Binding>;
  /** Exported name to local name. */
  readonly exports: ReadonlyMap<string, string>;
  /** Names whose object the module changes or hands to other code; read on first use. */
  escaped: ReadonlySet<string> | null;
}

/** What happens to a value: its members are read, it is used as a whole, or it is changed. */
type Use = "changed" | "read" | "whole";

const importTargets = new Map<string, string>();
const modules = new Map<string, { readonly fingerprint: string; readonly module: ModuleBindings | null }>();

export function moduleBindings(module: Pick<ModuleBindings, "packageRoot" | "path" | "program" | "text">): ModuleBindings {
  const byName = new Map<string, Binding>();
  const exports = new Map<string, string>();
  for (const statement of module.program.body) {
    if (statement.type === "ImportDeclaration") {
      for (const specifier of statement.specifiers) {
        byName.set(specifier.local.name, { kind: "import", source: statement.source.value, imported: importedName(specifier) });
      }
    } else {
      for (const [exported, local] of bindStatement(statement, byName)) exports.set(exported, local);
    }
  }
  return { ...module, byName, exports, escaped: null };
}

/** Binds what a statement declares and returns its exports as `[exported name, local name]`. */
function bindStatement(statement: ESTree.Statement, byName: Map<string, Binding>): [string, string][] {
  if (statement.type === "ExportDefaultDeclaration") {
    const { declaration } = statement;
    const names = declaration.type === "Identifier" ? [declaration.name] : bindDeclaration(declaration, byName);
    return names.map((name) => ["default", name]);
  }
  if (statement.type !== "ExportNamedDeclaration") {
    bindDeclaration(statement, byName);
    return [];
  }
  if (statement.declaration !== null) return bindDeclaration(statement.declaration, byName).map((name) => [name, name]);
  return statement.source !== null ? [] : statement.specifiers.flatMap(({ local, exported }): [string, string][] =>
    local.type === "Identifier" && exported.type === "Identifier" ? [[exported.name, local.name]] : []);
}

function importedName(specifier: ESTree.ImportDeclaration["specifiers"][number]): string {
  switch (specifier.type) {
    case "ImportSpecifier":
      return importSpecifierName(specifier);
    case "ImportDefaultSpecifier":
      return "default";
    case "ImportNamespaceSpecifier":
      return "*";
  }
}

function bindDeclaration(statement: Node, byName: Map<string, Binding>): readonly string[] {
  switch (statement.type) {
    case "FunctionDeclaration":
      if (statement.id === null) return [];
      byName.set(statement.id.name, { kind: "function", node: statement });
      return [statement.id.name];
    case "ClassDeclaration":
    case "TSDeclareFunction":
    case "TSEnumDeclaration":
    case "TSImportEqualsDeclaration":
    case "TSModuleDeclaration":
      if (statement.id?.type !== "Identifier") return [];
      byName.set(statement.id.name, { kind: "other" });
      return [statement.id.name];
    case "VariableDeclaration":
      return statement.declarations.flatMap(({ id, init }) => {
        const names = patternNames(id);
        for (const name of names) byName.set(name, statement.kind === "const" && id.type === "Identifier" && init !== null ? valueBinding(init) : { kind: "other" });
        return names;
      });
    default:
      return [];
  }
}

function valueBinding(init: ESTree.Expression): Binding {
  return isFunction(init) ? { kind: "function", node: init } : { kind: "constant", node: init };
}

/** Whether two pieces of code agree and every name they take from their modules stands for the same thing. */
export function sameCode(
  left: { readonly node: Node; readonly module: ModuleBindings },
  right: { readonly node: Node; readonly module: ModuleBindings },
  assumed = new Set<string>(),
): boolean {
  const { movable, names, text } = syntaxShape(left.node);
  return movable && text === syntaxShape(right.node).text &&
    [...names].every((name) => sameMeaning(name, [left.module, right.module], assumed));
}

function sameMeaning(name: string, [left, right]: readonly [ModuleBindings, ModuleBindings], assumed: Set<string>): boolean {
  if (assumed.has(name)) return true;
  assumed.add(name);
  const ours = left.byName.get(name);
  const theirs = right.byName.get(name);
  if (ours === undefined || theirs === undefined) return ours === theirs;
  if (ours.kind === "import") {
    return theirs.kind === "import"
      ? ours.imported === theirs.imported && importTarget(left, ours.source) === importTarget(right, theirs.source)
      : importsFrom(left, ours, right, name);
  }
  if (theirs.kind === "import") return importsFrom(right, theirs, left, name);
  if (ours.kind === "other" || theirs.kind === "other") return false;
  return (ours.kind === "function" || isFixedValue(ours.node, left, name) && isFixedValue(theirs.node, right, name)) &&
    sameCode({ node: ours.node, module: left }, { node: theirs.node, module: right }, assumed);
}

function importsFrom(module: ModuleBindings, binding: Extract<Binding, { kind: "import" }>, owner: ModuleBindings, name: string): boolean {
  return owner.exports.get(binding.imported) === name && importTarget(module, binding.source) === owner.path;
}

/** The function that an import names, when another module of the same package declares and exports it. */
export function importedFunction(
  from: Pick<ModuleBindings, "packageRoot" | "path">,
  { source, imported }: { readonly source: string; readonly imported: string },
): { readonly node: FunctionNode; readonly module: ModuleBindings } | null {
  const module = importedModule(from, source);
  const binding = module?.byName.get(module.exports.get(imported) ?? "");
  return module !== null && binding?.kind === "function" ? { node: binding.node, module } : null;
}

// The constant expression that an import names, when another module of the same package declares and exports it.
export function importedConstant(
  from: Pick<ModuleBindings, "packageRoot" | "path">,
  { source, imported }: { readonly source: string; readonly imported: string },
): { readonly node: ESTree.Expression; readonly module: ModuleBindings } | null {
  const found = exportedValue(importedModule(from, source), imported);
  return found !== null && found.node.type !== "Program" && !isFunction(found.node)
    ? { node: found.node as ESTree.Expression, module: found.module }
    : null;
}

function importedModule(from: Pick<ModuleBindings, "packageRoot" | "path">, source: string): ModuleBindings | null {
  const path = importTarget(from, source);
  return isAbsolute(path) && isWithin(from.packageRoot, path) ? readModule(path, from.packageRoot) : null;
}

/** A function or constant with the module that declares it; a whole program stands for a namespace import. */
export interface ModuleValue { readonly node: Node; readonly module: ModuleBindings; }

/** What a name at the top of a module stands for, followed through imports of the same package. */
export function moduleValue(module: ModuleBindings, name: string, hops = 0): ModuleValue | null {
  const binding = module.byName.get(name);
  if (binding?.kind !== "import") return binding === undefined || binding.kind === "other" ? null : { node: binding.node, module };
  const target = importedModule(module, binding.source);
  if (binding.imported === "*") return target === null ? null : { node: target.program, module: target };
  return exportedValue(target, binding.imported, hops + 1);
}

/** What `name` stands for in a namespace import or in a const object, also a frozen one. */
export function memberValue({ node, module }: ModuleValue, name: string): ModuleValue | null {
  if (node.type === "Program") return exportedValue(module, name);
  const value = unwrapExpression(node);
  const isFrozen = value.type === "CallExpression" && value.callee.type === "MemberExpression" && isNamed(value.callee.object, "Object") && isNamed(value.callee.property, "freeze");
  const object = unwrapExpression(isFrozen ? value.arguments[0] ?? value : value);
  const property = object.type === "ObjectExpression" ? object.properties.find((entry) => getPropertyName(entry) === name) : undefined;
  return property?.type === "Property" ? { node: property.value, module } : null;
}

// Follows `export { a as b } from` and `export * from` too.
function exportedValue(module: ModuleBindings | null, name: string, hops = 0): ModuleValue | null {
  if (module === null || hops > MAX_REEXPORTS) return null;
  const local = module.exports.get(name);
  if (local !== undefined) return moduleValue(module, local, hops);
  for (const statement of module.program.body) {
    const original = reexportedName(statement, name);
    const source = original !== null && "source" in statement ? statement.source : null;
    const found = original === null || source === null ? null : exportedValue(importedModule(module, source.value), original, hops + 1);
    if (found !== null) return found;
  }
  return null;
}

function reexportedName(statement: ESTree.Statement, name: string): string | null {
  if (statement.type === "ExportAllDeclaration") return statement.exported === null ? name : null;
  const specifier = statement.type === "ExportNamedDeclaration" ? statement.specifiers.find(({ exported }) => isNamed(exported, name)) : undefined;
  return specifier?.local.type === "Identifier" ? specifier.local.name : null;
}

function readModule(path: string, packageRoot: string): ModuleBindings | null {
  const fingerprint = fileFingerprint(path);
  const cached = modules.get(path);
  if (cached?.fingerprint === fingerprint) return cached.module;
  const text = readSmallRegularFile(path);
  const program = text === null ? null : parseModuleSource({ path, source: text, options: { lang: path.endsWith("x") ? "tsx" : "ts", preserveParens: false } });
  const module = text === null || program === null ? null : moduleBindings({ path, packageRoot, program, text });
  modules.set(path, { fingerprint, module });
  return module;
}

/** The file a specifier names, or the specifier itself when it names a package. */
export function importTarget(module: Pick<ModuleBindings, "packageRoot" | "path">, specifier: string): string {
  const relative = specifier.startsWith(".");
  const key = JSON.stringify([relative ? dirname(module.path) : module.packageRoot, specifier]);
  let target = importTargets.get(key);
  if (target === undefined) {
    const path = relative ? resolve(dirname(module.path), specifier) : resolveAlias(module.packageRoot, specifier);
    target = path === null ? specifier : relativeModulePath(join(dirname(path), "importer.ts"), `./${basename(path)}`) ?? path;
    importTargets.set(key, target);
  }
  return target;
}

/** A literal, a collection of literals nobody changes, an `Intl` object or a Zod schema. Anything else may hold state of its own module. */
function isFixedValue(init: ESTree.Expression, module: ModuleBindings, name: string): boolean {
  const node = unwrapExpression(init);
  if (isIntl(node) || isZodSchema(node, module) || isPrimitive(node)) return true;
  if (!isPrimitiveCollection(node) || !isAsConst(init) && [...module.exports.values()].includes(name)) return false;
  module.escaped ??= escapedNames(module.program);
  return !module.escaped.has(name);
}

function isAsConst(node: ESTree.Expression): boolean {
  return node.type === "TSAsExpression" && node.typeAnnotation.type === "TSTypeReference" &&
    node.typeAnnotation.typeName.type === "Identifier" && node.typeAnnotation.typeName.name === "const";
}

function isPrimitive(wrapped: Node): boolean {
  const node = unwrapExpression(wrapped);
  switch (node.type) {
    case "Identifier":
      return true;
    case "Literal":
      return !("regex" in node) || !/[gy]/u.test(node.regex.flags);
    case "TemplateLiteral":
      return node.expressions.every(isPrimitive);
    case "UnaryExpression":
      return isPrimitive(node.argument);
    case "BinaryExpression":
      return isPrimitive(node.left) && isPrimitive(node.right);
    default:
      return false;
  }
}

function isPrimitiveCollection(node: Node): boolean {
  switch (node.type) {
    case "ArrayExpression":
      return isPrimitiveList(node);
    case "ObjectExpression":
      return node.properties.every((property) => property.type === "Property" && !property.computed && isPrimitive(property.value));
    case "NewExpression": {
      const isMap = isNamed(node.callee, "Map");
      return (isMap || isNamed(node.callee, "Set")) && node.arguments.every((argument) =>
        isPrimitive(argument) || argument.type === "ArrayExpression" &&
          (isMap ? argument.elements.every((entry) => entry !== null && isPrimitiveList(entry)) : isPrimitiveList(argument)));
    }
    default:
      return false;
  }
}

function isPrimitiveList(node: Node): boolean {
  return node.type === "ArrayExpression" && node.elements.every((element) => element !== null && isPrimitive(element));
}

function isNamed(node: Node, name: string): boolean {
  return node.type === "Identifier" && node.name === name;
}

function isIntl(node: Node): boolean {
  return node.type === "NewExpression" && node.callee.type === "MemberExpression" &&
    node.callee.object.type === "Identifier" && node.callee.object.name === "Intl" && node.arguments.every((argument) => isPrimitive(argument) || isPrimitiveCollection(argument));
}

function isZodSchema(node: Node, module: ModuleBindings): boolean {
  let root = node;
  while (root.type === "CallExpression" || root.type === "MemberExpression") {
    if (root.type === "MemberExpression" && (root.property.type !== "Identifier" || NON_SCHEMA_METHODS.has(root.property.name) || root.property.name === "registry")) return false;
    root = root.type === "CallExpression" ? root.callee : root.object;
  }
  const binding = node.type === "CallExpression" && root.type === "Identifier" ? module.byName.get(root.name) : undefined;
  return binding?.kind === "import" && isZodModule(binding.source);
}

function escapedNames(program: ESTree.Program): Set<string> {
  const names = new Set<string>();
  const pending: [Node, Use][] = [[program, "whole"]];
  for (let next = pending.pop(); next !== undefined; next = pending.pop()) {
    const [node, use] = next;
    if (node.type === "Identifier") {
      if (use !== "read") names.add(node.name);
      continue;
    }
    if (node.type === "ImportDeclaration" || node.type === "ExportNamedDeclaration" && node.declaration === null) continue;
    forEachOwnAstChild(node, (child) => { pending.push([child, useOf(child, node, use)]); }, (key) =>
      !TYPE_KEYS.has(key) && !isPlainName(node, key) && !(key === "id" && node.type === "VariableDeclarator" && node.id.type === "Identifier"));
  }
  return names;
}

function useOf(child: Node, parent: Node, use: Use): Use {
  if (parent.type === "MemberExpression" && parent.object === child) return use === "changed" ? "changed" : "read";
  if (isErasedExpression(parent) || use === "changed" && isTargetPart(child, parent)) return use;
  if (isChanged(child, parent)) return "changed";
  return isOnlyRead(child, parent) ? "read" : "whole";
}

/** `rows[0]` in `[rows[0]] = next` or `({ id: rows[0] } = next)`. */
function isTargetPart(child: Node, pattern: Node): boolean {
  switch (pattern.type) {
    case "ArrayPattern":
    case "ObjectPattern":
    case "RestElement":
      return true;
    case "AssignmentPattern":
      return pattern.left === child;
    case "Property":
      return pattern.value === child;
    default:
      return false;
  }
}

function isChanged(child: Node, parent: Node): boolean {
  switch (parent.type) {
    case "AssignmentExpression":
    case "ForInStatement":
    case "ForOfStatement":
      return parent.left === child;
    case "UpdateExpression":
      return true;
    case "UnaryExpression":
      return parent.operator === "delete";
    case "CallExpression":
      return parent.callee === child && isMutatorCall(child);
    default:
      return false;
  }
}

function isOnlyRead(child: Node, parent: Node): boolean {
  switch (parent.type) {
    case "CallExpression":
      return parent.callee !== child && isObjectReader(parent.callee);
    case "SpreadElement":
      return true;
    case "ForOfStatement":
      return parent.right === child;
    case "BinaryExpression":
      return parent.operator === "in" && parent.right === child;
    default:
      return false;
  }
}

function isMutatorCall(callee: Node): boolean {
  return callee.type === "MemberExpression" && (callee.computed || callee.property.type === "Identifier" && MUTATORS.has(callee.property.name));
}

function isObjectReader(callee: Node): boolean {
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Object" &&
    callee.property.type === "Identifier" && OBJECT_READERS.has(callee.property.name);
}
