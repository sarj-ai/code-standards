/**
 * @fileoverview no-length-guard-index-zero — destructure the first array element instead of guarding length and re-checking index zero.
 */

import type { Comment, Fixer } from "@oxlint/plugins";
import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isErasedExpression, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-length-guard-index-zero";
const MAX_SOURCE_LENGTH = 200_000;
const ARRAY_MUTATORS: ReadonlySet<string> = new Set([
  "push",
  "pop",
  "shift",
  "unshift",
  "splice",
  "reverse",
  "sort",
  "fill",
  "copyWithin",
]);
const ARRAY_LIKE_DOM_TYPES: ReadonlySet<string> = new Set([
  "FileList",
  "NodeList",
  "NodeListOf",
  "HTMLCollection",
  "HTMLCollectionOf",
]);
const ARRAY_SUBTYPE_LIB_TYPES: ReadonlySet<string> = new Set([
  "RegExpMatchArray",
  "RegExpExecArray",
]);
const NULLISH_RHS_NEEDS_PARENS: ReadonlySet<string> = new Set([
  "ConditionalExpression",
  "AssignmentExpression",
  "ArrowFunctionExpression",
  "YieldExpression",
  "SequenceExpression",
]);

type BlindSensitivity = "undefined-only" | "nullish" | "truthy";
type ElementSafety = "none" | BlindSensitivity;
type IndexZeroAccess = "[0]" | ".at(0)";
type PreferredIndexAccess = IndexZeroAccess | null;
type ReadContext = "statement" | "expression";

interface TargetTypeVerdict {
  readonly safety: ElementSafety;
  readonly preferredAccessForBracket: PreferredIndexAccess;
  readonly hasAtMethod: boolean;
}

const NONE_VERDICT: TargetTypeVerdict = {
  safety: "none",
  preferredAccessForBracket: null,
  hasAtMethod: false,
};

interface RewriteTarget {
  readonly kind: "ternary" | "return";
  readonly range: readonly [number, number];
  readonly positiveExpression: Node;
  readonly fallbackExpression: Node;
  readonly endStatement: ESTree.Statement | null;
  readonly lastReturnStatement: ESTree.ReturnStatement | null;
}

interface BlindRead {
  readonly readNode: Node;
  readonly access: IndexZeroAccess;
  readonly sensitivity: BlindSensitivity;
}

type ScanVerdict =
  | { readonly kind: "found"; readonly read: BlindRead }
  | { readonly kind: "mutated" }
  | { readonly kind: "none" };

interface LengthGuard {
  readonly reportNode: Node;
  readonly target: Node;
  readonly singleton: boolean;
}

interface Candidate {
  readonly guard: LengthGuard;
  readonly read: BlindRead;
  readonly targetText: string;
  readonly rewrite: RewriteTarget | null;
}

interface WinningCandidate {
  readonly candidate: Candidate;
  readonly verdict: TargetTypeVerdict;
}

interface StatementSlice {
  readonly list: readonly ESTree.Statement[];
  readonly startIndex: number;
}

