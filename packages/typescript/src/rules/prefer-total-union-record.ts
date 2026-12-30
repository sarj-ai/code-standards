/** @fileoverview prefer-total-union-record — preserve finite key contracts at computed lookups and static union lookup tables. */

import type { Fixer } from "@oxlint/plugins";
import type { Symbol as TsSymbol, Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable, tsVariable } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { functionNode, nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding, typeOnlyReference, writtenMember } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { lookupTypeStaysLocal, tableTypeStaysLocal } from "../utils/table-type-uses.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { findTypeBinding } from "../utils/type-binding.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";
import { closedRegistryMembers, hasUnknownContract } from "./no-known-value-widening.js";

const NAME = "prefer-total-union-record";
const MAX_KEYS = 64;

interface Registry {
  readonly kind: "stringIndex";
  readonly annotation: ESTree.TSTypeAnnotation;
  readonly initializer: ESTree.ObjectExpression;
  readonly exported: boolean;
  readonly indices: readonly ESTree.Expression[];
  readonly lookupsStayLocal: boolean;
  readonly staticKeys: ReadonlySet<string>;
}

interface PartialTable {
  readonly kind: "partialRecord";
  readonly annotation: ESTree.TSTypeAnnotation | ESTree.TSType;
  readonly initializer: ESTree.ObjectExpression;
  readonly exported: boolean;
  readonly variable: TsVariable;
  readonly partialNode: ESTree.TSTypeReference;
  readonly partialInnerNode: ESTree.TSType;
  readonly partialName: ESTree.IdentifierReference;
  readonly recordName: ESTree.IdentifierReference;
  readonly readonlyNames: readonly ESTree.IdentifierReference[];
  readonly keyTypeNode: ESTree.TSType;
  readonly valueTypeNode: ESTree.TSType;
}

interface MapTable {
  readonly kind: "map";
  readonly annotation: ESTree.TSTypeAnnotation;
  readonly mapName: ESTree.IdentifierReference;
  readonly readonlyName: ESTree.IdentifierReference;
  readonly keyTypeNode: ESTree.TSType;
  readonly entries: ReadonlySet<string>;
  readonly lookups: readonly ESTree.Expression[];
}

type Candidate = Registry | PartialTable | MapTable;

interface TextReplacement {
  readonly target: Node;
  readonly text: string;
}

interface ReportFinding {
  readonly node: ESTree.TSTypeAnnotation | ESTree.TSType;
  readonly messageId: "total" | "partial" | "map";
  readonly data: { readonly domain: string; readonly missing: string };
  readonly replacement: TextReplacement | null;
}

function collectExportedNames(program: ESTree.Program, exportedNames: Set<string>): void {
  for (const statement of program.body) {
    if (statement.type === "ExportDefaultDeclaration" && statement.declaration.type === "Identifier") {
      exportedNames.add(statement.declaration.name);
      continue;
    }
    if (statement.type !== "ExportNamedDeclaration" || statement.source !== null) continue;
    for (const specifier of statement.specifiers) {
      if (specifier.local.type === "Identifier") exportedNames.add(specifier.local.name);
    }
  }
}

function isModuleLevelConst(declaration: Node | null): boolean {
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const owner = parentOf(declaration);
  return owner?.type === "Program" ||
    (owner?.type === "ExportNamedDeclaration" && parentOf(owner)?.type === "Program");
}

function stringRecordAnnotation(raw: ESTree.TSType): boolean {
  const { type: node } = unwrapReadonly(raw);
  if (node.type === "TSTypeLiteral") return node.members.length === 1 && node.members[0]?.type === "TSIndexSignature";
  return node.type === "TSTypeReference" && node.typeName.type === "Identifier" && node.typeName.name === "Record" &&
    node.typeArguments?.params.length === 2 && node.typeArguments.params[0]?.type === "TSStringKeyword";
}

