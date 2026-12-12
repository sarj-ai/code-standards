/** @fileoverview prefer-total-union-record — preserve finite key contracts at computed lookups and static union lookup tables. */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode, tsVariable } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { hasIdentifierNamed } from "../utils/unused-private-binding.js";
import { closedRegistryMembers, hasUnknownContract } from "./no-known-value-widening.js";

const NAME = "prefer-total-union-record";
const MAX_KEYS = 64;

interface Registry {
  readonly kind: "stringIndex";
  readonly annotation: ESTree.TSTypeAnnotation;
  readonly initializer: ESTree.ObjectExpression;
  readonly indices: readonly ESTree.Expression[];
  readonly staticKeys: ReadonlySet<string>;
}

interface PartialTable {
  readonly kind: "partialRecord";
  readonly annotation: ESTree.TSTypeAnnotation;
  readonly initializer: ESTree.ObjectExpression;
  readonly partialName: ESTree.IdentifierReference;
  readonly recordName: ESTree.IdentifierReference;
  readonly keyTypeNode: ESTree.TSType;
}

type Candidate = Registry | PartialTable;

interface ReportFinding {
  readonly node: ESTree.TSTypeAnnotation;
  readonly messageId: "total" | "partial";
  readonly data: { readonly domain: string; readonly missing: string };
}

function isModuleLevelConst(declaration: Node | null): boolean {
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const owner = parentOf(declaration);
  return owner?.type === "Program" ||
    (owner?.type === "ExportNamedDeclaration" && parentOf(owner)?.type === "Program");
}

function stringRecordAnnotation(node: ESTree.TSType): boolean {
  if (node.type === "TSTypeLiteral") return node.members.length === 1 && node.members[0]?.type === "TSIndexSignature";
  return node.type === "TSTypeReference" && node.typeName.type === "Identifier" && node.typeName.name === "Record" &&
    node.typeArguments?.params.length === 2 && node.typeArguments.params[0]?.type === "TSStringKeyword";
}

function partialRecordAnnotation(raw: ESTree.TSType): Omit<PartialTable, "kind" | "annotation" | "initializer"> | null {
  const outer = unwrapReadonly(raw);
  if (outer.type !== "TSTypeReference" || outer.typeName.type !== "Identifier" || outer.typeName.name !== "Partial" ||
    outer.typeArguments?.params.length !== 1 || outer.typeArguments.params[0] === undefined) return null;
  const inner = unwrapReadonly(outer.typeArguments.params[0]);
  if (inner.type !== "TSTypeReference" || inner.typeName.type !== "Identifier" || inner.typeName.name !== "Record" ||
    inner.typeArguments?.params.length !== 2 || inner.typeArguments.params[0] === undefined) return null;
  return { partialName: outer.typeName, recordName: inner.typeName, keyTypeNode: inner.typeArguments.params[0] };
}

function unwrapReadonly(node: ESTree.TSType): ESTree.TSType {
  if (node.type === "TSTypeReference" && node.typeName.type === "Identifier" && node.typeName.name === "Readonly" &&
    node.typeArguments?.params.length === 1 && node.typeArguments.params[0] !== undefined) {
    return node.typeArguments.params[0];
  }
  return node;
}

function isStaticObjectTable(node: ESTree.VariableDeclarator, source: SourceCode): boolean {
  if (node.id.type !== "Identifier" || node.init?.type !== "ObjectExpression" ||
    node.init.properties.length === 0 || node.init.properties.some((property) =>
      property.type !== "Property" || property.computed || property.kind !== "init") ||
    hasIdentifierNamed(source, "eval")) return false;
  const identifier = node.id;
  const found = source.getDeclaredVariables(node).find((candidate) => candidate.identifiers.includes(identifier));
  const variable = found === undefined ? undefined : tsVariable(found);
  if (variable === undefined || variable.scope.type === "global" || !stableValueBinding(variable)) return false;
  for (const reference of variable.references) {
    if (reference.init === true) continue;
    const value = outerExpression(reference.identifier);
    const parent = parentOf(value);
    if ((parent?.type === "MemberExpression" && parent.object === value && writtenMember(parent)) ||
      (parent?.type === "CallExpression" && parent.arguments[0] === value &&
        parent.callee.type === "MemberExpression" && parent.callee.object.type === "Identifier" &&
        parent.callee.object.name === "Object" && getPropertyName(parent.callee) === "assign")) return false;
  }
  return true;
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
  return indices.length > 0 ? { staticKeys, indices } : undefined;
}