const SAFETY_RANK: Readonly<Record<ElementSafety, number>> = {
  none: 0,
  "undefined-only": 1,
  nullish: 2,
  truthy: 3,
};

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Destructure the first array element and narrow it instead of guarding length and re-checking index zero.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noLengthGuardIndexZero:
        "Checking `{{target}}.length` before reading `{{target}}{{access}}` with a non-null assertion, optional chain, fallback, or extra guard drops the witness. Destructure `const [first] = {{target}}` and narrow `first !== undefined` instead.",
      noSingletonLengthGuardIndexZero:
        "Checking `{{target}}.length` for a single element before reading `{{target}}{{access}}` with extra narrowing drops the witness. Destructure `const [only, extra] = {{target}}` and check `only !== undefined && extra === undefined` instead.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    function record(guard: LengthGuard, read: BlindRead, rewrite: RewriteTarget | null = null): void {
      candidates.push({ guard, read, targetText: context.sourceCode.getText(guard.target), rewrite });
    }

    function checkIfStatement(node: ESTree.IfStatement): void {
      const source = context.sourceCode;
      for (const guard of positiveLengthGuards(node.test, source)) {
        const verdict = scanForBlindIndexZero(node.consequent, guard.target, source, "statement");
        if (verdict.kind === "found") record(guard, verdict.read, positiveIfRewrite(node, guard));
      }
      const negGuards = negativeLengthGuards(node.test, source);
      if (negGuards.length === 0) return;
      checkIfNegativeGuards(node, negGuards, source);
    }

    function checkIfNegativeGuards(
      node: ESTree.IfStatement,
      negGuards: readonly LengthGuard[],
      source: SourceCode,
    ): void {
      const consequentExits = alwaysExits(node.consequent);
      if (node.alternate !== null) {
        const following = consequentExits && !alwaysExits(node.alternate) ? followingSlice(node) : null;
        for (const emptyGuard of negGuards) {
          const altVerdict = scanForBlindIndexZero(node.alternate, emptyGuard.target, source, "statement");
          if (altVerdict.kind === "found") {
            record(emptyGuard, altVerdict.read, negativeIfElseRewrite(node, emptyGuard));
          } else if (altVerdict.kind === "none" && following !== null) {
            const followVerdict = scanStatementsForBlindIndexZero(following, emptyGuard.target, source);
            if (followVerdict.kind === "found") record(emptyGuard, followVerdict.read);
          }
        }
        return;
      }
      if (!consequentExits) return;
      const following = followingSlice(node);
      if (following === null) return;
      for (const emptyGuard of negGuards) {
        const verdict = scanStatementsForBlindIndexZero(following, emptyGuard.target, source);
        if (verdict.kind === "found") {
          record(emptyGuard, verdict.read, negativeIfAdjacentRewrite(node, emptyGuard, following));
        }
      }
    }

    function checkLogicalExpression(node: ESTree.LogicalExpression): void {
      if (node.operator !== "&&" && node.operator !== "||") return;
      const parent = parentOf(outerExpression(node));
      if (parent?.type === "LogicalExpression" && parent.operator === node.operator) return;
      const source = context.sourceCode;
      const terms = flattenLogical(node, node.operator);
      if (node.operator === "&&") {
        checkConjunctionTerms(terms, source);
      } else {
        checkDisjunctionTerms(terms, source);
      }
    }

    function checkConjunctionTerms(terms: readonly Node[], source: SourceCode): void {
      for (let i = 0; i < terms.length - 1; i += 1) {
        const term = terms[i];
        if (term === undefined) continue;
        const guard = singlePositiveLengthGuard(term, source);
        if (guard === null) continue;
        const verdict = scanTermsForBlindIndexZero(terms, i + 1, guard.target, source);
        if (verdict.kind === "found") record(guard, verdict.read);
      }
    }

    function checkDisjunctionTerms(terms: readonly Node[], source: SourceCode): void {
      for (let i = 0; i < terms.length - 1; i += 1) {
        const term = terms[i];
        if (term === undefined) continue;
        const guard = singleNegativeLengthGuard(term, source);
        if (guard === null || !isIndependentOfPriorTerms(guard.target, terms, i, source)) continue;
        const verdict = scanTermsForBlindIndexZero(terms, i + 1, guard.target, source);
        if (verdict.kind === "found") record(guard, verdict.read);
      }
    }

    function checkConditionalExpression(node: ESTree.ConditionalExpression): void {
      const source = context.sourceCode;
      for (const guard of positiveLengthGuards(node.test, source)) {
        const verdict = scanForBlindIndexZero(node.consequent, guard.target, source, "expression");
        if (verdict.kind === "found") {
          record(guard, verdict.read, ternaryRewrite(node, guard, node.consequent, node.alternate));
        }
      }
      for (const emptyGuard of negativeLengthGuards(node.test, source)) {
        const verdict = scanForBlindIndexZero(node.alternate, emptyGuard.target, source, "expression");
        if (verdict.kind === "found") {
          record(emptyGuard, verdict.read, ternaryRewrite(node, emptyGuard, node.alternate, node.consequent));
        }
      }
    }

    return {
      before() {
        tsrs = null;
        candidates = [];
        const source = context.sourceCode;
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          !source.text.includes(".length") ||
          (!source.text.includes("[0]") && !source.text.includes(".at(0)"))
        ) {
          return false;
        }
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, source.text)) {
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      IfStatement: checkIfStatement,
      LogicalExpression: checkLogicalExpression,
      ConditionalExpression: checkConditionalExpression,
      "Program:exit"() {
        try {
          if (tsrs === null || candidates.length === 0) return;
          const verdicts = tsrs.run((file) => {
            const native = nativeTypes(file);
            const uncheckedIndexedAccess = native.program.getCompilerOptions()["noUncheckedIndexedAccess"] === true;
            const types = native.file.typesOf(candidates.map((item) => item.guard.target)) as (Type | undefined)[];
            const typeVerdicts = new Map<Type, TargetTypeVerdict>();
            return types.map((type) => {
              if (type === undefined) return NONE_VERDICT;
              const cached = typeVerdicts.get(type);
              if (cached !== undefined) return cached;
              const verdict = evaluateTargetType(native, type, uncheckedIndexedAccess);
              typeVerdicts.set(type, verdict);
              return verdict;
            });
          });
          if (verdicts === null) return;
          const winners = selectWinningCandidates(candidates, verdicts);
          const comments = winners.length > 0 ? context.sourceCode.getAllComments() : [];
          for (const { candidate, verdict } of winners) {
            const fix = buildSafeFix(candidate, verdict, context.sourceCode, comments);
            context.report({
              node: candidate.guard.reportNode,
              messageId: candidate.guard.singleton ? "noSingletonLengthGuardIndexZero" : "noLengthGuardIndexZero",
              data: { target: candidate.targetText, access: candidate.read.access },
              ...(fix !== null && { fix }),
            });
          }
        } finally {
          candidates = [];
          tsrs = null;
        }
      },
    };
  },
});

function ternaryRewrite(
  node: ESTree.ConditionalExpression,
  guard: LengthGuard,
  positiveExpression: Node,
  fallbackExpression: Node,
): RewriteTarget | null {
  if (guard.singleton || node.test !== guard.reportNode) return null;
  return {
    kind: "ternary",
    range: node.range,
    positiveExpression,
    fallbackExpression,
    endStatement: null,
    lastReturnStatement: null,
  };
}

function positiveIfRewrite(
  node: ESTree.IfStatement,
  guard: LengthGuard,
): RewriteTarget | null {
  if (guard.singleton || node.test !== guard.reportNode || !isStatementListChild(node)) return null;
  const positiveReturn = singleReturnStatement(node.consequent);
  if (positiveReturn === null || positiveReturn.argument === null) return null;
  if (node.alternate !== null) {
    const fallbackReturn = singleReturnStatement(node.alternate);
    if (fallbackReturn === null || fallbackReturn.argument === null) return null;
    return {
      kind: "return",
      range: node.range,
      positiveExpression: positiveReturn.argument,
      fallbackExpression: fallbackReturn.argument,
      endStatement: node,
      lastReturnStatement: fallbackReturn,
    };
  }
  const following = followingSlice(node);
  const nextStatement = following?.list[following.startIndex];
  if (nextStatement?.type !== "ReturnStatement" || nextStatement.argument === null) return null;
  return {
    kind: "return",
    range: [node.range[0], nextStatement.range[1]],
    positiveExpression: positiveReturn.argument,
    fallbackExpression: nextStatement.argument,
    endStatement: nextStatement,
    lastReturnStatement: nextStatement,
  };
}