function partialRecordAnnotation(
  raw: ESTree.TSType,
): Omit<PartialTable, "kind" | "annotation" | "initializer" | "exported" | "variable"> | null {
  const outerReadonly = unwrapReadonly(raw);
  const outer = outerReadonly.type;
  if (outer.type !== "TSTypeReference" || outer.typeName.type !== "Identifier" || outer.typeName.name !== "Partial" ||
    outer.typeArguments?.params.length !== 1 || outer.typeArguments.params[0] === undefined) return null;
  const partialInnerNode = outer.typeArguments.params[0];
  const innerReadonly = unwrapReadonly(partialInnerNode);
  const inner = innerReadonly.type;
  if (inner.type !== "TSTypeReference" || inner.typeName.type !== "Identifier" || inner.typeName.name !== "Record" ||
    inner.typeArguments?.params.length !== 2 || inner.typeArguments.params[0] === undefined ||
    inner.typeArguments.params[1] === undefined) return null;
  const readonlyNames = [outerReadonly.readonlyName, innerReadonly.readonlyName].filter((name) => name !== null);
  return {
    partialNode: outer,
    partialInnerNode,
    partialName: outer.typeName,
    recordName: inner.typeName,
    readonlyNames,
    keyTypeNode: inner.typeArguments.params[0],
    valueTypeNode: inner.typeArguments.params[1],
  };
}

function unwrapReadonly(node: ESTree.TSType): { readonly type: ESTree.TSType; readonly readonlyName: ESTree.IdentifierReference | null } {
  if (node.type === "TSTypeReference" && node.typeName.type === "Identifier" && node.typeName.name === "Readonly" &&
    node.typeArguments?.params.length === 1 && node.typeArguments.params[0] !== undefined) {
    return { type: node.typeArguments.params[0], readonlyName: node.typeName };
  }
  return { type: node, readonlyName: null };
}

function withoutConstAssertion(expression: Node): Node {
  return expression.type === "TSAsExpression" && expression.typeAnnotation.type === "TSTypeReference" &&
    expression.typeAnnotation.typeName.type === "Identifier" && expression.typeAnnotation.typeName.name === "const"
    ? expression.expression : expression;
}

/** The object and type of `{ ... } satisfies T`, also when the object is written `{ ... } as const`. */
function satisfiesTable(init: ESTree.Expression | null) {
  if (init?.type !== "TSSatisfiesExpression") return null;
  const value = withoutConstAssertion(init.expression);
  return value.type === "ObjectExpression" ? { initializer: value, type: init.typeAnnotation } : null;
}

function staticObjectTableVariable(
  node: ESTree.VariableDeclarator,
  initializer: ESTree.ObjectExpression,
  source: SourceCode,
): TsVariable | null {
  if (node.id.type !== "Identifier" ||
    initializer.properties.length === 0 || initializer.properties.some((property) =>
      property.type !== "Property" || property.computed || property.kind !== "init") ||
    hasIdentifierNamed(source, "eval")) return null;
  const identifier = node.id;
  const found = source.getDeclaredVariables(node).find((candidate) => candidate.identifiers.includes(identifier));
  const variable = found === undefined ? undefined : tsVariable(found);
  if (variable === undefined || variable.scope.type === "global" || !stableValueBinding(variable)) return null;
  for (const reference of variable.references) {
    if (reference.init === true) continue;
    const value = outerExpression(reference.identifier);
    const parent = parentOf(value);
    if (isTableWrite(parent, value)) return null;
  }
  return variable;
}

function isTableWrite(parent: Node | null, value: Node): boolean {
  return (parent?.type === "MemberExpression" && parent.object === value && writtenMember(parent)) ||
    (parent?.type === "CallExpression" && parent.arguments[0] === value &&
      parent.callee.type === "MemberExpression" && parent.callee.object.type === "Identifier" &&
      parent.callee.object.name === "Object" && getPropertyName(parent.callee) === "assign");
}

