/**
 * @fileoverview no-non-exhaustive-union-branch — chained equality conditionals over a finite union should not silently absorb unnamed variants.
 *
 * Inspects outermost chained `ConditionalExpression` and `if / else if / else`
 * chains that test strict equality (`===`) on the same pure subject expression
 * across at least two branches. In `Program:exit`, batched tsrs type queries
 * check whether the first (un-narrowed) subject resolves to a finite literal
 * union of 3 to 16 non-nullish members and whether the final fallback silently
 * absorbs one or more unnamed literal variants.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import type { TsrsFile, TsrsServices, TsrsType, TsrsTypeFlags } from "../utils/tsrs-services.js";
import { tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-non-exhaustive-union-branch";
const MIN_UNION_MEMBERS = 3;
const MAX_UNION_MEMBERS = 16;
const MAX_DISPLAY_MISSING = 3;

interface BranchCandidate {
  readonly node: ESTree.ConditionalExpression | ESTree.IfStatement;
  readonly kind: "ternary chain" | "if/else chain";
  readonly subject: ESTree.Expression;
  readonly subjectLabel: string;
  readonly caseExprs: readonly ESTree.Expression[];
  readonly nullishFallback: boolean;
}

interface TestMatch {
  readonly subjectKey: string;
  readonly subject: ESTree.Expression;
  readonly cases: readonly ESTree.Expression[];
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Handle every member of a finite union explicitly instead of absorbing remaining variants in a fallback branch.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      nonExhaustiveBranch:
        "This {{kind}} on `{{subject}}` silently absorbs unhandled union members ({{missing}}) into its fallback branch. Use a total `Record` lookup or an exhaustive `switch` with `assertNever`.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: BranchCandidate[] = [];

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
      ConditionalExpression(node) {
        const parent = parentOf(node);
        if (parent?.type === "ConditionalExpression" && parent.alternate === node) return;
        const candidate = collectTernaryChain(node, (expr) => context.sourceCode.getText(expr));
        if (candidate !== null) candidates.push(candidate);
      },
      IfStatement(node) {
        const parent = parentOf(node);
        if (parent?.type === "IfStatement" && parent.alternate === node) return;
        const candidate = collectIfChain(node, (expr) => context.sourceCode.getText(expr));
        if (candidate !== null) candidates.push(candidate);
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const results = tsrs.run((file) => evaluateCandidates(file, candidates));
        if (results === null) return;
        candidates.forEach((candidate, i) => {
          const missing = results[i];
          if (missing === null || missing === undefined) return;
          context.report({
            node: candidate.node,
            messageId: "nonExhaustiveBranch",
            data: { kind: candidate.kind, subject: candidate.subjectLabel, missing },
          });
        });
      },
    };
  },
});

function collectTernaryChain(node: ESTree.ConditionalExpression, labelOf: (expr: ESTree.Expression) => string): BranchCandidate | null {
  const first = matchEqualityTest(node.test);
  if (first === null) return null;
  const caseExprs: ESTree.Expression[] = [...first.cases];
  let branches = 1;
  let current: ESTree.Expression = node.alternate;
  while (current.type === "ConditionalExpression") {
    const match = matchEqualityTest(current.test);
    if (match === null || match.subjectKey !== first.subjectKey) return null;
    caseExprs.push(...match.cases);
    branches += 1;
    current = current.alternate;
  }
  if (branches < 2 || containsNeverWitness(current)) return null;
  return {
    node,
    kind: "ternary chain",
    subject: first.subject,
    subjectLabel: labelOf(first.subject),
    caseExprs,
    nullishFallback: isNullishLiteral(current),
  };
}

function isNullishLiteral(raw: Node): boolean {
  const node = unwrapExpression(raw);
  return (node.type === "Literal" && node.value === null) || (node.type === "Identifier" && node.name === "undefined");
}

function collectIfChain(node: ESTree.IfStatement, labelOf: (expr: ESTree.Expression) => string): BranchCandidate | null {
  const first = matchEqualityTest(node.test);
  if (first === null) return null;
  const caseExprs: ESTree.Expression[] = [...first.cases];
  let branches = 1;
  let alternate = node.alternate;
  while (alternate?.type === "IfStatement") {
    const match = matchEqualityTest(alternate.test);
    if (match === null || match.subjectKey !== first.subjectKey) return null;
    caseExprs.push(...match.cases);
    branches += 1;
    alternate = alternate.alternate;
  }
  if (branches < 2 || alternate === null || isThrowingOrNeverBranch(alternate)) return null;
  return {
    node,
    kind: "if/else chain",
    subject: first.subject,
    subjectLabel: labelOf(first.subject),
    caseExprs,
    nullishFallback: false,
  };
}

function isThrowingOrNeverBranch(statement: ESTree.Statement): boolean {
  if (statement.type === "ThrowStatement") return true;
  if (statement.type === "BlockStatement") {
    const last = statement.body.at(-1);
    if (last?.type === "ThrowStatement") return true;
  }
  return containsNeverWitness(statement);
}

function containsNeverWitness(node: Node): boolean {
  if ((node.type === "TSSatisfiesExpression" && node.typeAnnotation.type === "TSNeverKeyword") ||
    (node.type === "VariableDeclarator" && node.id.type === "Identifier" &&
      node.id.typeAnnotation?.typeAnnotation.type === "TSNeverKeyword")) return true;
  return forEachOwnAstChild(node, containsNeverWitness);
}

/** Extract strict-equality comparisons against a single pure subject from `test` (including `||` chains). */
function matchEqualityTest(raw: ESTree.Expression): TestMatch | null {
  const node = unwrapExpression(raw);
  if (node.type === "LogicalExpression" && node.operator === "||") {
    const left = matchEqualityTest(node.left);
    const right = matchEqualityTest(node.right);
    if (left === null || right === null || left.subjectKey !== right.subjectKey) return null;
    return { subjectKey: left.subjectKey, subject: left.subject, cases: [...left.cases, ...right.cases] };
  }
  if (node.type !== "BinaryExpression" || node.operator !== "===") return null;
  return matchBinaryEquality(node.left, node.right);
}