function negativeIfElseRewrite(
  node: ESTree.IfStatement,
  guard: LengthGuard,
): RewriteTarget | null {
  if (guard.singleton || node.test !== guard.reportNode || !isStatementListChild(node) || node.alternate === null) {
    return null;
  }
  const fallbackReturn = singleReturnStatement(node.consequent);
  const positiveReturn = singleReturnStatement(node.alternate);
  if (
    fallbackReturn === null ||
    fallbackReturn.argument === null ||
    positiveReturn === null ||
    positiveReturn.argument === null
  ) {
    return null;
  }
  return {
    kind: "return",
    range: node.range,
    positiveExpression: positiveReturn.argument,
    fallbackExpression: fallbackReturn.argument,
    endStatement: node,
    lastReturnStatement: positiveReturn,
  };
}

function negativeIfAdjacentRewrite(
  node: ESTree.IfStatement,
  guard: LengthGuard,
  following: StatementSlice,
): RewriteTarget | null {
  if (guard.singleton || node.test !== guard.reportNode || node.alternate !== null) return null;
  const fallbackReturn = singleReturnStatement(node.consequent);
  const nextStatement = following.list[following.startIndex];
  if (
    fallbackReturn === null ||
    fallbackReturn.argument === null ||
    nextStatement?.type !== "ReturnStatement" ||
    nextStatement.argument === null
  ) {
    return null;
  }
  return {
    kind: "return",
    range: [node.range[0], nextStatement.range[1]],
    positiveExpression: nextStatement.argument,
    fallbackExpression: fallbackReturn.argument,
    endStatement: nextStatement,
    lastReturnStatement: nextStatement,
  };
}

function isStatementListChild(node: ESTree.IfStatement): boolean {
  const parent = parentOf(node);
  return parent?.type === "BlockStatement" || parent?.type === "Program" || parent?.type === "SwitchCase";
}

function singleReturnStatement(statement: ESTree.Statement): ESTree.ReturnStatement | null {
  if (statement.type === "ReturnStatement") return statement;
  if (statement.type !== "BlockStatement") return null;
  const [only, extra] = statement.body;
  return only?.type === "ReturnStatement" && extra === undefined ? only : null;
}

function buildSafeFix(
  candidate: Candidate,
  verdict: TargetTypeVerdict,
  source: SourceCode,
  comments: readonly Comment[],
): ((fixer: Fixer) => ReturnType<Fixer["replaceTextRange"]>) | null {
  const rewrite = candidate.rewrite;
  if (
    rewrite === null ||
    candidate.guard.singleton ||
    (verdict.safety !== "nullish" && verdict.safety !== "truthy") ||
    rewrite.positiveExpression.type !== "TSNonNullExpression" ||
    rewrite.positiveExpression.expression !== candidate.read.readNode
  ) {
    return null;
  }
  const receiver = rawReadReceiver(candidate.read.readNode);
  if (receiver === null || hasOptionalMember(receiver) || hasCommentInSpan(comments, rewrite.range[0], rewrite.range[1])) {
    return null;
  }
  const accessText = safeAccessText(candidate.read, receiver, verdict, source);
  if (accessText === null) return null;
  const coalesced = `${accessText} ?? ${formatNullishRhs(rewrite.fallbackExpression, source)}`;
  const replacement =
    rewrite.kind === "ternary"
      ? coalesced
      : `return ${coalesced}${needsReturnSemicolon(rewrite.endStatement, rewrite.lastReturnStatement, source) ? ";" : ""}`;
  return (fixer: Fixer) => fixer.replaceTextRange([rewrite.range[0], rewrite.range[1]], replacement);
}

function rawReadReceiver(readNode: Node): Node | null {
  if (readNode.type === "MemberExpression") {
    return isErasedExpression(readNode.object) ? null : readNode.object;
  }
  if (readNode.type === "CallExpression") {
    if (isErasedExpression(readNode.callee) || readNode.callee.type !== "MemberExpression") return null;
    return isErasedExpression(readNode.callee.object) ? null : readNode.callee.object;
  }
  return null;
}

function hasOptionalMember(node: Node): boolean {
  let current: Node = node;
  while (current.type === "MemberExpression") {
    if (current.optional) return true;
    current = current.object;
  }
  return current.type === "ChainExpression";
}

function hasCommentInSpan(comments: readonly Comment[], start: number, end: number): boolean {
  return comments.some((comment) => comment.range[0] < end && comment.range[1] > start);
}

function safeAccessText(
  read: BlindRead,
  receiver: Node,
  verdict: TargetTypeVerdict,
  source: SourceCode,
): string | null {
  if (read.access === ".at(0)") {
    return verdict.hasAtMethod ? source.getText(read.readNode) : null;
  }
  if (verdict.preferredAccessForBracket === "[0]") return source.getText(read.readNode);
  if (verdict.preferredAccessForBracket === ".at(0)") return `${source.getText(receiver)}.at(0)`;
  return null;
}

function formatNullishRhs(node: Node, source: SourceCode): string {
  const text = source.getText(node);
  const needsParens =
    NULLISH_RHS_NEEDS_PARENS.has(node.type) ||
    (node.type === "LogicalExpression" && node.operator !== "??");
  return needsParens ? `(${text})` : text;
}