function registryLookups(reads: readonly ESTree.MemberExpression[]) {
  const staticKeys = new Set<string>();
  const indices: ESTree.Expression[] = [];
  for (const member of reads) {
    const expression = outerExpression(member);
    const use = parentOf(expression);
    if (member.optional || use?.type === "CallExpression" && use.callee === expression ||
      use?.type === "TaggedTemplateExpression" && use.tag === expression) return undefined;
    const key = getPropertyName(member);
    if (key !== null) {
      staticKeys.add(key);
    } else if (member.computed) {
      indices.push(member.property);
    } else {
      return undefined;
    }
  }
  return indices.length > 0 ? { staticKeys, indices, lookupsStayLocal: reads.every(lookupTypeStaysLocal) } : undefined;
}

/** A private lookup table must not rely on Map identity, order, membership tests or mutation. */
function mapTable(node: ESTree.VariableDeclarator, annotation: ESTree.TSTypeAnnotation, source: SourceCode): MapTable | undefined {
  const { id, init } = node;
  const declared = annotation.typeAnnotation;
  if (id.type !== "Identifier" || declared.type !== "TSTypeReference" || declared.typeName.type !== "Identifier" ||
    declared.typeName.name !== "ReadonlyMap" || declared.typeArguments?.params.length !== 2 ||
    init?.type !== "NewExpression" || init.callee.type !== "Identifier" || init.callee.name !== "Map" ||
    init.arguments.length !== 1 || init.arguments[0] === undefined) return undefined;
  const params = declared.typeArguments.params;
  const explicit = init.typeArguments?.params;
  if (explicit !== undefined && (explicit.length !== params.length || explicit.some((argument, index) => {
    const parameter = params[index];
    return parameter === undefined || source.getText(argument) !== source.getText(parameter);
  }))) return undefined;
  const keyTypeNode = params[0];
  const array = withoutConstAssertion(init.arguments[0]);
  if (keyTypeNode === undefined || array.type !== "ArrayExpression" || array.elements.length > MAX_KEYS) return undefined;
  const entries = new Set<string>();
  for (const entry of array.elements) {
    if (entry === null) return undefined;
    const pair = withoutConstAssertion(entry);
    if (pair.type !== "ArrayExpression" || pair.elements.length !== 2 || pair.elements[0] == null ||
      pair.elements[1] == null || pair.elements[1].type === "SpreadElement") return undefined;
    const key = mapEntryKey(pair.elements[0], source);
    if (key === null || key === "__proto__" || entries.has(key)) return undefined;
    entries.add(key);
  }
  const found = source.getDeclaredVariables(node).find((candidate) => candidate.identifiers.includes(id));
  if (found === undefined || hasIdentifierNamed(source, "eval") || findTypeBinding(source.getScope(annotation), "Record") !== null) return undefined;
  const lookups: ESTree.Expression[] = [];
  const readsOnly = stableValueBinding(tsVariable(found), ({ identifier }) => {
    const member = parentOf(identifier);
    if (member?.type !== "MemberExpression" || member.object !== identifier || getPropertyName(member) !== "get") return false;
    const call = parentOf(member);
    if (call?.type !== "CallExpression" || call.callee !== member || call.arguments.length !== 1) return false;
    const arg = call.arguments[0];
    const fallback = parentOf(call);
    if (arg === undefined || arg.type === "SpreadElement" || fallback?.type !== "LogicalExpression" ||
      fallback.operator !== "??" ||
      (fallback.right.type !== "Literal" && fallback.right.type !== "Identifier")) return false;
    lookups.push(arg);
    return true;
  });
  if (!readsOnly || lookups.length === 0) return undefined;
  return { kind: "map", annotation, mapName: init.callee, readonlyName: declared.typeName, keyTypeNode, entries, lookups };
}

function mapEntryKey(node: Node, source: SourceCode): string | null {
  if (node.type === "Identifier") {
    const binding = stableConstInitializer(source, node);
    if (binding === null || binding.declaration.id.typeAnnotation != null) return null;
    node = binding.value;
  }
  const key = withoutConstAssertion(node);
  return key.type === "Literal" || key.type === "TemplateLiteral" ? staticString(key) : null;
}