function matchBinaryEquality(left: ESTree.Expression, right: ESTree.Expression): TestMatch | null {
  const leftKey = pureSubjectKey(left);
  const rightKey = pureSubjectKey(right);
  if (isLiteralLike(right) && leftKey !== null && isCaseExpression(right)) {
    return { subjectKey: leftKey, subject: left, cases: [right] };
  }
  if (isLiteralLike(left) && rightKey !== null && isCaseExpression(left)) {
    return { subjectKey: rightKey, subject: right, cases: [left] };
  }
  if (leftKey === null || rightKey === null || leftKey === rightKey) return null;
  if (right.type === "MemberExpression" && left.type === "Identifier") {
    return { subjectKey: leftKey, subject: left, cases: [right] };
  }
  if (left.type === "MemberExpression" && right.type === "Identifier") {
    return { subjectKey: rightKey, subject: right, cases: [left] };
  }
  return null;
}

function isLiteralLike(node: Node): boolean {
  return node.type === "Literal" || node.type === "TemplateLiteral" || node.type === "UnaryExpression";
}

/** Syntactic case expressions that can resolve to a singleton finite literal. */
function isCaseExpression(raw: Node): boolean {
  const node = unwrapExpression(raw);
  if (node.type === "Literal") return !("regex" in node && node.regex !== undefined && node.regex !== null) && node.value !== null;
  if (node.type === "TemplateLiteral") return node.expressions.length === 0;
  if (node.type === "UnaryExpression") return (node.operator === "-" || node.operator === "+") && isCaseExpression(node.argument);
  if (node.type === "Identifier") return node.name !== "undefined";
  if (node.type === "MemberExpression") return pureSubjectKey(node) !== null;
  return false;
}

/** Canonical structural key for a pure identifier or static member chain. */
function pureSubjectKey(raw: Node): string | null {
  const node = unwrapExpression(raw);
  if (node.type === "Identifier") return `id:${node.name}`;
  if (node.type === "ThisExpression") return "this";
  if (node.type === "ChainExpression") return pureSubjectKey(node.expression);
  if (node.type === "MemberExpression") {
    const owner = pureSubjectKey(node.object);
    if (owner === null) return null;
    const property = getPropertyName(node);
    return property === null ? null : `${owner}.${property}`;
  }
  return null;
}

