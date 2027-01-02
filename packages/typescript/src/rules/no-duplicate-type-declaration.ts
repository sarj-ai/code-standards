/**
 * @fileoverview no-duplicate-type-declaration — one named type shape, one declaration.
 *
 * A module that copies another module's interface, object type, literal union or Zod schema under the same name
 * keeps two definitions of one domain shape, and the copies drift apart when only one is edited. The rule indexes
 * module-level declarations under the Oxlint working directory and reports a declaration whose name and body repeat
 * one in another production module, unless it is the one exported declaration among the copies.
 */

import { existsSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { forEachOwnAstChild } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { canImport } from "./_can-import.js";
import {
  candidatePaths,
  DECLARATION_FILE,
  type DeclarationIndex,
  declarationIndex,
  lineOf,
  parsedCandidate,
  SOURCE_FILE,
} from "./_declaration-index.js";
import { findPackageRoot, isWithin, parseModuleSource, resolveAlias } from "./_shadcn-project.js";

const NAME = "no-duplicate-type-declaration";
const TYPE_OR_INTERFACE_NAME = /\b(interface|type)(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\r\n\u2028\u2029]*(?![^\r\n\u2028\u2029]))+([A-Za-z_$][\w$]*)/gu;
const CONST_NAME = /\bconst(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\r\n\u2028\u2029]*(?![^\r\n\u2028\u2029]))+([A-Za-z_$][\w$]*)/gu;
const HAS_ZOD_SHAPE = /\bz(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\r\n]*(?![^\r\n]))*\.\s*(?:object|strictObject|looseObject|discriminatedUnion|union|enum|tuple)\b|\bbrand\b/u;
const COMMENT_RE = /\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*/gu;
const IDENTIFIER_TOKEN = /[A-Za-z_$][\w$]*/gu;
const ZOD_SHAPES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject", "discriminatedUnion", "union", "enum", "tuple"]);
const MIN_MEMBERS = 2;
const MODULE_EXTENSION = /(?:\.d)?\.[cm]?[jt]sx?$/u;
const INDEX_SUFFIX = /\/index$/u;
const ALIAS_EXTENSIONS = [".ts", ".tsx", ".mts", ".cts", ".d.ts", ".js", ".jsx", ".mjs", ".cjs"] as const;
const INDEX_EXTENSIONS = [".ts", ".tsx", ".d.ts", ".js"] as const;
const EMPTY_NAMES: ReadonlySet<string> = new Set();

type DeclarationKind = "interface" | "type" | "schema";
type Namespace = "type" | "value";
type BindingSpaces = "type" | "value" | "both";

interface BodyTokens {
  readonly identifiers: readonly string[];
  readonly strings: readonly string[];
}

interface ImportTarget {
  readonly module: string;
  readonly imported: string;
}

interface BindingNode {
  readonly node: ESTree.Node;
  readonly prefix: string;
}

interface Binding {
  importTarget: ImportTarget | null;
  readonly nodes: BindingNode[];
}

interface ModuleScope {
  readonly path: string;
  readonly root: string;
  readonly moduleKey: string;
  readonly text: string;
  readonly types: ReadonlyMap<string, Binding>;
  readonly values: ReadonlyMap<string, Binding>;
  readonly exportedTypes: ReadonlyMap<string, string>;
  readonly exportedValues: ReadonlyMap<string, string>;
}

interface SourceLocation {
  readonly path: string;
  readonly root: string;
}

interface References {
  readonly types: Set<string>;
  readonly values: Set<string>;
  readonly importTypes: string[];
}

interface ShadowScope {
  readonly types: ReadonlySet<string>;
  readonly values: ReadonlySet<string>;
}

interface Declaration {
  readonly path: string;
  readonly kind: DeclarationKind;
  readonly name: string;
  readonly key: string;
  readonly exported: boolean;
  readonly line: number;
  readonly node: ESTree.Node;
  readonly body: ESTree.Node;
  readonly scope: ModuleScope;
}

type TypeIndex = DeclarationIndex<readonly Declaration[]>;

const indexes = new Map<string, TypeIndex>();

/** The module-level type, interface and Zod schema declarations of `program` that carry at least two members. */
function declarations(
  program: ESTree.Program,
  text: string,
  location: SourceLocation,
  include?: (kind: DeclarationKind, name: string) => boolean,
): Declaration[] {
  let localExports: Set<string> | undefined;
  for (const statement of program.body) {
    if (statement.type !== "ExportNamedDeclaration" || statement.source !== null) continue;
    for (const specifier of statement.specifiers) {
      if (specifier.local.type === "Identifier") (localExports ??= new Set()).add(specifier.local.name);
    }
  }

  const found: Declaration[] = [];
  let scope: ModuleScope | undefined;
  for (const statement of program.body) {
    const exported = statement.type === "ExportNamedDeclaration";
    const declaration = exported ? statement.declaration : statement;
    if (declaration === null) continue;
    for (const [name, kind, body, node] of shapes(declaration)) {
      if (include?.(kind, name) === false) continue;
      scope ??= buildModuleScope(program, text, location);
      found.push({
        path: location.path,
        kind,
        name,
        key: JSON.stringify([kind, name, normalize(body, text)]),
        exported: exported || localExports?.has(name) === true,
        line: lineOf(text, node.start),
        node,
        body,
        scope,
      });
    }
  }
  return found;
}

/** `[name, kind, body, name node]` of each shape declared by a module-level statement. */
function shapes(statement: ESTree.Node): [string, DeclarationKind, ESTree.Node, ESTree.Node][] {
  if (statement.type === "TSInterfaceDeclaration") {
    return statement.body.body.length >= MIN_MEMBERS ? [[statement.id.name, "interface", statement, statement.id]] : [];
  }
  if (statement.type === "TSTypeAliasDeclaration") {
    return isTypeShape(statement.typeAnnotation) ? [[statement.id.name, "type", statement, statement.id]] : [];
  }
  if (statement.type !== "VariableDeclaration" || statement.kind !== "const") return [];
  return statement.declarations.flatMap((item): [string, DeclarationKind, ESTree.Node, ESTree.Node][] =>
    item.id.type === "Identifier" && item.init !== null && isZodShape(item.init) ? [[item.id.name, "schema", item.init, item.id]] : []
  );
}

