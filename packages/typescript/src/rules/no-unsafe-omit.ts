/**
 * @fileoverview no-unsafe-omit — catch statically dead keys in `Omit<T, K>` and dead exclusions in `Exclude<U, V>`.
 *
 * Built-in `Omit<T, K>` constrains `K` only to `keyof any`, and `Exclude<U, V>`
 * does not require `V` to overlap `U`. Typos or stale field/variant names after
 * refactors compile silently and leave the resulting type unchanged.
 */

import type { ClassDeclaration, InterfaceDeclaration } from "tsrs/ast";
import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild } from "../utils/ast.js";
import { declarationNode, nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import type { TsrsServices } from "../utils/tsrs-services.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-unsafe-omit";
const MAX_DISPLAY = 3;

interface TypeOpCandidate {
  readonly kind: "Omit" | "Exclude";
  readonly nameNode: ESTree.IdentifierReference;
  readonly targetNode: ESTree.TSType;
  readonly argNode: ESTree.TSType;
}

interface Finding {
  readonly node: ESTree.TSType;
  readonly messageId: "unknownOmitKey" | "deadExcludeMember";
  readonly items: string;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Ensure every key omitted by Omit or excluded by Exclude exists in the target contract.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unknownOmitKey:
        "Omit key {{items}} does not exist on the target type; typos or renamed fields compile silently under built-in `Omit`.",
      deadExcludeMember:
        "Exclude member {{items}} matches no member of the union, so this exclusion has no effect.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: TypeOpCandidate[] = [];

    function collect(
      nameNode: ESTree.TSTypeName | ESTree.Expression,
      typeArguments: ESTree.TSTypeParameterInstantiation | null | undefined,
    ): void {
      if (nameNode.type !== "Identifier") return;
      const { name } = nameNode;
      if (name !== "Omit" && name !== "Exclude") return;
      const params = typeArguments?.params;
      if (params === undefined || params.length !== 2) return;
      const [targetNode, argNode] = params;
      if (targetNode === undefined || argNode === undefined) return;
      candidates.push({ kind: name, nameNode, targetNode, argNode });
    }

    return {
      before() {
        candidates = [];
        if (isGeneratedFile(context, context.sourceCode.text)) {
          tsrs = null;
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      TSTypeReference(node) {
        collect(node.typeName, node.typeArguments);
      },
      TSInterfaceHeritage(node) {
        collect(node.expression, node.typeArguments);
      },
      TSClassImplements(node) {
        collect(node.expression, node.typeArguments);
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const findings = tsrs.run((file) => evaluateCandidates(nativeTypes(file), candidates));
        for (const finding of findings ?? []) {
          context.report({
            node: finding.node,
            messageId: finding.messageId,
            data: { items: finding.items },
          });
        }
      },
    };
  },
});

function evaluateCandidates(native: NativeTypes, candidates: readonly TypeOpCandidate[]): Finding[] {
  const { checker, file } = native;
  const symbols = file.symbolsOf(candidates.map((item) => item.nameNode));
  const findings: Finding[] = [];

  for (let i = 0; i < candidates.length; i += 1) {
    const candidate = candidates[i];
    if (candidate === undefined || !file.isDefaultLibrarySymbol(symbols[i])) continue;
    const targetTs = native.outerNode(candidate.targetNode);
    const argTs = native.outerNode(candidate.argNode);
    if (targetTs === undefined || argTs === undefined) continue;
    const [targetType, argType] = checker.getTypeAtLocation([targetTs, argTs]);
    if (targetType === undefined || argType === undefined) continue;

    if (candidate.kind === "Omit") {
      const missing = checkOmit(candidate, targetType, argType, native);
      if (missing !== null) {
        findings.push({ node: candidate.argNode, messageId: "unknownOmitKey", items: formatItems(missing) });
      }
    } else {
      const dead = checkExclude(candidate, targetType, argType, native);
      if (dead !== null) {
        findings.push({ node: candidate.argNode, messageId: "deadExcludeMember", items: formatItems(dead) });
      }
    }
  }
  return findings;
}

/** Assignability and mapped keys may stay undecided until the caller supplies the type argument. */
function mentionsTypeParameter(operands: readonly ESTree.TSType[], native: NativeTypes): boolean {
  const names: Node[] = [];
  const visit = (node: Node): void => {
    if (node.type === "Identifier") names.push(node);
    forEachOwnAstChild(node, visit);
  };
  operands.forEach(visit);
  const { TypeParameter } = native.sync.SymbolFlags;
  return native.file.symbolsOf(names).some((symbol) => symbol !== undefined && (symbol.flags & TypeParameter) !== 0);
}

function hasMappedPart(type: Type): boolean {
  return type.isUnionType() || type.isIntersectionType()
    ? type.getTypes().some(hasMappedPart)
    : type.isMappedType();
}

/** A base that resolves to `any`, such as one from a package that is not installed, adds no known keys. */
function extendsAny(type: Type, native: NativeTypes, seen: Set<number>): boolean {
  if (seen.has(type.id)) return false;
  seen.add(type.id);
  if (type.isUnionType() || type.isIntersectionType()) return type.getTypes().some((part) => extendsAny(part, native, seen));
  const { ast, checker, sync } = native;
  const { ClassDeclaration, ExtendsKeyword, InterfaceDeclaration } = ast.SyntaxKind;
  return (type.getSymbol()?.declarations ?? [])
    .filter((handle) => handle.kind === InterfaceDeclaration || handle.kind === ClassDeclaration)
    .flatMap((handle) => (declarationNode(native, handle) as ClassDeclaration | InterfaceDeclaration | undefined)?.heritageClauses ?? [])
    .filter((clause) => clause.token === ExtendsKeyword)
    .flatMap((clause) => checker.getTypeAtLocation([...clause.types]))
    .some((base) => base !== undefined && ((base.flags & sync.TypeFlags.Any) !== 0 || extendsAny(base, native, seen)));
}

function checkOmit(
  candidate: TypeOpCandidate,
  target: Type,
  keys: Type,
  native: NativeTypes,
): readonly string[] | null {
  if (hasUnresolvedOrDynamicFlags(target, native)) return null;
  const { checker, sync } = native;
  const flags = sync.TypeFlags;
  const keyParts = unionMembers(keys);
  if (keyParts.length === 0) return null;

  const indexInfos = checker.getIndexInfosOfType(target);
  const indexes = {
    stringIndex: indexInfos.some((info) =>
      (info.keyType.flags & (flags.String | flags.TemplateLiteral | flags.StringMapping)) !== 0),
    numberIndex: indexInfos.some((info) => (info.keyType.flags & flags.Number) !== 0),
  };

  const missing: string[] = [];
  for (const part of keyParts) {
    const missingKey = missingOmitLiteralKey(part, target, indexes, native);
    if (missingKey !== null) missing.push(missingKey);
  }
  if (
    missing.length === 0 ||
    (hasMappedPart(target) && mentionsTypeParameter([candidate.targetNode], native)) ||
    extendsAny(target, native, new Set())
  ) return null;
  return [...new Set(missing)];
}

function missingOmitLiteralKey(
  part: Type,
  target: Type,
  indexes: { readonly stringIndex: boolean; readonly numberIndex: boolean },
  native: NativeTypes,
): string | null {
  if (part.isStringLiteralType()) {
    if (indexes.stringIndex || (indexes.numberIndex && isNumericKey(part.value))) return null;
    return native.checker.getPropertyOfType(target, part.value) === undefined ? JSON.stringify(part.value) : null;
  }
  if (part.isNumberLiteralType()) {
    if (indexes.numberIndex || indexes.stringIndex) return null;
    return native.checker.getPropertyOfType(target, String(part.value)) === undefined ? String(part.value) : null;
  }
  return null;
}

function hasUnresolvedOrDynamicFlags(type: Type, native: NativeTypes): boolean {
  const flags = native.sync.TypeFlags;
  const skip = flags.Any | flags.Unknown | flags.Never | flags.TypeParameter | flags.Conditional |
    flags.Index | flags.IndexedAccess | flags.Substitution | flags.NonPrimitive | flags.Void | flags.Null | flags.Undefined;
  if ((type.flags & skip) !== 0) return true;
  if (type.isUnionType() || type.isIntersectionType()) {
    return type.getTypes().some((part) => (part.flags & skip) !== 0);
  }
  return false;
}

function isNumericKey(value: string): boolean {
  if (value.length === 0) return false;
  const parsed = Number(value);
  return Number.isFinite(parsed) && String(parsed) === value;
}

function checkExclude(
  candidate: TypeOpCandidate,
  domain: Type,
  excluded: Type,
  native: NativeTypes,
): readonly string[] | null {
  if (hasOpenExcludeDomain(domain, native)) return null;
  const { checker, sync } = native;
  const flags = sync.TypeFlags;
  const skipPart = flags.Any | flags.Unknown | flags.Never | flags.TypeParameter | flags.Conditional |
    flags.IndexedAccess | flags.Substitution | flags.Null | flags.Undefined;
  const domainMembers = unionMembers(domain);
  const excludedParts = unionMembers(excluded);
  if (domainMembers.length === 0 || excludedParts.length === 0) return null;

  const dead: string[] = [];
  for (const part of excludedParts) {
    if ((part.flags & skipPart) !== 0) continue;
    if (!domainMembers.some((member) => checker.isTypeAssignableTo(member, part))) {
      dead.push(checker.typeToString(part));
    }
  }
  return dead.length > 0 && !mentionsTypeParameter([candidate.targetNode, candidate.argNode], native) ? [...new Set(dead)] : null;
}

function hasOpenExcludeDomain(type: Type, native: NativeTypes): boolean {
  const flags = native.sync.TypeFlags;
  const skip = flags.Any | flags.Unknown | flags.Never | flags.TypeParameter | flags.Conditional |
    flags.Index | flags.IndexedAccess | flags.Substitution | flags.String | flags.Number | flags.BigInt |
    flags.ESSymbol | flags.NonPrimitive | flags.TemplateLiteral | flags.StringMapping;
  return unionMembers(type).some((part) => (part.flags & skip) !== 0);
}

function formatItems(items: readonly string[]): string {
  const shown = items.slice(0, MAX_DISPLAY);
  const rest = items.length - shown.length;
  return rest > 0 ? `${shown.join(", ")} (and ${String(rest)} more)` : shown.join(", ");
}