function mapAdvice(candidate: MapTable, native: NativeTypes): ReportFinding | undefined {
  const { annotation, mapName, readonlyName, keyTypeNode, entries, lookups } = candidate;
  const options = native.program.getCompilerOptions();
  if (!(options.strictNullChecks ?? options.strict ?? false) ||
    !native.file.symbolsOf([mapName, readonlyName]).every((symbol) => native.file.isDefaultLibrarySymbol(symbol))) return undefined;
  const nodes = [keyTypeNode, ...lookups].map((node) => native.outerNode(node));
  if (!nodes.every((node) => node !== undefined)) return undefined;
  const [domain, ...indices] = native.checker.getTypeAtLocation(nodes);
  if (domain === undefined || !indices.every((index) => index.id === domain.id)) return undefined;
  const keys = finiteKeyUnion([domain], 0);
  if (keys === undefined || keys.size !== entries.size || ![...keys].every((key) => entries.has(key)) ||
    unionMembers(domain).some((part) => (part.flags & native.sync.TypeFlags.EnumLiteral) !== 0)) return undefined;
  return {
    node: annotation,
    messageId: "map",
    data: { domain: domain.getAliasSymbol()?.name ?? "the finite key union", missing: "" },
    replacement: null,
  };
}

function registryAdvice(candidate: Registry, native: NativeTypes, sourceCode: SourceCode): ReportFinding | undefined {
  const { annotation, initializer, indices, staticKeys } = candidate;
  const { checker, file, sync } = native;
  const declared = annotation.typeAnnotation;
  const { type: innerDeclared, readonlyName } = unwrapReadonly(declared);
  const builtinNames = [
    ...(readonlyName === null ? [] : [readonlyName]),
    ...(innerDeclared.type === "TSTypeReference" ? [innerDeclared.typeName] : []),
  ];
  if (builtinNames.length > 0 && !file.symbolsOf(builtinNames).every((symbol) => file.isDefaultLibrarySymbol(symbol))) return undefined;
  const nodes = [declared, ...indices].map((node) => native.outerNode(node));
  if (!nodes.every((node) => node !== undefined)) return undefined;
  const [target, ...keyTypes] = checker.getTypeAtLocation(nodes);
  if (target === undefined || keyTypes.length !== indices.length) return undefined;
  const [index, extraIndex] = checker.getIndexInfosOfType(target);
  if (index?.keyType.flags !== sync.TypeFlags.String || extraIndex !== undefined || hasUnknownContract(index.valueType, native)) return undefined;

  const keys = finiteKeyUnion(keyTypes, sync.TypeFlags.Null | sync.TypeFlags.Undefined);
  if (keys === undefined) return undefined;
  const allKeys = new Set([...keys, ...staticKeys]);
  if (allKeys.size > MAX_KEYS) return undefined;
  const present = new Set(initializer.properties.map(getPropertyName));
  if (present.has("__proto__")) return undefined;
  const [first] = keyTypes;
  const aliasSymbol = first !== undefined && allKeys.size === keys.size && keyTypes.every((type) => type.id === first.id) &&
      unionMembers(first).every((part) => part.isStringLiteralType())
    ? first.getAliasSymbol() : undefined;
  const alias = aliasSymbol?.name;
  const missing = [...allKeys].filter((key) => !present.has(key)).sort();
  const replacement = missing.length === 0 && present.size === allKeys.size && first !== undefined && aliasSymbol !== undefined
    ? registryReplacement(candidate, first, aliasSymbol, native, sourceCode)
    : null;
  return {
    node: annotation,
    messageId: "total",
    data: {
      domain: alias ?? "the finite key union",
      missing: missing.length > 0 ? ` Add entries for ${missing.map((key) => JSON.stringify(key)).join(", ")}.` : "",
    },
    replacement,
  };
}