function isTypeShape(type: ESTree.TSType): boolean {
  if (type.type === "TSTypeLiteral") return type.members.length >= MIN_MEMBERS;
  if (type.type !== "TSUnionType" || type.types.length < MIN_MEMBERS) return false;
  return isLiteralUnion(type) || type.types.some((member) => member.type === "TSTypeLiteral" && member.members.length >= MIN_MEMBERS);
}

/** `z.object({...})`, `z.enum([...])` and the other compound Zod factories, optionally followed by method calls, or any schema with a named brand. */
function isZodShape(expression: ESTree.Expression): boolean {
  let current: ESTree.Node = expression;
  let branded = false;
  while (current.type === "CallExpression" && current.callee.type === "MemberExpression") {
    const object: ESTree.Node = current.callee.object;
    const property: ESTree.Node = current.callee.property;
    if (object.type === "Identifier" && object.name === "z" && property.type === "Identifier") {
      return branded || ZOD_SHAPES.has(property.name) && current.arguments.some(hasMembers);
    }
    branded ||= property.type === "Identifier" && property.name === "brand" && current.typeArguments?.params[0]?.type === "TSLiteralType";
    current = object;
  }
  return false;
}

function hasMembers(argument: ESTree.Node): boolean {
  if (argument.type === "ObjectExpression") return argument.properties.length >= MIN_MEMBERS;
  return argument.type === "ArrayExpression" && argument.elements.length >= MIN_MEMBERS;
}

/** Preserve literal boundaries and values while normalizing formatting in the gaps between them. */
function normalize(body: ESTree.Node, source: string) {
  if (body.type === "TSTypeAliasDeclaration" && body.typeAnnotation.type === "TSUnionType" && isLiteralUnion(body.typeAnnotation)) {
    return normalizeLiteralUnion(body, body.typeAnnotation, source);
  }
  return normalizeSource(body, source);
}

// Whether every arm of a union type is a literal type.
function isLiteralUnion(type: ESTree.TSUnionType): boolean {
  return type.types.every((member) => member.type === "TSLiteralType");
}

// Canonicalize literal union aliases independently of member order and duplicates while keeping header identity.
function normalizeLiteralUnion(
  declaration: ESTree.TSTypeAliasDeclaration,
  union: ESTree.TSUnionType,
  source: string,
) {
  const parameters = declaration.typeParameters === null ? null : normalizeSource(declaration.typeParameters, source);
  const members = [...new Set(union.types.map((member) => JSON.stringify(normalizeSource(member, source))))].sort();
  return [declaration.declare, parameters, members];
}

function normalizeSource(body: ESTree.Node, source: string) {
  const literals: { start: number; end: number; value: readonly (string | boolean)[] }[] = [];
  const pending: ESTree.Node[] = [body];
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    if (node.type === "Literal" && "regex" in node) {
      literals.push({ start: node.start, end: node.end, value: ["regexp", node.regex.pattern, node.regex.flags] });
    } else if (node.type === "Literal" && typeof node.value === "string") {
      literals.push({ start: node.start, end: node.end, value: ["string", node.value] });
    } else if (node.type === "TemplateElement") {
      literals.push({ start: node.start, end: node.end, value: ["template", node.value.raw, node.tail] });
    } else if (node.type === "JSXText") {
      literals.push({ start: node.start, end: node.end, value: ["jsx", node.raw ?? node.value] });
    } else {
      forEachOwnAstChild(node, (child) => { pending.push(child); });
    }
  }

  literals.sort((left, right) => left.start - right.start);
  let offset = body.start;
  const parts = literals.map(({ start, end, value }) => {
    const gap = normalizeFormatting(source.slice(offset, start));
    offset = end;
    return [gap, value];
  });
  const tail = source.slice(offset, body.end);
  return [parts, normalizeFormatting(body.type === "TSTypeAliasDeclaration" ? tail.replace(/;\s*$/u, "") : tail)];
}

function normalizeFormatting(text: string): string {
  return text
    .replaceAll(/\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*/gu, "")
    .replaceAll(/\s+/gu, "")
    .replaceAll("=|", "=")
    .replaceAll(";", ",")
    .replaceAll(/,(?=[}\])>])/gu, "");
}

/** Other files' declarations with the same name and body, unless `own` is the one exported copy. */
function copies(own: Declaration, ownSource: string, index: TypeIndex): Declaration[] {
  const otherPaths = candidatePaths(index, own.kind, own.name).filter((path) => path !== own.path && canImport({ from: own.path, to: path }));
  if (otherPaths.length === 0) return [];
  const tokens = bodyTokens(own.body, ownSource);
  const others = otherPaths.flatMap((path) => matchingDeclarationsInFile(own, tokens, path, index));
  return own.exported && others.every((other) => !other.exported) ? [] : others;
}

function typeIndex(root: string): TypeIndex {
  let index = indexes.get(root);
  if (index === undefined) {
    index = declarationIndex(root, { mayDeclare, eachDeclaration, nestedPackages: true });
    indexes.set(root, index);
  }
  return index;
}

function mayDeclare(text: string, kind: string): boolean {
  return kind === "schema" ? text.includes("const") && HAS_ZOD_SHAPE.test(text) : text.includes(kind);
}

function eachDeclaration(text: string, record: (kind: string, name: string) => void): void {
  if (text.includes("interface") || text.includes("type")) {
    for (const [, kind, name] of text.matchAll(TYPE_OR_INTERFACE_NAME)) {
      if (kind !== undefined && name !== undefined) record(kind, name);
    }
  }
  if (text.includes("const") && HAS_ZOD_SHAPE.test(text)) {
    for (const [, name] of text.matchAll(CONST_NAME)) {
      if (name !== undefined) record("schema", name);
    }
  }
}