function needsReturnSemicolon(
  endStatement: ESTree.Statement | null,
  lastReturn: ESTree.ReturnStatement | null,
  source: SourceCode,
): boolean {
  if (lastReturn === null || endStatement === null || source.getText(lastReturn).endsWith(";")) return true;
  const nextToken = source.getTokenAfter(endStatement);
  return nextToken !== null && nextToken.value !== "}" && nextToken.value !== ";";
}

function evaluateTargetType(
  native: NativeTypes,
  type: Type,
  uncheckedIndexedAccess: boolean,
): TargetTypeVerdict {
  const safety = elementSafety(native, type);
  if (safety !== "nullish" && safety !== "truthy") {
    return { safety, preferredAccessForBracket: null, hasAtMethod: false };
  }
  const flags = native.sync.TypeFlags;
  if (typeAllowsFlags(native, type, flags.Null | flags.Undefined)) {
    return { safety, preferredAccessForBracket: null, hasAtMethod: false };
  }
  const hasAtMethod = typeHasAtMethod(type);
  const domArrayLike = isDomArrayLikeType(native, type);
  let preferredAccessForBracket: PreferredIndexAccess = null;
  if (uncheckedIndexedAccess || domArrayLike) {
    preferredAccessForBracket = "[0]";
  } else if (hasAtMethod && !typeContainsTuple(native, type)) {
    preferredAccessForBracket = ".at(0)";
  }
  return { safety, preferredAccessForBracket, hasAtMethod };
}

function typeHasAtMethod(type: Type): boolean {
  const nonNullable = type.getNonNullableType();
  if (nonNullable.isUnionType()) {
    const members = unionMembers(nonNullable);
    return members.length > 0 && members.every((member) => member.getProperty("at") !== undefined);
  }
  return nonNullable.getProperty("at") !== undefined;
}

function isDomArrayLikeType(native: NativeTypes, type: Type): boolean {
  const nonNullable = type.getNonNullableType();
  if (nonNullable.isUnionType()) {
    const members = unionMembers(nonNullable);
    return members.length > 0 && members.every((member) => isDomArrayLikeType(native, member));
  }
  const symbol = nonNullable.getSymbol();
  return symbol !== undefined && ARRAY_LIKE_DOM_TYPES.has(symbol.name) && isDefaultLibraryDomSymbol(native, symbol);
}

function typeContainsTuple(native: NativeTypes, type: Type): boolean {
  const nonNullable = type.getNonNullableType();
  if (nonNullable.isUnionType()) {
    return unionMembers(nonNullable).some((member) => typeContainsTuple(native, member));
  }
  return native.checker.isTupleType(nonNullable);
}

function selectWinningCandidates(
  candidates: readonly Candidate[],
  verdicts: readonly TargetTypeVerdict[],
): WinningCandidate[] {
  const bestByRead = new Map<Node, WinningCandidate>();
  for (const [index, candidate] of candidates.entries()) {
    const verdict = verdicts[index];
    if (verdict === undefined || !safetySatisfies(verdict.safety, candidate.read.sensitivity)) continue;
    const existing = bestByRead.get(candidate.read.readNode);
    if (existing === undefined || isBetterCandidate(candidate, existing.candidate)) {
      bestByRead.set(candidate.read.readNode, { candidate, verdict });
    }
  }
  const winners: WinningCandidate[] = [];
  const seenGuards = new Set<Node>();
  for (const entry of bestByRead.values()) {
    if (seenGuards.has(entry.candidate.guard.reportNode)) continue;
    seenGuards.add(entry.candidate.guard.reportNode);
    winners.push(entry);
  }
  return winners;
}

function isBetterCandidate(next: Candidate, current: Candidate): boolean {
  if (next.guard.singleton !== current.guard.singleton) return next.guard.singleton;
  return next.guard.reportNode.range[0] > current.guard.reportNode.range[0];
}

function safetySatisfies(safety: ElementSafety, sensitivity: BlindSensitivity): boolean {
  return SAFETY_RANK[safety] >= SAFETY_RANK[sensitivity];
}

function elementSafety(
  native: NativeTypes,
  type: Type | undefined,
  visiting: Set<Type> = new Set(),
): ElementSafety {
  if (type === undefined || visiting.has(type)) return "none";
  visiting.add(type);
  try {
    const flags = native.sync.TypeFlags;
    const nonNullable = type.getNonNullableType();
    if ((nonNullable.flags & (flags.Any | flags.Unknown | flags.Never | flags.StringLike | flags.TypeParameter)) !== 0) {
      return "none";
    }
    if (nonNullable.isUnionType()) {
      return unionElementSafety(native, nonNullable, visiting);
    }
    if (native.checker.isArrayType(nonNullable)) {
      const elementType = nonNullable.isTypeReference()
        ? native.checker.getTypeArguments(nonNullable)[0]
        : nonNullable.getNumberIndexType();
      return elementType === undefined ? "none" : classifyElementType(native, elementType);
    }
    if (native.checker.isTupleType(nonNullable)) {
      const elementType = nonNullable.getNumberIndexType();
      return elementType === undefined ? "none" : classifyElementType(native, elementType);
    }
    return builtinArrayLikeSafety(native, nonNullable);
  } finally {
    visiting.delete(type);
  }
}