function registryReplacement(
  { annotation, exported, lookupsStayLocal }: Registry,
  keyType: Type,
  aliasSymbol: TsSymbol,
  native: NativeTypes,
  sourceCode: SourceCode,
): TextReplacement | null {
  const alias = aliasSymbol.name;
  if (exported || !lookupsStayLocal || sourceCode.getCommentsInside(annotation).length > 0 || keyType.getAliasTypeArguments().length > 0 ||
    !aliasResolvesToSymbol(sourceCode, annotation, alias, aliasSymbol, native)) return null;
  const { type: innerDeclared, readonlyName } = unwrapReadonly(annotation.typeAnnotation);
  if (innerDeclared.type === "TSTypeReference") {
    const keyParam = innerDeclared.typeArguments?.params[0];
    return keyParam === undefined ? null : { target: keyParam, text: alias };
  }
  if (innerDeclared.type !== "TSTypeLiteral") return null;
  const member = innerDeclared.members[0];
  if (member?.type !== "TSIndexSignature" || member.typeAnnotation === null || member.typeAnnotation === undefined ||
    member.parameters.length !== 1 || member.parameters[0]?.typeAnnotation?.typeAnnotation.type !== "TSStringKeyword") return null;
  const scope = sourceCode.getScope(annotation);
  if (findTypeBinding(scope, "Record") !== null) return null;
  const valueText = sourceCode.getText(member.typeAnnotation.typeAnnotation);
  if (readonlyName !== null) {
    return { target: innerDeclared, text: `Record<${alias}, ${valueText}>` };
  }
  if (member.readonly === true) {
    if (findTypeBinding(scope, "Readonly") !== null) return null;
    return { target: innerDeclared, text: `Readonly<Record<${alias}, ${valueText}>>` };
  }
  return { target: innerDeclared, text: `Record<${alias}, ${valueText}>` };
}

function aliasResolvesToSymbol(
  sourceCode: SourceCode,
  annotation: ESTree.TSTypeAnnotation,
  alias: string,
  aliasSymbol: TsSymbol,
  native: NativeTypes,
): boolean {
  const binding = findTypeBinding(sourceCode.getScope(annotation), alias);
  if (binding === null) return false;
  const typeDefs = binding.defs.filter((def) => def.isTypeDefinition);
  const defs = typeDefs.length > 0 ? typeDefs : binding.defs;
  const tsNodes = defs.map((def) => native.node(def.name)).filter((node) => node !== undefined);
  if (tsNodes.length === 0) return false;
  const target = canonicalSymbol(aliasSymbol, native);
  return native.checker.getSymbolAtLocation(tsNodes).some(
    (symbol) => symbol !== undefined && canonicalSymbol(symbol, native).id === target.id,
  );
}

function canonicalSymbol(symbol: TsSymbol, native: NativeTypes): TsSymbol {
  return (symbol.flags & native.sync.SymbolFlags.Alias) !== 0
    ? native.checker.getAliasedSymbol(symbol)
    : symbol;
}

function partialTableAdvice(
  candidate: PartialTable,
  native: NativeTypes,
  sourceCode: SourceCode,
  exportedNames: ReadonlySet<string>,
): ReportFinding | undefined {
  const { annotation, initializer, partialName, recordName, keyTypeNode } = candidate;
  const { checker, file, sync } = native;
  const symbols = file.symbolsOf([partialName, recordName]);
  if (!file.isDefaultLibrarySymbol(symbols[0]) || !file.isDefaultLibrarySymbol(symbols[1])) return undefined;
  const keyTs = native.outerNode(keyTypeNode);
  if (keyTs === undefined) return undefined;
  const [keyType] = checker.getTypeAtLocation([keyTs]);
  if (keyType === undefined) return undefined;
  const keys = finiteKeyUnion([keyType], sync.TypeFlags.Null | sync.TypeFlags.Undefined);
  if (keys === undefined) return undefined;
  const present = new Set(initializer.properties.map(getPropertyName));
  if (present.has("__proto__")) return undefined;
  const exactStringUnion = unionMembers(keyType).every((part) => part.isStringLiteralType());
  const alias = exactStringUnion ? keyType.getAliasSymbol()?.name : undefined;
  const missing = [...keys].filter((key) => !present.has(key)).sort();
  const replacement = missing.length === 0 && present.size === keys.size && exactStringUnion
    ? partialReplacement(candidate, native, sourceCode, exportedNames)
    : null;
  return {
    node: annotation,
    messageId: "partial",
    data: {
      domain: alias ?? "the finite key union",
      missing: missing.length > 0
        ? ` Add explicit entries (such as \`undefined\` or \`null\`) for ${missing.map((key) => JSON.stringify(key)).join(", ")}.`
        : "",
    },
    replacement,
  };
}