function matchingDeclarationsInFile(own: Declaration, tokens: BodyTokens, path: string, index: TypeIndex): readonly Declaration[] {
  const parsed = parsedCandidate(index, path, (text) => mayContainBody(text, tokens), (file, text) => {
    const program = parseModuleSource({ path: file, source: text });
    return program === null ? [] : declarations(program, text, { path: file, root: index.root });
  });
  return parsed?.filter((other) => other.key === own.key && referencesCompatible(own, other)) ?? [];
}

// Verify that every top-level type, value and import-type reference inside two syntactically identical declarations resolves compatibly.
function referencesCompatible(own: Declaration, other: Declaration): boolean {
  const namespace: Namespace = own.kind === "schema" ? "value" : "type";
  const ownBinding = bindingOf(own.scope, namespace, own.name);
  const otherBinding = bindingOf(other.scope, namespace, other.name);
  if ((ownBinding?.nodes.length ?? 0) !== (otherBinding?.nodes.length ?? 0)) return false;
  const visited = new Set<string>();
  if ((ownBinding?.nodes.length ?? 0) > 1) {
    return compareBinding({ namespace, name: own.name, scopeA: own.scope, scopeB: other.scope, visited });
  }
  visited.add(`${namespace}:${own.name}`);
  const refs = emptyReferences();
  collectReferences(own.body, namespace, { types: EMPTY_NAMES, values: EMPTY_NAMES }, refs);
  return referencesMatch(refs, { scopeA: own.scope, scopeB: other.scope, visited });
}

// Index a file's top-level type/value bindings, imports and local exports so referenced symbols can be compared across files.
function buildModuleScope(program: ESTree.Program, text: string, location: SourceLocation): ModuleScope {
  const types = new Map<string, Binding>();
  const values = new Map<string, Binding>();
  const exportedTypes = new Map<string, string>();
  const exportedValues = new Map<string, string>();
  const target: ScopeBuilder = { location, types, values, exportedTypes, exportedValues };
  for (const statement of program.body) {
    if (statement.type === "ImportDeclaration") {
      recordImportDeclaration(statement, location, types, values);
    } else if (statement.type === "ExportNamedDeclaration") {
      if (statement.source !== null) continue;
      if (statement.declaration !== null) recordDeclarationStatement(statement.declaration, target, true);
      for (const specifier of statement.specifiers) {
        const local = moduleExportName(specifier.local);
        const exported = moduleExportName(specifier.exported);
        exportedTypes.set(exported, local);
        if (statement.exportKind !== "type" && specifier.exportKind !== "type") {
          exportedValues.set(exported, local);
        }
      }
    } else if (statement.type === "ExportDefaultDeclaration") {
      recordDefaultExport(statement.declaration, target);
    } else {
      recordDeclarationStatement(statement, target, false);
    }
  }
  return { path: location.path, root: location.root, moduleKey: normalizeModulePath(location.path), text, types, values, exportedTypes, exportedValues };
}

function recordImportDeclaration(
  statement: ESTree.ImportDeclaration,
  location: SourceLocation,
  types: Map<string, Binding>,
  values: Map<string, Binding>,
): void {
  const module = resolveImportModule(location, statement.source.value);
  const declTypeOnly = statement.importKind === "type";
  for (const specifier of statement.specifiers) {
    if (specifier.type === "ImportSpecifier") {
      const target: ImportTarget = { module, imported: importSpecifierName(specifier) };
      addImportBinding(types, specifier.local.name, target);
      if (!declTypeOnly && specifier.importKind !== "type") addImportBinding(values, specifier.local.name, target);
    } else if (specifier.type === "ImportDefaultSpecifier") {
      const target: ImportTarget = { module, imported: "default" };
      addImportBinding(types, specifier.local.name, target);
      if (!declTypeOnly) addImportBinding(values, specifier.local.name, target);
    } else if (specifier.type === "ImportNamespaceSpecifier") {
      const target: ImportTarget = { module, imported: "*" };
      addImportBinding(types, specifier.local.name, target);
      if (!declTypeOnly) addImportBinding(values, specifier.local.name, target);
    }
  }
}

interface ScopeBuilder {
  readonly location: SourceLocation;
  readonly types: Map<string, Binding>;
  readonly values: Map<string, Binding>;
  readonly exportedTypes: Map<string, string>;
  readonly exportedValues: Map<string, string>;
}

function recordDefaultExport(declaration: ESTree.Node, target: ScopeBuilder): void {
  if (declaration.type === "Identifier") {
    target.exportedTypes.set("default", declaration.name);
    target.exportedValues.set("default", declaration.name);
  } else if (declaration.type === "TSInterfaceDeclaration") {
    addBindingNode(target.types, declaration.id.name, { node: declaration, prefix: "" });
    target.exportedTypes.set("default", declaration.id.name);
  } else if (declaration.type === "ClassDeclaration" && declaration.id !== null) {
    addBindingNode(target.types, declaration.id.name, { node: declaration, prefix: "" });
    addBindingNode(target.values, declaration.id.name, { node: declaration, prefix: "" });
    target.exportedTypes.set("default", declaration.id.name);
    target.exportedValues.set("default", declaration.id.name);
  } else if ((declaration.type === "FunctionDeclaration" || declaration.type === "TSDeclareFunction") && declaration.id !== null) {
    addBindingNode(target.values, declaration.id.name, { node: declaration, prefix: "" });
    target.exportedValues.set("default", declaration.id.name);
  }
}