function registryAdvice({ annotation, initializer, indices, staticKeys }: Registry, native: NativeTypes) {
  const { checker, file, sync } = native;
  const declared = annotation.typeAnnotation;
  if (declared.type === "TSTypeReference" && !file.isDefaultLibrarySymbol(file.symbolsOf([declared.typeName])[0])) return undefined;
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
  const alias = first !== undefined && allKeys.size === keys.size && keyTypes.every((type) => type.id === first.id) &&
      unionMembers(first).every((part) => part.isStringLiteralType())
    ? first.getAliasSymbol()?.name : undefined;
  const missing = [...allKeys].filter((key) => !present.has(key)).sort();
  return {
    domain: alias ?? "the finite key union",
    missing: missing.length > 0 ? ` Add entries for ${missing.map((key) => JSON.stringify(key)).join(", ")}.` : "",
  };
}

function partialTableAdvice({ initializer, partialName, recordName, keyTypeNode }: PartialTable, native: NativeTypes) {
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
  const alias = unionMembers(keyType).every((part) => part.isStringLiteralType())
    ? keyType.getAliasSymbol()?.name : undefined;
  const missing = [...keys].filter((key) => !present.has(key)).sort();
  return {
    domain: alias ?? "the finite key union",
    missing: missing.length > 0
      ? ` Add explicit entries (such as \`undefined\` or \`null\`) for ${missing.map((key) => JSON.stringify(key)).join(", ")}.`
      : "",
  };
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
    docs: { description: "Declare a total record for closed registries indexed by a finite string union.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      total: "Declare a total record for {{domain}} so new keys require entries.{{missing}}",
      partial: "Declare a total `Record<{{domain}}, Value | undefined>` instead of `Partial<Record<...>>` so new keys require an explicit entry.{{missing}}",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    return {
      before() {
        candidates = [];
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      VariableDeclarator(node) {
        const declaration = parentOf(node);
        if (!isModuleLevelConst(declaration) ||
          node.id.type !== "Identifier" || node.init?.type !== "ObjectExpression") return;
        const annotation = node.id.typeAnnotation;
        if (!annotation) return;
        const partial = partialRecordAnnotation(annotation.typeAnnotation);
        if (partial !== null) {
          if (isStaticObjectTable(node, context.sourceCode)) {
            candidates.push({ kind: "partialRecord", annotation, initializer: node.init, ...partial });
          }
          return;
        }
        if (!stringRecordAnnotation(annotation.typeAnnotation)) return;
        const reads = closedRegistryMembers(node, context.sourceCode);
        if (reads === undefined) return;
        const lookups = registryLookups(reads);
        if (lookups !== undefined) candidates.push({ kind: "stringIndex", annotation, initializer: node.init, ...lookups });
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const findings = tsrsServices(context)?.run((file): ReportFinding[] => {
          const native = nativeTypes(file);
          if (!native.ast.isExternalModule(native.source)) return [];
          const reported: ReportFinding[] = [];
          for (const candidate of candidates) {
            if (candidate.kind === "partialRecord") {
              const data = partialTableAdvice(candidate, native);
              if (data !== undefined) reported.push({ node: candidate.annotation, messageId: "partial", data });
            } else {
              const data = registryAdvice(candidate, native);
              if (data !== undefined) reported.push({ node: candidate.annotation, messageId: "total", data });
            }
          }
          return reported;
        });
        for (const finding of findings ?? []) context.report(finding);
      },
    };
  },
});