function builtinArrayLikeSafety(native: NativeTypes, nonNullable: Type): ElementSafety {
  const symbol = nonNullable.getSymbol();
  if (symbol === undefined || !isDefaultLibraryDomSymbol(native, symbol)) return "none";
  if (ARRAY_LIKE_DOM_TYPES.has(symbol.name)) return "truthy";
  if (!ARRAY_SUBTYPE_LIB_TYPES.has(symbol.name)) return "none";
  const elementType = nonNullable.getNumberIndexType();
  return elementType === undefined ? "none" : classifyElementType(native, elementType);
}

function unionElementSafety(native: NativeTypes, unionType: Type, visiting: Set<Type>): ElementSafety {
  const members = unionMembers(unionType);
  if (members.length === 0) return "none";
  let combined: ElementSafety = "truthy";
  for (const member of members) {
    combined = weakestSafety(combined, elementSafety(native, member, visiting));
    if (combined === "none") return "none";
  }
  return combined;
}

function weakestSafety(left: ElementSafety, right: ElementSafety): ElementSafety {
  return SAFETY_RANK[left] <= SAFETY_RANK[right] ? left : right;
}

function classifyElementType(native: NativeTypes, elementType: Type): ElementSafety {
  const flags = native.sync.TypeFlags;
  if (typeAllowsFlags(native, elementType, flags.Undefined | flags.Void | flags.Any | flags.Unknown)) {
    return "none";
  }
  if (typeAllowsFlags(native, elementType, flags.Null)) {
    return "undefined-only";
  }
  if (typeAllowsFlags(native, elementType, flags.BooleanLike)) {
    return "nullish";
  }
  return "truthy";
}

function typeAllowsFlags(
  native: NativeTypes,
  type: Type,
  targetFlags: number,
  visiting: Set<Type> = new Set(),
): boolean {
  if (visiting.has(type)) return true;
  visiting.add(type);
  try {
    const flags = native.sync.TypeFlags;
    const deferredFlags = flags.TypeParameter | flags.Conditional | flags.IndexedAccess | flags.Substitution;
    for (const member of unionMembers(type)) {
      if ((member.flags & targetFlags) !== 0) return true;
      if ((member.flags & deferredFlags) !== 0) {
        const constraint = native.checker.getBaseConstraintOfType(member);
        if (constraint === undefined || typeAllowsFlags(native, constraint, targetFlags, visiting)) {
          return true;
        }
      }
    }
    return false;
  } finally {
    visiting.delete(type);
  }
}

function isDefaultLibraryDomSymbol(
  native: NativeTypes,
  symbol: NonNullable<ReturnType<Type["getSymbol"]>>,
): boolean {
  if (native.file.isDefaultLibrarySymbol(symbol)) return true;
  return (
    symbol.declarations.length > 0 &&
    symbol.declarations.every(
      (decl) =>
        native.program.getSourceFileMetadataByPath(decl.path)?.isDefaultLibrary === true ||
        decl.path.includes("/node_modules/") ||
        decl.path.includes("\\node_modules\\"),
    )
  );
}

function flattenLogical(node: Node, operator: "&&" | "||"): Node[] {
  const terms: Node[] = [];
  function collect(current: Node): void {
    const unwrapped = unwrapExpression(current);
    if (unwrapped.type === "LogicalExpression" && unwrapped.operator === operator) {
      collect(unwrapped.left);
      collect(unwrapped.right);
      return;
    }
    terms.push(unwrapped);
  }
  collect(node);
  return terms;
}

function positiveLengthGuards(node: Node, source: SourceCode): LengthGuard[] {
  const guards: LengthGuard[] = [];
  for (const term of flattenLogical(node, "&&")) {
    const guard = singlePositiveLengthGuard(term, source);
    if (guard !== null) guards.push(guard);
  }
  return guards;
}

function singlePositiveLengthGuard(node: Node, source: SourceCode): LengthGuard | null {
  const unwrapped = unwrapExpression(node);
  const directTarget = lengthTarget(unwrapped, source);
  if (directTarget !== null) return { reportNode: unwrapped, target: directTarget, singleton: false };
  if (unwrapped.type !== "BinaryExpression") return null;
  const cmp = normalizeLengthComparison(unwrapped, source);
  if (cmp === null) return null;
  if (
    (cmp.op === ">" && cmp.value === 0) ||
    (cmp.op === ">=" && cmp.value === 1) ||
    ((cmp.op === "!==" || cmp.op === "!=") && cmp.value === 0)
  ) {
    return { reportNode: unwrapped, target: cmp.target, singleton: false };
  }
  if ((cmp.op === "===" || cmp.op === "==") && cmp.value === 1) {
    return { reportNode: unwrapped, target: cmp.target, singleton: true };
  }
  return null;
}

function negativeLengthGuards(node: Node, source: SourceCode): LengthGuard[] {
  const terms = flattenLogical(node, "||");
  const guards: LengthGuard[] = [];
  for (let i = 0; i < terms.length; i += 1) {
    const term = terms[i];
    if (term === undefined) continue;
    const guard = singleNegativeLengthGuard(term, source);
    if (guard !== null && isIndependentOfPriorTerms(guard.target, terms, i, source)) {
      guards.push(guard);
    }
  }
  return guards;
}

function singleNegativeLengthGuard(node: Node, source: SourceCode): LengthGuard | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") {
    const target = lengthTarget(unwrapped.argument, source);
    return target === null ? null : { reportNode: unwrapped, target, singleton: false };
  }
  if (unwrapped.type !== "BinaryExpression") return null;
  const cmp = normalizeLengthComparison(unwrapped, source);
  if (cmp === null) return null;
  if (
    ((cmp.op === "===" || cmp.op === "==" || cmp.op === "<=") && cmp.value === 0) ||
    (cmp.op === "<" && cmp.value === 1)
  ) {
    return { reportNode: unwrapped, target: cmp.target, singleton: false };
  }
  if ((cmp.op === "!==" || cmp.op === "!=") && cmp.value === 1) {
    return { reportNode: unwrapped, target: cmp.target, singleton: true };
  }
  return null;
}