function recordDeclarationStatement(statement: ESTree.Node, target: ScopeBuilder, exported: boolean): void {
  switch (statement.type) {
    case "TSInterfaceDeclaration":
    case "TSTypeAliasDeclaration":
      recordLocalBinding(target, { name: statement.id.name, entry: { node: statement, prefix: "" }, spaces: "type", exported });
      return;
    case "TSEnumDeclaration":
      recordLocalBinding(target, { name: statement.id.name, entry: { node: statement, prefix: "" }, spaces: "both", exported });
      return;
    case "ClassDeclaration":
      if (statement.id !== null) {
        recordLocalBinding(target, { name: statement.id.name, entry: { node: statement, prefix: "" }, spaces: "both", exported });
      }
      return;
    case "TSModuleDeclaration": {
      if (statement.global) return;
      const name = rootTypeName(statement.id);
      if (name !== null) {
        recordLocalBinding(target, { name, entry: { node: statement, prefix: "" }, spaces: "both", exported });
      }
      return;
    }
    case "FunctionDeclaration":
    case "TSDeclareFunction":
      if (statement.id !== null) {
        recordLocalBinding(target, { name: statement.id.name, entry: { node: statement, prefix: "" }, spaces: "value", exported });
      }
      return;
    case "VariableDeclaration":
      recordVariableBindings(statement, target, exported);
      return;
    case "TSImportEqualsDeclaration":
      recordImportEquals(statement, target, exported);
      return;
    default:
      return;
  }
}

interface LocalBindingRecord {
  readonly name: string;
  readonly entry: BindingNode;
  readonly spaces: BindingSpaces;
  readonly exported: boolean;
}

function recordLocalBinding(target: ScopeBuilder, record: LocalBindingRecord): void {
  if (record.spaces !== "value") {
    addBindingNode(target.types, record.name, record.entry);
    if (record.exported) target.exportedTypes.set(record.name, record.name);
  }
  if (record.spaces !== "type") {
    addBindingNode(target.values, record.name, record.entry);
    if (record.exported) target.exportedValues.set(record.name, record.name);
  }
}

function recordVariableBindings(statement: ESTree.VariableDeclaration, target: ScopeBuilder, exported: boolean): void {
  for (const declarator of statement.declarations) {
    const names = new Set<string>();
    collectPatternNames(declarator.id, names);
    for (const name of names) {
      recordLocalBinding(target, { name, entry: { node: declarator, prefix: statement.kind }, spaces: "value", exported });
    }
  }
}

function recordImportEquals(statement: ESTree.TSImportEqualsDeclaration, target: ScopeBuilder, exported: boolean): void {
  const name = statement.id.name;
  const spaces: BindingSpaces = statement.importKind === "type" ? "type" : "both";
  if (statement.moduleReference.type !== "TSExternalModuleReference") {
    recordLocalBinding(target, { name, entry: { node: statement, prefix: "" }, spaces, exported });
    return;
  }
  const importTarget: ImportTarget = { module: resolveImportModule(target.location, statement.moduleReference.expression.value), imported: "*" };
  addImportBinding(target.types, name, importTarget);
  if (spaces === "both") addImportBinding(target.values, name, importTarget);
  if (exported) {
    target.exportedTypes.set(name, name);
    if (spaces === "both") target.exportedValues.set(name, name);
  }
}

function addImportBinding(map: Map<string, Binding>, name: string, target: ImportTarget): void {
  const existing = map.get(name);
  if (existing === undefined) map.set(name, { importTarget: target, nodes: [] });
  else existing.importTarget = target;
}

function addBindingNode(map: Map<string, Binding>, name: string, entry: BindingNode): void {
  const existing = map.get(name);
  if (existing === undefined) map.set(name, { importTarget: null, nodes: [entry] });
  else existing.nodes.push(entry);
}

interface ComparisonContext {
  readonly scopeA: ModuleScope;
  readonly scopeB: ModuleScope;
  readonly visited: Set<string>;
}

interface BindingComparison extends ComparisonContext {
  readonly namespace: Namespace;
  readonly name: string;
}

function referencesMatch(refs: References, context: ComparisonContext): boolean {
  for (const specifier of refs.importTypes) {
    if (resolveImportModule(context.scopeA, specifier) !== resolveImportModule(context.scopeB, specifier)) {
      return false;
    }
  }
  for (const name of refs.types) {
    if (!compareBinding({ ...context, namespace: "type", name })) return false;
  }
  for (const name of refs.values) {
    if (!compareBinding({ ...context, namespace: "value", name })) return false;
  }
  return true;
}

function compareBinding(query: BindingComparison): boolean {
  const { namespace, name, scopeA, scopeB, visited } = query;
  const visitKey = `${namespace}:${name}`;
  if (visited.has(visitKey)) return true;
  visited.add(visitKey);

  const bindingA = bindingOf(scopeA, namespace, name);
  const bindingB = bindingOf(scopeB, namespace, name);
  if (bindingA === undefined && bindingB === undefined) return true;
  if (bindingA === undefined || bindingB === undefined) return false;

  if (bindingA.nodes.length === 0 || bindingB.nodes.length === 0) {
    return compareImportedBinding(bindingA, bindingB, query);
  }
  if (
    !sameOptionalImport(bindingA.importTarget, bindingB.importTarget) ||
    !sameLocalNodes(bindingA.nodes, scopeA.text, bindingB.nodes, scopeB.text)
  ) return false;

  const refs = emptyReferences();
  for (const entry of bindingA.nodes) {
    collectReferences(entry.node, namespace, { types: EMPTY_NAMES, values: EMPTY_NAMES }, refs);
  }
  return referencesMatch(refs, { scopeA, scopeB, visited });
}

function compareImportedBinding(bindingA: Binding, bindingB: Binding, query: BindingComparison): boolean {
  const { namespace, name, scopeA, scopeB } = query;
  const importA = bindingA.importTarget;
  const importB = bindingB.importTarget;
  if (bindingA.nodes.length === 0 && bindingB.nodes.length === 0) {
    return importA !== null && importB !== null && (
      sameImportTarget(importA, importB) ||
      importsExportedBinding(importA, scopeB, namespace, name) ||
      importsExportedBinding(importB, scopeA, namespace, name)
    );
  }
  if (bindingA.nodes.length === 0) {
    return importA !== null && importB === null && importsExportedBinding(importA, scopeB, namespace, name);
  }
  return importB !== null && importA === null && importsExportedBinding(importB, scopeA, namespace, name);
}