function partialReplacement(
  { annotation, initializer, exported, variable, partialNode, partialInnerNode, readonlyNames, valueTypeNode }: PartialTable,
  native: NativeTypes,
  sourceCode: SourceCode,
  exportedNames: ReadonlySet<string>,
): TextReplacement | null {
  const readonlyBuiltin = readonlyNames.length === 0 ||
    native.file.symbolsOf(readonlyNames).every((symbol) => native.file.isDefaultLibrarySymbol(symbol));
  if (exported || sourceCode.getCommentsInside(annotation).length > 0 || !readonlyBuiltin ||
    !partialReferencesSafe(variable, sourceCode, exportedNames) ||
    !tableTypeStaysLocal(variable, sourceCode, { spreadIsSafe: false, acceptsRead: lookupTypeStaysLocal }) ||
    !partialValuesMatchContract(initializer, valueTypeNode, native)) return null;
  return { target: partialNode, text: sourceCode.getText(partialInnerNode) };
}

function partialReferencesSafe(root: TsVariable, sourceCode: SourceCode, exportedNames: ReadonlySet<string>): boolean {
  const pending = [root];
  const seen = new Set<TsVariable>();
  for (let current = pending.pop(); current !== undefined; current = pending.pop()) {
    if (seen.has(current)) continue;
    seen.add(current);
    for (const reference of current.references) {
      if (reference.init === true) continue;
      const result = partialReferenceOutcome(reference, sourceCode, exportedNames);
      if (result === "unsafe") return false;
      if (result !== "safe") pending.push(result);
    }
  }
  return true;
}

function partialReferenceOutcome(
  reference: TsVariable["references"][number],
  sourceCode: SourceCode,
  exportedNames: ReadonlySet<string>,
): "safe" | "unsafe" | TsVariable {
  if (typeOnlyReference(reference) || reference.isWrite()) return "unsafe";
  const value = outerExpression(reference.identifier);
  const parent = parentOf(value);
  if (isTableWrite(parent, value)) return "unsafe";
  if (parent?.type !== "VariableDeclarator" || parent.init !== value ||
    parent.id.type !== "Identifier" || parent.id.typeAnnotation) return "safe";
  const aliasId = parent.id;
  const aliasDeclaration = parentOf(parent);
  if ((aliasDeclaration !== null && parentOf(aliasDeclaration)?.type === "ExportNamedDeclaration") || exportedNames.has(aliasId.name)) return "unsafe";
  const alias = sourceCode.getDeclaredVariables(parent).find((candidate) => candidate.identifiers.includes(aliasId));
  return alias === undefined ? "safe" : tsVariable(alias);
}

function partialValuesMatchContract(initializer: ESTree.ObjectExpression, valueTypeNode: ESTree.TSType, native: NativeTypes): boolean {
  const valueTs = native.outerNode(valueTypeNode);
  if (valueTs === undefined) return false;
  const propertyNodes = [];
  for (const property of initializer.properties) {
    if (property.type !== "Property") return false;
    const node = property.method ? functionNode(native, property.value) : native.outerNode(property.value);
    if (node === undefined) return false;
    propertyNodes.push(node);
  }
  const [valueType, ...propertyTypes] = native.checker.getTypeAtLocation([valueTs, ...propertyNodes]);
  if (valueType === undefined || propertyTypes.length !== propertyNodes.length) return false;
  const valueAllowsUndefined = typePermitsUndefined(valueType, native);
  return propertyTypes.every((propertyType) =>
    (valueAllowsUndefined || !typePermitsUndefined(propertyType, native)) &&
    native.checker.isTypeAssignableTo(propertyType, valueType),
  );
}

function typePermitsUndefined(type: Type, native: NativeTypes): boolean {
  const { Undefined, Any, Unknown, Void } = native.sync.TypeFlags;
  return unionMembers(type).some((part) => (part.flags & (Undefined | Any | Unknown | Void)) !== 0);
}