function isIndependentOfPriorTerms(
  target: Node,
  terms: readonly Node[],
  index: number,
  source: SourceCode,
): boolean {
  if (index === 0) return true;
  const targetNames = new Set<string>();
  collectReferencedIdentifiers(target, source, targetNames);
  const targetUsesThis = hasThisRoot(target);
  for (let i = 0; i < index; i += 1) {
    const prior = terms[i];
    if (prior === undefined) continue;
    if (termReferencesAny(prior, targetNames, targetUsesThis, source)) return false;
  }
  return true;
}

function hasThisRoot(node: Node): boolean {
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression" || current.type === "ChainExpression") {
    current = unwrapExpression(current.type === "ChainExpression" ? current.expression : current.object);
  }
  return current.type === "ThisExpression";
}

function termReferencesAny(
  root: Node,
  names: ReadonlySet<string>,
  checkThis: boolean,
  source: SourceCode,
): boolean {
  let matched = false;
  function visit(node: Node): boolean {
    if (matched) return true;
    const unwrapped = unwrapExpression(node);
    if (
      (unwrapped.type === "Identifier" && names.has(unwrapped.name)) ||
      (checkThis && unwrapped.type === "ThisExpression")
    ) {
      matched = true;
      return true;
    }
    if (unwrapped.type === "MemberExpression") {
      if (visit(unwrapped.object)) return true;
      return unwrapped.computed ? visit(unwrapped.property) : false;
    }
    return forEachAstChild(unwrapped, source.visitorKeys, visit);
  }
  visit(root);
  return matched;
}

function lengthTarget(node: Node, source: SourceCode): Node | null {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type !== "MemberExpression" || expr.optional || getPropertyName(expr) !== "length") return null;
  const target = unwrapExpression(expr.object);
  return hasSideEffect(target, source) ? null : target;
}

function normalizeLengthComparison(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  source: SourceCode,
): { readonly target: Node; readonly op: string; readonly value: number } | null {
  const leftTarget = lengthTarget(expr.left, source);
  if (leftTarget !== null) {
    const rhs = staticValue(expr.right)?.value;
    if (typeof rhs === "number") return { target: leftTarget, op: expr.operator, value: rhs };
  }
  const rightTarget = lengthTarget(expr.right, source);
  if (rightTarget !== null) {
    const lhs = staticValue(expr.left)?.value;
    if (typeof lhs === "number") return { target: rightTarget, op: flipComparison(expr.operator), value: lhs };
  }
  return null;
}

function flipComparison(op: ESTree.BinaryExpression["operator"]): string {
  switch (op) {
    case "<":
      return ">";
    case "<=":
      return ">=";
    case ">":
      return "<";
    case ">=":
      return "<=";
    default:
      return op;
  }
}

function scanStatementsForBlindIndexZero(
  slice: StatementSlice,
  target: Node,
  source: SourceCode,
): ScanVerdict {
  const trackedNames = trackedIdentifierNames(target, source);
  for (let i = slice.startIndex; i < slice.list.length; i += 1) {
    const statement = slice.list[i];
    if (statement === undefined) continue;
    if (declarationBindsAny(statement, trackedNames)) return { kind: "mutated" };
    const verdict = scanForBlindIndexZero(statement, target, source, "statement", trackedNames);
    if (verdict.kind !== "none") return verdict;
  }
  return { kind: "none" };
}

function scanTermsForBlindIndexZero(
  terms: readonly Node[],
  startIndex: number,
  target: Node,
  source: SourceCode,
): ScanVerdict {
  const trackedNames = trackedIdentifierNames(target, source);
  for (let i = startIndex; i < terms.length; i += 1) {
    const term = terms[i];
    if (term === undefined) continue;
    const verdict = scanForBlindIndexZero(term, target, source, "expression", trackedNames);
    if (verdict.kind !== "none") return verdict;
  }
  return { kind: "none" };
}

function scanForBlindIndexZero(
  root: Node,
  target: Node,
  source: SourceCode,
  readContext: ReadContext,
  trackedNames: ReadonlySet<string> = trackedIdentifierNames(target, source),
): ScanVerdict {
  let result: ScanVerdict = { kind: "none" };

  function visitForInOrOf(node: ESTree.ForInStatement | ESTree.ForOfStatement): boolean {
    if (node.left.type === "VariableDeclaration") {
      return declarationBindsAny(node.left, trackedNames)
        ? visit(node.right)
        : forEachAstChild(node, source.visitorKeys, visit);
    }
    if (writesExpression(node.left, target)) {
      if (visit(node.right)) return true;
      result = { kind: "mutated" };
      return true;
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  }

  function visit(node: Node): boolean {
    if (result.kind !== "none") return true;
    if (isFunctionBoundary(node) || isShadowedScope(node, trackedNames)) return false;

    if (node.type === "ForInStatement" || node.type === "ForOfStatement") {
      return visitForInOrOf(node);
    }

    const access = isIndexZeroReadOf(node, target);
    if (access !== null) {
      const sensitivity = blindReadSensitivity(node, source, readContext);
      if (sensitivity !== null) {
        result = { kind: "found", read: { readNode: node, access, sensitivity } };
        return true;
      }
    }

    if (isTargetMutation(node, target)) {
      result = { kind: "mutated" };
      return true;
    }

    return forEachAstChild(node, source.visitorKeys, visit);
  }

  visit(root);
  return result;
}

function isFunctionBoundary(node: Node): boolean {
  return (
    node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression" ||
    node.type === "ArrowFunctionExpression"
  );
}

function isShadowedScope(node: Node, trackedNames: ReadonlySet<string>): boolean {
  if (node.type === "BlockStatement") {
    return node.body.some((statement) => declarationBindsAny(statement, trackedNames));
  }
  if (node.type === "ForStatement") {
    return node.init?.type === "VariableDeclaration" && declarationBindsAny(node.init, trackedNames);
  }
  if (node.type === "CatchClause") return patternBindsAny(node.param, trackedNames);
  return false;
}

function trackedIdentifierNames(target: Node, source: SourceCode): Set<string> {
  const names = new Set<string>();
  collectReferencedIdentifiers(target, source, names);
  return names;
}

function collectReferencedIdentifiers(node: Node, source: SourceCode, names: Set<string>): void {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Identifier") {
    names.add(unwrapped.name);
    return;
  }
  if (unwrapped.type === "MemberExpression") {
    collectReferencedIdentifiers(unwrapped.object, source, names);
    if (unwrapped.computed) collectReferencedIdentifiers(unwrapped.property, source, names);
    return;
  }
  forEachAstChild(unwrapped, source.visitorKeys, (child) => {
    collectReferencedIdentifiers(child, source, names);
  });
}