function sameOptionalImport(left: ImportTarget | null, right: ImportTarget | null): boolean {
  if (left === null && right === null) return true;
  return left !== null && right !== null && sameImportTarget(left, right);
}

function sameLocalNodes(
  nodesA: readonly BindingNode[],
  textA: string,
  nodesB: readonly BindingNode[],
  textB: string,
): boolean {
  if (nodesA.length !== nodesB.length) return false;
  const [onlyA, extraA] = nodesA;
  const [onlyB, extraB] = nodesB;
  if (onlyA !== undefined && extraA === undefined && onlyB !== undefined && extraB === undefined) {
    return normalizedBindingKey(onlyA, textA) === normalizedBindingKey(onlyB, textB);
  }
  const keysA = nodesA.map((entry) => normalizedBindingKey(entry, textA)).sort();
  const keysB = nodesB.map((entry) => normalizedBindingKey(entry, textB)).sort();
  return keysA.every((key, index) => key === keysB[index]);
}

function normalizedBindingKey(entry: BindingNode, text: string): string {
  return JSON.stringify([entry.prefix, normalize(entry.node, text)]);
}

function bindingOf(scope: ModuleScope, namespace: Namespace, name: string): Binding | undefined {
  return namespace === "type" ? scope.types.get(name) : scope.values.get(name);
}

function importsExportedBinding(target: ImportTarget, scope: ModuleScope, namespace: Namespace, localName: string): boolean {
  if (target.module !== scope.moduleKey) return false;
  const exports = namespace === "type" ? scope.exportedTypes : scope.exportedValues;
  return exports.get(target.imported) === localName;
}

function sameImportTarget(left: ImportTarget, right: ImportTarget): boolean {
  return left.module === right.module && left.imported === right.imported;
}

function emptyReferences(): References {
  return { types: new Set(), values: new Set(), importTypes: [] };
}

function collectReferences(node: ESTree.Node, namespace: Namespace, shadow: ShadowScope, refs: References): void {
  if (namespace === "type" && (node.type === "TSInterfaceDeclaration" || node.type === "TSTypeAliasDeclaration")) {
    visitType(node, shadow, refs);
  } else {
    visitValue(node, shadow, refs);
  }
}

// Walk type-position AST nodes, tracking shadowed type parameters, mapped keys and inferred conditional parameters.
function visitType(node: ESTree.Node | null | undefined, shadow: ShadowScope, refs: References): void {
  if (node == null) return;
  switch (node.type) {
    case "TSTypeReference":
      recordTypeRef(rootTypeName(node.typeName), shadow, refs);
      visitType(node.typeArguments, shadow, refs);
      return;
    case "TSInterfaceHeritage":
    case "TSClassImplements":
      recordTypeRef(rootHeritageName(node.expression), shadow, refs);
      visitType(node.typeArguments, shadow, refs);
      return;
    case "TSTypeQuery":
      visitTypeQuery(node, shadow, refs);
      return;
    case "TSImportType":
      refs.importTypes.push(node.source.value);
      visitType(node.typeArguments, shadow, refs);
      return;
    case "TSMappedType": {
      visitType(node.constraint, shadow, refs);
      const inner = extendTypes(shadow, [node.key.name]);
      visitType(node.nameType, inner, refs);
      visitType(node.typeAnnotation, inner, refs);
      return;
    }
    case "TSConditionalType": {
      visitType(node.checkType, shadow, refs);
      visitType(node.extendsType, shadow, refs);
      const inferred: string[] = [];
      collectInferredTypeNames(node.extendsType, inferred);
      visitType(node.trueType, extendTypes(shadow, inferred), refs);
      visitType(node.falseType, shadow, refs);
      return;
    }
    case "TSInferType":
      visitType(node.typeParameter.constraint, shadow, refs);
      return;
    case "TSTypeParameter":
      visitType(node.constraint, shadow, refs);
      visitType(node.default, shadow, refs);
      return;
    case "TSInterfaceDeclaration":
      visitInterfaceType(node, shadow, refs);
      return;
    case "TSTypeAliasDeclaration": {
      const inner = extendTypeParams(shadow, node.typeParameters);
      visitType(node.typeParameters, inner, refs);
      visitType(node.typeAnnotation, inner, refs);
      return;
    }
    case "TSFunctionType":
    case "TSConstructorType":
    case "TSCallSignatureDeclaration":
    case "TSConstructSignatureDeclaration":
    case "TSMethodSignature":
      visitCallableSignature(node, shadow, refs);
      return;
    case "TSPropertySignature":
      if (node.computed) visitValue(node.key, shadow, refs);
      visitType(node.typeAnnotation, shadow, refs);
      return;
    case "TSIndexSignature":
      for (const param of node.parameters) visitPatternAnnotations(param, shadow, refs);
      visitType(node.typeAnnotation, shadow, refs);
      return;
    case "TSNamedTupleMember":
      visitType(node.elementType, shadow, refs);
      return;
    case "TSTypePredicate":
      visitType(node.typeAnnotation, shadow, refs);
      return;
    case "TSLiteralType":
      return;
    default:
      forEachOwnAstChild(node, (child) => { visitType(child, shadow, refs); });
  }
}

function visitTypeQuery(node: ESTree.TSTypeQuery, shadow: ShadowScope, refs: References): void {
  if (node.exprName.type === "TSImportType") {
    visitType(node.exprName, shadow, refs);
  } else {
    recordValueRef(rootTypeName(node.exprName), shadow, refs);
  }
  visitType(node.typeArguments, shadow, refs);
}

function visitInterfaceType(node: ESTree.TSInterfaceDeclaration, shadow: ShadowScope, refs: References): void {
  const inner = extendTypeParams(shadow, node.typeParameters);
  visitType(node.typeParameters, inner, refs);
  for (const heritage of node.extends) visitType(heritage, inner, refs);
  visitType(node.body, inner, refs);
}

type CallableSignatureNode =
  | ESTree.TSFunctionType
  | ESTree.TSConstructorType
  | ESTree.TSCallSignatureDeclaration
  | ESTree.TSConstructSignatureDeclaration
  | ESTree.TSMethodSignature;