function evaluateCandidates(file: TsrsFile, candidates: readonly BranchCandidate[]): (string | null)[] {
  const caseFlags = finiteCaseFlags(file.flags);
  const nullishFlags = file.flags.Null | file.flags.Undefined;
  const subjectTypes = file.typesOf(candidates.map((item) => item.subject));
  const unions = subjectTypes.map((type) => type?.isUnionType() === true ? type : undefined);
  const presentUnions = unions.filter((type) => type !== undefined);
  const memberLists = file.batch(presentUnions.map((type) => type.getTypes.gen()));
  let next = 0;
  const literalMembersByCandidate = unions.map((type) => {
    if (type === undefined) return undefined;
    const members = memberLists[next++] ?? [];
    const nonNullish = members.filter((member) => (member.flags & nullishFlags) === 0);
    if (nonNullish.length < MIN_UNION_MEMBERS || nonNullish.length > MAX_UNION_MEMBERS ||
      nonNullish.some((member) => (member.flags & caseFlags) === 0)) return undefined;
    return nonNullish;
  });

  const activeCaseExprs = candidates.map((item, i) => literalMembersByCandidate[i] === undefined ? [] : item.caseExprs);
  const caseTypes = file.typesOf(activeCaseExprs.flat());
  const finiteCases = caseTypes.map((type) =>
    type !== undefined && !type.isUnionType() && (type.flags & caseFlags) !== 0 ? type : undefined);

  const allTypes = [...new Set<TsrsType>([
    ...literalMembersByCandidate.flatMap((members) => members ?? []),
    ...finiteCases.filter((type) => type !== undefined),
  ])];
  const printable = allTypes.filter((type) => (type.flags & file.flags.UniqueESSymbol) === 0);
  const printed = printable.length === 0 ? [] : file.batch(printable.map((type) => file.checker.typeToString.gen(type)));
  const nameOf = new Map(printable.map((type, i) => [type, printed[i]]));

  let offset = 0;
  return candidates.map((candidate, i) => {
    const count = activeCaseExprs[i]?.length ?? 0;
    const tested = finiteCases.slice(offset, offset + count);
    offset += count;
    const members = literalMembersByCandidate[i];
    return members === undefined
      ? null
      : missingUnionMembers(candidate, members, tested, nameOf, file.flags.UniqueESSymbol);
  });
}

function missingUnionMembers(
  candidate: BranchCandidate,
  members: readonly TsrsType[],
  tested: readonly (TsrsType | undefined)[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
  uniqueSymbolFlag: number,
): string | null {
  if (tested.some((type) => type === undefined)) return null;
  const handled = collectHandledKeys(tested, nameOf, uniqueSymbolFlag);
  if (handled.symbols.size + handled.names.size < 2) return null;

  const missing: string[] = [];
  for (const member of members) {
    if ((member.flags & uniqueSymbolFlag) !== 0) {
      if (!handled.symbols.has(member.id)) missing.push("symbol");
    } else {
      const name = nameOf.get(member);
      if (name === undefined) return null;
      if (!handled.names.has(name)) missing.push(name);
    }
  }
  // Sparse partial projections returning null/undefined for multiple unhandled variants are intentional filters.
  if (missing.length === 0 || (candidate.nullishFallback && missing.length >= 2)) return null;
  return formatMissing(missing);
}

function collectHandledKeys(
  tested: readonly (TsrsType | undefined)[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
  uniqueSymbolFlag: number,
) {
  const symbols = new Set<number>();
  const names = new Set<string>();
  for (const type of tested) {
    if (type === undefined) continue;
    if ((type.flags & uniqueSymbolFlag) !== 0) symbols.add(type.id);
    else {
      const name = nameOf.get(type);
      if (name !== undefined) names.add(name);
    }
  }
  return { symbols, names };
}

function finiteCaseFlags(flags: TsrsTypeFlags): number {
  return flags.StringLiteral | flags.NumberLiteral | flags.EnumLiteral | flags.BigIntLiteral | flags.UniqueESSymbol;
}

function formatMissing(names: readonly string[]): string {
  const shown = names.slice(0, MAX_DISPLAY_MISSING);
  const rest = names.length - shown.length;
  return rest > 0 ? `${shown.join(", ")} (and ${String(rest)} more)` : shown.join(", ");
}