function finiteKeyUnion(keyTypes: readonly Type[], nullishFlags: number): Set<string> | undefined {
  const keys = new Set<string>();
  for (const type of keyTypes) {
    const parts = unionMembers(type).filter((part) => (part.flags & nullishFlags) === 0);
    if (parts.length === 0 || parts.length > MAX_KEYS) return undefined;
    for (const part of parts) {
      if (!part.isStringLiteralType()) return undefined;
      keys.add(part.value);
    }
  }
  return keys.size >= 2 && keys.size <= MAX_KEYS ? keys : undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: { description: "Declare a total record for closed registries indexed by a finite string union.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      map: "Declare a total record for {{domain}} so new keys require entries. Preserve missing-key fallbacks for untrusted inputs and keep extracted callbacks unbound.",
      total: "Declare a total record for {{domain}} so new keys require entries.{{missing}}",
      partial: "Declare a total `Record<{{domain}}, Value | undefined>` instead of `Partial<Record<...>>` so new keys require an explicit entry.{{missing}}",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    const exportedNames = new Set<string>();
    return {
      before() {
        candidates = [];
        exportedNames.clear();
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      Program(node: ESTree.Program) {
        collectExportedNames(node, exportedNames);
      },
      VariableDeclarator(node) {
        const declaration = parentOf(node);
        if (declaration === null || !isModuleLevelConst(declaration) ||
          node.id.type !== "Identifier") return;
        const annotation = node.id.typeAnnotation;
        if (!annotation) return;
        const checked = stringRecordAnnotation(annotation.typeAnnotation) ? satisfiesTable(node.init) : null;
        const initializer = checked?.initializer ?? node.init;
        const exported = parentOf(declaration)?.type === "ExportNamedDeclaration" || exportedNames.has(node.id.name);
        if (initializer?.type === "NewExpression" && !exported) {
          const table = mapTable(node, annotation, context.sourceCode);
          if (table !== undefined) candidates.push(table);
          return;
        }
        if (initializer?.type !== "ObjectExpression") return;
        const partial = partialRecordAnnotation(checked?.type ?? annotation.typeAnnotation);
        if (partial !== null) {
          const variable = staticObjectTableVariable(node, initializer, context.sourceCode);
          if (variable !== null) {
            candidates.push({ kind: "partialRecord", annotation: checked?.type ?? annotation, initializer, exported, variable, ...partial });
          }
          return;
        }
        if (checked !== null || !stringRecordAnnotation(annotation.typeAnnotation)) return;
        const reads = closedRegistryMembers(node, context.sourceCode);
        if (reads === undefined) return;
        const lookups = registryLookups(reads);
        if (lookups !== undefined) {
          candidates.push({ kind: "stringIndex", annotation, initializer, exported, ...lookups });
        }
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const sourceCode = context.sourceCode;
        const findings = tsrsServices(context)?.run((file): ReportFinding[] => {
          const native = nativeTypes(file);
          if (!native.ast.isExternalModule(native.source)) return [];
          const reported: ReportFinding[] = [];
          for (const candidate of candidates) {
            if (candidate.kind === "map") {
              const finding = mapAdvice(candidate, native);
              if (finding !== undefined) reported.push(finding);
              continue;
            }
            const finding = candidate.kind === "partialRecord"
              ? partialTableAdvice(candidate, native, sourceCode, exportedNames)
              : registryAdvice(candidate, native, sourceCode);
            if (finding !== undefined) reported.push(finding);
          }
          return reported;
        });
        for (const finding of findings ?? []) {
          const { replacement } = finding;
          context.report({
            node: finding.node,
            messageId: finding.messageId,
            data: finding.data,
            // The table's type reaches code through inference, where the edit can stop compiling, so callers decide.
            ...(replacement !== null && {
              suggest: [{
                messageId: finding.messageId,
                data: finding.data,
                fix: (fixer: Fixer) => fixer.replaceText(replacement.target, replacement.text),
              }],
            }),
          });
        }
      },
    };
  },
});