function visitCallableSignature(node: CallableSignatureNode, shadow: ShadowScope, refs: References): void {
  const withTypeParams = extendTypeParams(shadow, node.typeParameters);
  visitType(node.typeParameters, withTypeParams, refs);
  if (node.type === "TSMethodSignature" && node.computed) visitValue(node.key, withTypeParams, refs);
  const paramNames = new Set<string>();
  for (const param of node.params) collectPatternNames(param, paramNames);
  const inner = extendValues(withTypeParams, paramNames);
  for (const param of node.params) visitPatternAnnotations(param, inner, refs);
  visitType(node.returnType, inner, refs);
}

// Walk value-position AST nodes (Zod schemas, const/class/enum/function declarations) while transitioning to visitType for type annotations.
function visitValue(node: ESTree.Node | null | undefined, shadow: ShadowScope, refs: References): void {
  if (node == null) return;
  switch (node.type) {
    case "Identifier":
      recordValueRef(node.name, shadow, refs);
      return;
    case "MemberExpression":
      visitValue(node.object, shadow, refs);
      if (node.computed) visitValue(node.property, shadow, refs);
      return;
    case "Property":
      if (node.computed) visitValue(node.key, shadow, refs);
      visitValue(node.value, shadow, refs);
      return;
    case "PropertyDefinition":
    case "MethodDefinition":
    case "AccessorProperty":
    case "TSAbstractPropertyDefinition":
    case "TSAbstractMethodDefinition":
      if (node.computed) visitValue(node.key, shadow, refs);
      if ("typeAnnotation" in node) visitType(node.typeAnnotation, shadow, refs);
      if ("value" in node) visitValue(node.value, shadow, refs);
      return;
    case "ClassDeclaration":
    case "ClassExpression":
      visitClassValue(node, shadow, refs);
      return;
    case "TSEnumDeclaration":
      visitEnumValue(node, shadow, refs);
      return;
    case "TSModuleDeclaration":
      if (node.body !== undefined) visitStatementBlock(node.body.body, shadow, refs);
      return;
    case "TSImportEqualsDeclaration":
      visitImportEqualsValue(node, shadow, refs);
      return;
    case "VariableDeclarator":
      visitPatternAnnotations(node.id, shadow, refs);
      visitValue(node.init, shadow, refs);
      return;
    case "FunctionDeclaration":
    case "FunctionExpression":
    case "ArrowFunctionExpression":
    case "TSDeclareFunction":
    case "TSEmptyBodyFunctionExpression":
      visitFunctionValue(node, shadow, refs);
      return;
    case "BlockStatement":
    case "StaticBlock":
      visitStatementBlock(node.body, shadow, refs);
      return;
    case "CatchClause": {
      const bound = new Set<string>();
      collectPatternNames(node.param, bound);
      visitValue(node.body, extendValues(shadow, bound), refs);
      return;
    }
    case "ForStatement":
    case "ForInStatement":
    case "ForOfStatement":
      visitLoopValue(node, shadow, refs);
      return;
    case "LabeledStatement":
      visitValue(node.body, shadow, refs);
      return;
    case "BreakStatement":
    case "ContinueStatement":
    case "MetaProperty":
    case "Literal":
    case "ThisExpression":
    case "Super":
      return;
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSTypeAssertion":
      visitValue(node.expression, shadow, refs);
      visitType(node.typeAnnotation, shadow, refs);
      return;
    case "CallExpression":
    case "NewExpression":
      visitValue(node.callee, shadow, refs);
      visitType(node.typeArguments, shadow, refs);
      for (const arg of node.arguments) visitValue(arg, shadow, refs);
      return;
    case "TaggedTemplateExpression":
      visitValue(node.tag, shadow, refs);
      visitType(node.typeArguments, shadow, refs);
      visitValue(node.quasi, shadow, refs);
      return;
    case "TSInterfaceDeclaration":
    case "TSTypeAliasDeclaration":
    case "TSTypeAnnotation":
    case "TSTypeParameterInstantiation":
    case "TSIndexSignature":
      visitType(node, shadow, refs);
      return;
    default:
      forEachOwnAstChild(node, (child) => { visitValue(child, shadow, refs); });
  }
}

function visitClassValue(node: ESTree.Class, shadow: ShadowScope, refs: References): void {
  let inner = extendTypeParams(shadow, node.typeParameters);
  if (node.type === "ClassExpression" && node.id !== null) inner = extendValues(inner, [node.id.name]);
  visitType(node.typeParameters, inner, refs);
  visitValue(node.superClass, inner, refs);
  visitType(node.superTypeArguments, inner, refs);
  for (const item of node.implements ?? []) visitType(item, inner, refs);
  visitValue(node.body, inner, refs);
}

function visitEnumValue(node: ESTree.TSEnumDeclaration, shadow: ShadowScope, refs: References): void {
  const memberNames = new Set<string>();
  for (const member of node.body.members) {
    if (member.id.type === "Identifier") memberNames.add(member.id.name);
  }
  const inner = extendValues(shadow, memberNames);
  for (const member of node.body.members) visitValue(member.initializer, inner, refs);
}

function visitImportEqualsValue(node: ESTree.TSImportEqualsDeclaration, shadow: ShadowScope, refs: References): void {
  if (node.moduleReference.type === "TSExternalModuleReference") return;
  const name = rootTypeName(node.moduleReference);
  recordTypeRef(name, shadow, refs);
  if (node.importKind !== "type") recordValueRef(name, shadow, refs);
}

function visitFunctionValue(
  node: ESTree.Function | ESTree.ArrowFunctionExpression,
  shadow: ShadowScope,
  refs: References,
): void {
  let inner = extendTypeParams(shadow, node.typeParameters);
  const paramNames = new Set<string>();
  if (node.type === "FunctionExpression" && node.id !== null) paramNames.add(node.id.name);
  for (const param of node.params) collectPatternNames(param, paramNames);
  inner = extendValues(inner, paramNames);
  visitType(node.typeParameters, inner, refs);
  for (const param of node.params) visitPatternAnnotations(param, inner, refs);
  visitType(node.returnType, inner, refs);
  visitValue(node.body, inner, refs);
}