function declarationBindsAny(statement: ESTree.Statement, names: ReadonlySet<string>): boolean {
  if (statement.type === "VariableDeclaration") {
    return statement.declarations.some((declarator) => patternBindsAny(declarator.id, names));
  }
  if (statement.type === "FunctionDeclaration" || statement.type === "ClassDeclaration") {
    return statement.id !== null && names.has(statement.id.name);
  }
  return false;
}

function patternBindsAny(pattern: Node | null | undefined, names: ReadonlySet<string>): boolean {
  if (pattern == null) return false;
  switch (pattern.type) {
    case "Identifier":
      return names.has(pattern.name);
    case "ObjectPattern":
      return pattern.properties.some((prop) =>
        prop.type === "RestElement" ? patternBindsAny(prop.argument, names) : patternBindsAny(prop.value, names),
      );
    case "ArrayPattern":
      return pattern.elements.some((element) => patternBindsAny(element, names));
    case "AssignmentPattern":
      return patternBindsAny(pattern.left, names);
    case "RestElement":
      return patternBindsAny(pattern.argument, names);
    default:
      return false;
  }
}

function isIndexZeroReadOf(node: Node, target: Node): IndexZeroAccess | null {
  if (node.type === "MemberExpression") {
    if (!node.computed || node.optional || writtenMember(node)) return null;
    return staticValue(node.property)?.value === 0 && sameExpression(unwrapExpression(node.object), target)
      ? "[0]"
      : null;
  }
  if (node.type === "CallExpression") {
    if (node.optional) return null;
    const [arg, extra] = node.arguments;
    if (
      arg === undefined ||
      extra !== undefined ||
      arg.type === "SpreadElement" ||
      staticValue(arg)?.value !== 0
    ) {
      return null;
    }
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "at") return null;
    return sameExpression(unwrapExpression(callee.object), target) ? ".at(0)" : null;
  }
  return null;
}

function blindReadSensitivity(
  readNode: Node,
  source: SourceCode,
  readContext: ReadContext,
): BlindSensitivity | null {
  const directParent = parentOf(readNode);
  if (directParent?.type === "TSNonNullExpression" && directParent.expression === readNode) {
    return "nullish";
  }

  const subject = outerExpression(readNode);
  const parent = parentOf(subject);
  if (parent === null) return null;

  if (parent.type === "LogicalExpression" && parent.left === subject) {
    if (parent.operator === "??") return "nullish";
    if (parent.operator === "||") return "truthy";
  }

  const comparison = nullishComparisonSensitivity(subject, parent);
  if (comparison !== null) return comparison;

  // Inside inline `&&`/`||`/`?:` expressions, `arr.length === 1 && arr[0]?.prop` cannot bind a destructured local inline.
  if (readContext === "expression") return null;

  if (isOptionalAccessOn(subject, parent)) return "nullish";

  if (parent.type === "VariableDeclarator" && parent.init === subject && parent.id.type === "Identifier") {
    return bindingBlindSensitivity(parent.id, source);
  }
  return null;
}

function bindingBlindSensitivity(identifier: Identifier, source: SourceCode): BlindSensitivity | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return null;
  let firstWritePos = Number.POSITIVE_INFINITY;
  for (const reference of variable.references) {
    if (reference.identifier !== identifier && reference.isWrite()) {
      firstWritePos = Math.min(firstWritePos, reference.identifier.range[0]);
    }
  }
  let strongest: BlindSensitivity | null = null;
  for (const reference of variable.references) {
    if (
      reference.identifier === identifier ||
      reference.isWrite() ||
      reference.identifier.range[0] >= firstWritePos
    ) {
      continue;
    }
    strongest = strongestSensitivity(strongest, referenceBlindSensitivity(reference.identifier));
    if (strongest === "undefined-only") return strongest;
  }
  return strongest;
}

function strongestSensitivity(left: BlindSensitivity | null, right: BlindSensitivity | null): BlindSensitivity | null {
  if (left === null) return right;
  if (right === null) return left;
  return SAFETY_RANK[left] <= SAFETY_RANK[right] ? left : right;
}

function referenceBlindSensitivity(id: Node): BlindSensitivity | null {
  const directParent = parentOf(id);
  if (directParent?.type === "TSNonNullExpression" && directParent.expression === id) return "nullish";
  const outer = outerExpression(id);
  const parent = parentOf(outer);
  if (parent === null) return null;
  if (isOptionalAccessOn(outer, parent)) return "nullish";
  if (parent.type === "LogicalExpression" && parent.left === outer) {
    if (parent.operator === "??") return "nullish";
    if (parent.operator === "||") return "truthy";
  }
  const comparison = nullishComparisonSensitivity(outer, parent);
  if (comparison !== null) return comparison;
  if (
    (parent.type === "UnaryExpression" && parent.operator === "!" && parent.argument === outer) ||
    (parent.type === "IfStatement" && parent.test === outer) ||
    (parent.type === "ConditionalExpression" && parent.test === outer)
  ) {
    return "truthy";
  }
  return null;
}

function nullishComparisonSensitivity(subject: Node, parent: Node): BlindSensitivity | null {
  if (
    parent.type !== "BinaryExpression" ||
    (parent.operator !== "===" && parent.operator !== "!==" && parent.operator !== "==" && parent.operator !== "!=") ||
    (parent.left !== subject && parent.right !== subject)
  ) {
    return null;
  }
  const sibling = parent.left === subject ? unwrapExpression(parent.right) : unwrapExpression(parent.left);
  if (sibling.type === "Identifier" && sibling.name === "undefined") {
    return parent.operator === "===" || parent.operator === "!==" ? "undefined-only" : "nullish";
  }
  if (sibling.type === "Literal" && sibling.value === null) {
    return "nullish";
  }
  return null;
}

function isOptionalAccessOn(subject: Node, parent: Node): boolean {
  return (
    (parent.type === "MemberExpression" && parent.object === subject && parent.optional) ||
    (parent.type === "CallExpression" && parent.callee === subject && parent.optional)
  );
}

function isTargetMutation(node: Node, target: Node): boolean {
  if (node.type === "CallExpression") return isArrayMutation(node, target);
  if (node.type === "AssignmentExpression") {
    return writesExpression(node.left, target) || isLengthMemberOf(node.left, target);
  }
  if (node.type === "UpdateExpression") {
    return writesExpression(node.argument, target) || isLengthMemberOf(node.argument, target);
  }
  if (node.type === "UnaryExpression" && node.operator === "delete") {
    return isDeleteMutation(node.argument, target);
  }
  return false;
}

function isArrayMutation(call: ESTree.CallExpression, target: Node): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const name = getPropertyName(callee);
  return name !== null && ARRAY_MUTATORS.has(name) && sameExpression(unwrapExpression(callee.object), target);
}

function isLengthMemberOf(node: Node, target: Node): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "MemberExpression" && getPropertyName(expr) === "length" && sameExpression(expr.object, target);
}

function isDeleteMutation(argument: Node, target: Node): boolean {
  const expr = unwrapExpression(argument);
  if (writesExpression(expr, target)) return true;
  return expr.type === "MemberExpression" && expr.computed && sameExpression(expr.object, target);
}

function writesExpression(left: Node, target: Node): boolean {
  const unwrappedLeft = unwrapExpression(left);
  switch (unwrappedLeft.type) {
    case "ObjectPattern":
      return unwrappedLeft.properties.some((prop) =>
        prop.type === "RestElement"
          ? writesExpression(prop.argument, target)
          : writesExpression(prop.value, target),
      );
    case "ArrayPattern":
      return unwrappedLeft.elements.some((element) => element !== null && writesExpression(element, target));
    case "AssignmentPattern":
      return writesExpression(unwrappedLeft.left, target);
    case "RestElement":
      return writesExpression(unwrappedLeft.argument, target);
    default:
      break;
  }
  if (sameExpression(unwrappedLeft, target)) return true;
  return target.type === "MemberExpression" && writesExpression(unwrappedLeft, unwrapExpression(target.object));
}

function alwaysExits(statement: ESTree.Statement): boolean {
  if (
    statement.type === "ReturnStatement" ||
    statement.type === "ThrowStatement" ||
    statement.type === "ContinueStatement" ||
    statement.type === "BreakStatement"
  ) {
    return true;
  }
  if (statement.type === "BlockStatement") return statement.body.some((item) => alwaysExits(item));
  return (
    statement.type === "IfStatement" &&
    statement.alternate !== null &&
    alwaysExits(statement.consequent) &&
    alwaysExits(statement.alternate)
  );
}

function followingSlice(node: ESTree.IfStatement): StatementSlice | null {
  const parent = parentOf(node);
  if (parent === null) return null;
  const list =
    parent.type === "BlockStatement" || parent.type === "Program"
      ? parent.body
      : parent.type === "SwitchCase"
        ? parent.consequent
        : null;
  if (list === null) return null;
  const index = list.indexOf(node);
  if (index === -1 || index + 1 >= list.length) return null;
  return { list, startIndex: index + 1 };
}

function sameExpression(left: Node, right: Node): boolean {
  const a = unwrapExpression(left);
  const b = unwrapExpression(right);
  if (a.type !== b.type) return false;
  switch (a.type) {
    case "Identifier":
      return a.name === (b as Identifier).name;
    case "PrivateIdentifier":
      return a.name === (b as ESTree.PrivateIdentifier).name;
    case "ThisExpression":
      return true;
    case "Literal":
      return a.value === (b as Extract<Node, { type: "Literal" }>).value;
    case "MemberExpression": {
      const mb = b as ESTree.MemberExpression;
      return (
        a.computed === mb.computed &&
        a.optional === mb.optional &&
        sameExpression(a.object, mb.object) &&
        sameExpression(a.property, mb.property)
      );
    }
    default:
      return false;
  }
}