function visitLoopValue(
  node: ESTree.ForStatement | ESTree.ForInStatement | ESTree.ForOfStatement,
  shadow: ShadowScope,
  refs: References,
): void {
  const bound = new Set<string>();
  const head = node.type === "ForStatement" ? node.init : node.left;
  if (head?.type === "VariableDeclaration") {
    for (const decl of head.declarations) collectPatternNames(decl.id, bound);
  }
  const inner = extendValues(shadow, bound);
  if (node.type === "ForStatement") {
    visitValue(node.init, inner, refs);
    visitValue(node.test, inner, refs);
    visitValue(node.update, inner, refs);
  } else {
    visitValue(node.left, inner, refs);
    visitValue(node.right, inner, refs);
  }
  visitValue(node.body, inner, refs);
}

function recordTypeRef(name: string | null, shadow: ShadowScope, refs: References): void {
  if (name !== null && !shadow.types.has(name)) refs.types.add(name);
}

function recordValueRef(name: string | null, shadow: ShadowScope, refs: References): void {
  if (name !== null && !shadow.values.has(name)) refs.values.add(name);
}

function visitStatementBlock(statements: readonly ESTree.Statement[], shadow: ShadowScope, refs: References): void {
  const localTypes = new Set<string>();
  const localValues = new Set<string>();
  for (const statement of statements) {
    const inner = statement.type === "ExportNamedDeclaration" && statement.declaration !== null ? statement.declaration : statement;
    collectStatementLocalNames(inner, localTypes, localValues);
  }
  const innerShadow = extendValues(extendTypes(shadow, localTypes), localValues);
  for (const statement of statements) visitValue(statement, innerShadow, refs);
}

function collectStatementLocalNames(statement: ESTree.Node, localTypes: Set<string>, localValues: Set<string>): void {
  switch (statement.type) {
    case "TSInterfaceDeclaration":
    case "TSTypeAliasDeclaration":
      localTypes.add(statement.id.name);
      return;
    case "TSEnumDeclaration":
      localTypes.add(statement.id.name);
      localValues.add(statement.id.name);
      return;
    case "ClassDeclaration":
      if (statement.id !== null) {
        localTypes.add(statement.id.name);
        localValues.add(statement.id.name);
      }
      return;
    case "TSModuleDeclaration": {
      if (statement.global) return;
      const name = rootTypeName(statement.id);
      if (name !== null) {
        localTypes.add(name);
        localValues.add(name);
      }
      return;
    }
    case "TSImportEqualsDeclaration":
      localTypes.add(statement.id.name);
      if (statement.importKind !== "type") localValues.add(statement.id.name);
      return;
    case "FunctionDeclaration":
    case "TSDeclareFunction":
      if (statement.id !== null) localValues.add(statement.id.name);
      return;
    case "VariableDeclaration":
      for (const decl of statement.declarations) collectPatternNames(decl.id, localValues);
      return;
    default:
      return;
  }
}

function visitPatternAnnotations(pattern: ESTree.Node | null | undefined, shadow: ShadowScope, refs: References): void {
  if (pattern == null) return;
  if ("typeAnnotation" in pattern && pattern.typeAnnotation !== null) {
    visitType(pattern.typeAnnotation, shadow, refs);
  }
  if (pattern.type === "AssignmentPattern") {
    visitPatternAnnotations(pattern.left, shadow, refs);
    visitValue(pattern.right, shadow, refs);
  } else if (pattern.type === "RestElement") {
    visitPatternAnnotations(pattern.argument, shadow, refs);
  } else if (pattern.type === "TSParameterProperty") {
    visitPatternAnnotations(pattern.parameter, shadow, refs);
  } else if (pattern.type === "ObjectPattern") {
    for (const prop of pattern.properties) {
      if (prop.type === "RestElement") visitPatternAnnotations(prop.argument, shadow, refs);
      else {
        if (prop.computed) visitValue(prop.key, shadow, refs);
        visitPatternAnnotations(prop.value, shadow, refs);
      }
    }
  } else if (pattern.type === "ArrayPattern") {
    for (const element of pattern.elements) visitPatternAnnotations(element, shadow, refs);
  }
}

function collectInferredTypeNames(node: ESTree.Node | null | undefined, names: string[]): void {
  if (node == null) return;
  if (node.type === "TSInferType") {
    names.push(node.typeParameter.name.name);
    collectInferredTypeNames(node.typeParameter.constraint, names);
    return;
  }
  if (node.type === "TSConditionalType") {
    collectInferredTypeNames(node.checkType, names);
    return;
  }
  forEachOwnAstChild(node, (child) => { collectInferredTypeNames(child, names); });
}

function extendTypeParams(shadow: ShadowScope, params: ESTree.TSTypeParameterDeclaration | null | undefined): ShadowScope {
  if (params == null || params.params.length === 0) return shadow;
  return extendTypes(shadow, params.params.map((param) => param.name.name));
}

function extendTypes(shadow: ShadowScope, names: Iterable<string>): ShadowScope {
  let next: Set<string> | undefined;
  for (const name of names) {
    if (!shadow.types.has(name)) (next ??= new Set(shadow.types)).add(name);
  }
  return next === undefined ? shadow : { types: next, values: shadow.values };
}

function extendValues(shadow: ShadowScope, names: Iterable<string>): ShadowScope {
  let next: Set<string> | undefined;
  for (const name of names) {
    if (!shadow.values.has(name)) (next ??= new Set(shadow.values)).add(name);
  }
  return next === undefined ? shadow : { types: shadow.types, values: next };
}

function collectPatternNames(pattern: ESTree.Node | null | undefined, names: Set<string>): void {
  if (pattern == null) return;
  switch (pattern.type) {
    case "Identifier":
      names.add(pattern.name);
      return;
    case "RestElement":
      collectPatternNames(pattern.argument, names);
      return;
    case "AssignmentPattern":
      collectPatternNames(pattern.left, names);
      return;
    case "TSParameterProperty":
      collectPatternNames(pattern.parameter, names);
      return;
    case "ObjectPattern":
      for (const prop of pattern.properties) {
        collectPatternNames(prop.type === "RestElement" ? prop.argument : prop.value, names);
      }
      return;
    case "ArrayPattern":
      for (const element of pattern.elements) collectPatternNames(element, names);
      return;
    default:
      return;
  }
}

function rootTypeName(node: ESTree.Node): string | null {
  let current = node;
  while (current.type === "TSQualifiedName") current = current.left;
  return current.type === "Identifier" ? current.name : null;
}

function rootHeritageName(node: ESTree.Node): string | null {
  let current = node;
  while (current.type === "MemberExpression" && !current.computed) current = current.object;
  return current.type === "Identifier" ? current.name : null;
}

function moduleExportName(node: ESTree.ModuleExportName): string {
  return node.type === "Identifier" ? node.name : node.value;
}

function resolveImportModule(location: SourceLocation, specifier: string): string {
  if (specifier.startsWith(".")) return normalizeModulePath(resolve(dirname(location.path), specifier));
  if (specifier.startsWith("@/") || specifier.startsWith("~/")) {
    const resolved = resolveAliasModule(location, specifier);
    if (resolved !== null) return resolved;
  }
  return `pkg:${specifier}`;
}

function resolveAliasModule(location: SourceLocation, specifier: string): string | null {
  const pkgRoot = findPackageRoot(dirname(location.path));
  const bases = pkgRoot !== null && isWithin(location.root, pkgRoot) && pkgRoot !== location.root ? [pkgRoot, location.root] : [location.root];
  const rest = specifier.slice(2);
  for (const base of bases) {
    const configured = resolveAlias(base, specifier);
    if (configured !== null) {
      if (hasModuleFile(configured)) return normalizeModulePath(configured);
      continue;
    }
    for (const candidate of [join(base, rest), join(base, "src", rest)]) {
      if (hasModuleFile(candidate)) return normalizeModulePath(candidate);
    }
  }
  return null;
}

function hasModuleFile(candidate: string): boolean {
  const base = candidate.replace(MODULE_EXTENSION, "");
  return ALIAS_EXTENSIONS.some((extension) => existsSync(`${base}${extension}`)) ||
    INDEX_EXTENSIONS.some((extension) => existsSync(join(base, `index${extension}`)));
}

function normalizeModulePath(filePath: string): string {
  return resolve(filePath).replaceAll("\\", "/").replace(MODULE_EXTENSION, "").replace(INDEX_SUFFIX, "");
}

/** Required identifier and string tokens of `body` that any structurally identical declaration must contain. */
function bodyTokens(body: ESTree.Node, source: string): BodyTokens {
  const literals: { readonly start: number; readonly end: number; readonly stringValue: string | null }[] = [];
  const pending: ESTree.Node[] = [body];
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    if (node.type === "Literal" && "regex" in node) {
      literals.push({ start: node.start, end: node.end, stringValue: null });
    } else if (node.type === "Literal" && typeof node.value === "string") {
      literals.push({ start: node.start, end: node.end, stringValue: node.value });
    } else if (node.type === "TemplateElement" || node.type === "JSXText") {
      literals.push({ start: node.start, end: node.end, stringValue: null });
    } else {
      forEachOwnAstChild(node, (child) => { pending.push(child); });
    }
  }
  literals.sort((left, right) => left.start - right.start);
  const identifiers = new Set<string>();
  const strings = new Set<string>();
  const addGapIdentifiers = (raw: string): void => {
    const cleaned = raw.replaceAll(COMMENT_RE, " ");
    for (const match of cleaned.matchAll(IDENTIFIER_TOKEN)) {
      identifiers.add(match[0]);
    }
  };
  let offset = body.start;
  for (const { start, end, stringValue } of literals) {
    addGapIdentifiers(source.slice(offset, start));
    if (stringValue !== null && stringValue.length > 0) strings.add(stringValue);
    offset = end;
  }
  addGapIdentifiers(source.slice(offset, body.end));
  // Check longest/rarest tokens first so mismatches fail on the first check.
  const sortLongest = (left: string, right: string): number => right.length - left.length;
  return {
    identifiers: [...identifiers].sort(sortLongest),
    strings: [...strings].sort(sortLongest),
  };
}

function mayContainBody(text: string, tokens: BodyTokens): boolean {
  if (!text.includes("\\u") && tokens.identifiers.some((identifier) => !text.includes(identifier))) return false;
  return text.includes("\\") || tokens.strings.every((value) => text.includes(value));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Declare each named type shape once and import it, instead of copying it into another module.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      duplicateType: "`{{name}}` repeats the declaration in {{other}}. Import that declaration (export it if needed) instead of keeping a copy that can drift.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (relative(context.cwd, context.filename).startsWith("..") || !SOURCE_FILE.test(context.filename) ||
          DECLARATION_FILE.test(context.filename) || isTestFile(file) || isGeneratedFile(file, text) ||
          (!text.includes("interface") && !text.includes("type") && !text.includes("const"))) return false;
        return undefined;
      },
      Program(program: ESTree.Program) {
        const text = context.sourceCode.text;
        let index: TypeIndex | undefined;
        const own = declarations(program, text, { path: context.filename, root: context.cwd }, (kind, name) => {
          index ??= typeIndex(context.cwd);
          const paths = candidatePaths(index, kind, name);
          return paths.length > 1 || (paths.length === 1 && paths[0] !== context.filename);
        });
        if (own.length === 0 || index === undefined) return;
        for (const declaration of own) {
          const others = copies(declaration, text, index);
          const other = others.find((item) => item.exported) ?? others[0];
          if (other === undefined) continue;
          context.report({ node: declaration.node, messageId: "duplicateType", data: { name: declaration.name, other: `${relative(context.cwd, other.path)}:${other.line}` } });
        }
      },
    };
  },
});
