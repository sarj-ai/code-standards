/**
 * @fileoverview no-non-exhaustive-union-branch — chained equality conditionals over a finite union should not silently absorb unnamed variants.
 *
 * Inspects outermost chained `ConditionalExpression`, `if / else if / else`
 * chains, and sequential early-return `if` guards that test strict equality
 * (`===`) on the same pure subject expression across at least two branches. In
 * `Program:exit`, batched tsrs type queries check whether the first
 * (un-narrowed) subject resolves to a finite literal union of 3 to 16
 * non-nullish members and whether the final fallback silently absorbs one or
 * more unnamed literal variants.
 */

import type { Expression as TsExpression, TypeNode as TsTypeNode } from "tsrs/ast";
import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import type { TsrsFile, TsrsServices, TsrsType } from "../utils/tsrs-services.js";
import { finiteCaseFlags, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-non-exhaustive-union-branch";
const MIN_UNION_MEMBERS = 3;
const MAX_UNION_MEMBERS = 16;
const MAX_DISPLAY_MISSING = 3;

interface BranchCandidate {
  readonly node: ESTree.ConditionalExpression | ESTree.IfStatement;
  readonly kind: "ternary chain" | "if/else chain" | "early-return if chain";
  readonly subject: ESTree.Expression;
  readonly subjectKey: string;
  readonly subjectLabel: string;
  readonly caseExprs: readonly ESTree.Expression[];
  readonly sparseFallback: boolean;
  readonly fallback: readonly Node[];
  readonly absorbedTernary?: ESTree.ConditionalExpression | undefined;
}

interface TestMatch {
  readonly subjectKey: string;
  readonly subject: ESTree.Expression;
  readonly cases: readonly ESTree.Expression[];
}

interface GuardIfMatch {
  readonly subjectKey: string;
  readonly subject: ESTree.Expression;
  readonly cases: readonly ESTree.Expression[];
  readonly branches: number;
}

interface TernaryTail {
  readonly ternary: ESTree.ConditionalExpression;
  readonly cases: readonly ESTree.Expression[];
  readonly fallback: ESTree.Expression;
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
    let consumedTernaries = new Set<ESTree.ConditionalExpression>();

    return {
      before() {
        candidates = [];
        consumedTernaries = new Set();
        if (isGeneratedFile(context, context.sourceCode.text)) {
          tsrs = null;
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      ConditionalExpression(node) {
        if (consumedTernaries.has(node)) return;
        const parent = parentOf(node);
        if (parent?.type === "ConditionalExpression" && parent.alternate === node) return;
        const candidate = collectTernaryChain(node, context.sourceCode);
        if (candidate !== null) candidates.push(candidate);
      },
      IfStatement(node) {
        const parent = parentOf(node);
        if (parent?.type === "IfStatement" && parent.alternate === node) return;
        const candidate = collectIfChain(node, (expr) => context.sourceCode.getText(expr));
        if (candidate !== null) {
          if (candidate.absorbedTernary !== undefined) consumedTernaries.add(candidate.absorbedTernary);
          candidates.push(candidate);
        }
      },
      BlockStatement(node) {
        collectEarlyReturnIfChains(node.body, context.sourceCode, candidates, consumedTernaries);
      },
      SwitchCase(node) {
        collectEarlyReturnIfChains(node.consequent, context.sourceCode, candidates, consumedTernaries);
      },
      "Program:exit"() {
        const active = candidates.filter((candidate) =>
          candidate.node.type !== "ConditionalExpression" || !consumedTernaries.has(candidate.node));
        if (tsrs === null || active.length === 0) return;
        const results = tsrs.run((file) => evaluateCandidates(file, active));
        if (results === null) return;
        active.forEach((candidate, i) => {
          const missing = results[i];
          if (missing == null) return;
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

function collectTernaryChain(node: ESTree.ConditionalExpression, source: SourceCode): BranchCandidate | null {
  const first = matchEqualityTest(node.test);
  if (first === null) return null;
  const caseExprs: ESTree.Expression[] = [...first.cases];
  let branches = 1;
  let current: ESTree.Expression = node.alternate;
  while (current.type === "ConditionalExpression") {
    const match = matchEqualityTest(current.test);
    if (match?.subjectKey !== first.subjectKey) break;
    caseExprs.push(...match.cases);
    branches += 1;
    current = current.alternate;
  }
  // From the first test on another subject, the rest is the fallback. A later test that
  // reads the same object, itself or through a constant, may still handle a member.
  let last = current;
  for (; last.type === "ConditionalExpression"; last = last.alternate) {
    if (readsSubject(last.test, first.subject, first.subjectKey, source)) return null;
  }
  const ownerKey = ownerKeyOf(first.subject);
  if (branches < 2 || containsNeverWitness(current, first.subjectKey, ownerKey)) return null;
  return {
    node,
    kind: "ternary chain",
    subject: first.subject,
    subjectKey: first.subjectKey,
    subjectLabel: source.getText(first.subject),
    caseExprs,
    sparseFallback: isSparseFallbackLiteral(last),
    fallback: [current],
  };
}

/** Whether a test reads the object that the subject comes from, itself or through a constant. */
function readsSubject(test: Node, subject: ESTree.Expression, subjectKey: string, source: SourceCode): boolean {
  const origin = rootName(initializerOf(subject, source));
  const reads = (node: Node): boolean => mentionsSubjectRoot(node, subjectKey) ||
    origin !== null && mentionsSubjectRoot(node, `id:${origin}`);
  const visit = (node: Node): boolean => {
    const value = initializerOf(node, source);
    return value !== null && reads(value) || forEachOwnAstChild(node, visit);
  };
  return reads(test) || visit(test);
}

function initializerOf(node: Node, source: SourceCode): Node | null {
  if (node.type !== "Identifier") return null;
  const definition = findVariable(source.getScope(node), node.name)?.defs[0]?.node;
  return definition?.type === "VariableDeclarator" ? definition.init : null;
}

function rootName(node: Node | null): string | null {
  const value = node === null ? null : unwrapExpression(node);
  if (value?.type === "MemberExpression") return rootName(value.object);
  return value?.type === "Identifier" ? value.name : null;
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
  const ownerKey = ownerKeyOf(first.subject);
  if (branches < 2 || alternate === null || isThrowingOrNeverBranch(alternate, first.subjectKey, ownerKey)) return null;
  const ret = singleReturnStatement(alternate);
  const absorbed = ret === null ? null : absorbReturningTernary(ret, first.subjectKey);
  if (absorbed !== null) {
    if (containsNeverWitness(absorbed.fallback, first.subjectKey, ownerKey)) return null;
    caseExprs.push(...absorbed.cases);
    return {
      node,
      kind: "if/else chain",
      subject: first.subject,
      subjectKey: first.subjectKey,
      subjectLabel: labelOf(first.subject),
      caseExprs,
      sparseFallback: isSparseFallbackLiteral(absorbed.fallback),
      fallback: [absorbed.fallback],
      absorbedTernary: absorbed.ternary,
    };
  }
  return {
    node,
    kind: "if/else chain",
    subject: first.subject,
    subjectKey: first.subjectKey,
    subjectLabel: labelOf(first.subject),
    caseExprs,
    sparseFallback: ret !== null && (ret.argument === null || isSparseFallbackLiteral(ret.argument)),
    fallback: [alternate],
  };
}

function collectEarlyReturnIfChains(
  statements: readonly ESTree.Statement[],
  source: SourceCode,
  candidates: BranchCandidate[],
  consumedTernaries: Set<ESTree.ConditionalExpression>,
): void {
  let index = 0;
  while (index < statements.length) {
    const first = statements[index];
    const head = first === undefined ? null : matchGuardIf(first);
    if (head === null || first?.type !== "IfStatement") {
      index += 1;
      continue;
    }
    const group = collectContiguousGuards(statements, index, head);
    const tail = statements.slice(group.next);
    const candidate = buildEarlyReturnCandidate(first, head, group, tail, source);
    if (candidate !== null) {
      if (candidate.absorbedTernary !== undefined) consumedTernaries.add(candidate.absorbedTernary);
      candidates.push(candidate);
    }
    index = group.next;
  }
}

interface GuardGroup {
  readonly next: number;
  readonly caseExprs: ESTree.Expression[];
  readonly branches: number;
}

function collectContiguousGuards(
  statements: readonly ESTree.Statement[],
  startIndex: number,
  head: GuardIfMatch,
): GuardGroup {
  const caseExprs: ESTree.Expression[] = [...head.cases];
  let branches = head.branches;
  let next = startIndex + 1;
  while (next < statements.length) {
    const statement = statements[next];
    const follow = statement === undefined ? null : matchGuardIf(statement);
    if (follow === null || follow.subjectKey !== head.subjectKey) break;
    caseExprs.push(...follow.cases);
    branches += follow.branches;
    next += 1;
  }
  return { next, caseExprs, branches };
}

function buildEarlyReturnCandidate(
  node: ESTree.IfStatement,
  head: GuardIfMatch,
  { branches, caseExprs }: GuardGroup,
  tail: readonly ESTree.Statement[],
  source: SourceCode,
): BranchCandidate | null {
  if (branches === 1 && tail.length !== 1) return null;
  const last = tail.at(-1);
  const absorbed = last?.type === "ReturnStatement" ? absorbReturningTernary(last, head.subjectKey) : null;
  // A single guard needs a second test on the same subject. Leave nested
  // ternary chains to their own visitor so they keep their narrowed subject.
  if (branches === 1 && (
    absorbed === null ||
    absorbed.ternary.alternate.type === "ConditionalExpression" ||
    absorbed.ternary.consequent.type === "ConditionalExpression" ||
    !independentFallback(absorbed.fallback, head, source)
  )) return null;
  const ownerKey = ownerKeyOf(head.subject);
  if (
    !tail.some(isRuntimeStatement) ||
    tail.some((stmt) => containsNeverWitness(stmt, head.subjectKey, ownerKey)) ||
    tail.some(unconditionallyThrows) ||
    tail.some((stmt) => isTopLevelSubjectIf(stmt, head.subjectKey))
  ) return null;
  if (absorbed !== null) {
    if (containsNeverWitness(absorbed.fallback, head.subjectKey, ownerKey)) return null;
    caseExprs.push(...absorbed.cases);
    return {
      node,
      kind: "early-return if chain",
      subject: head.subject,
      subjectKey: head.subjectKey,
      subjectLabel: source.getText(head.subject),
      caseExprs,
      sparseFallback: tail.length === 1 && isSparseFallbackLiteral(absorbed.fallback),
      fallback: [...tail.slice(0, -1), absorbed.fallback],
      absorbedTernary: absorbed.ternary,
    };
  }
  const singleReturn = tail.length === 1 && tail[0]?.type === "ReturnStatement" ? tail[0] : null;
  return {
    node,
    kind: "early-return if chain",
    subject: head.subject,
    subjectKey: head.subjectKey,
    subjectLabel: source.getText(head.subject),
    caseExprs,
    sparseFallback: singleReturn !== null && (singleReturn.argument === null || isSparseFallbackLiteral(singleReturn.argument)),
    fallback: tail,
  };
}

// Destructuring or aliasing a discriminant can narrow a different binding in
// the fallback. For bare names, require a direct parameter or call result.
function independentFallback(fallback: Node, head: GuardIfMatch, source: SourceCode): boolean {
  if (fallback.type === "Literal") return true;
  if (mentionsSubjectRoot(fallback, head.subjectKey)) return false;
  const subject = unwrapExpression(head.subject);
  if (subject.type !== "Identifier") return true;
  const definition = findVariable(source.getScope(subject), subject.name)?.defs[0];
  if (definition === undefined) return false;
  const parent = parentOf(definition.name);
  if (definition.type === "Parameter") return parent !== null && isFunction(parent);
  if (parent?.type !== "VariableDeclarator" || parent.init === null) return false;
  const init = unwrapExpression(parent.init);
  return init.type === "CallExpression" || init.type === "AwaitExpression";
}

// A returned tuple, closure or contextual return type can require the narrowed value.
function mentionsSubjectRoot(node: Node, subjectKey: string): boolean {
  if (node.type === "Identifier" || node.type === "JSXIdentifier") {
    const parent = parentOf(node);
    if (
      (parent?.type === "Property" && !parent.computed && !parent.shorthand && parent.key === node) ||
      (parent?.type === "MemberExpression" && !parent.computed && parent.property === node)
    ) return false;
    const key = `id:${node.name}`;
    return subjectKey === key || subjectKey.startsWith(`${key}.`);
  }
  if (node.type === "ThisExpression") return subjectKey === "this" || subjectKey.startsWith("this.");
  return forEachOwnAstChild(node, (child) => mentionsSubjectRoot(child, subjectKey));
}

function isTopLevelSubjectIf(statement: ESTree.Statement, subjectKey: string): boolean {
  return statement.type === "IfStatement" && matchEqualityTest(statement.test)?.subjectKey === subjectKey;
}

function absorbReturningTernary(ret: ESTree.ReturnStatement, subjectKey: string): TernaryTail | null {
  if (ret.argument === null) return null;
  const unwrapped = unwrapExpression(ret.argument);
  if (unwrapped.type !== "ConditionalExpression") return null;
  const cases: ESTree.Expression[] = [];
  let current: ESTree.Expression = unwrapped;
  while (current.type === "ConditionalExpression") {
    const eq = matchEqualityTest(current.test);
    if (eq !== null && eq.subjectKey === subjectKey) {
      cases.push(...eq.cases);
      current = current.alternate;
      continue;
    }
    const neq = matchInequalityTest(current.test);
    if (neq !== null && neq.subjectKey === subjectKey) {
      cases.push(...neq.cases);
      current = current.consequent;
      continue;
    }
    break;
  }
  return cases.length === 0 ? null : { ternary: unwrapped, cases, fallback: current };
}

function singleReturnStatement(statement: ESTree.Statement): ESTree.ReturnStatement | null {
  if (statement.type === "ReturnStatement") return statement;
  if (statement.type === "BlockStatement" && statement.body.length === 1 && statement.body[0]?.type === "ReturnStatement") {
    return statement.body[0];
  }
  return null;
}

function isRuntimeStatement(statement: ESTree.Statement): boolean {
  if (
    statement.type === "EmptyStatement" ||
    statement.type === "BreakStatement" ||
    statement.type === "ContinueStatement" ||
    statement.type === "TSTypeAliasDeclaration" ||
    statement.type === "TSInterfaceDeclaration"
  ) return false;
  if (statement.type === "BlockStatement") return statement.body.some(isRuntimeStatement);
  return true;
}

function matchGuardIf(statement: ESTree.Statement): GuardIfMatch | null {
  if (statement.type !== "IfStatement") return null;
  const first = matchEqualityTest(statement.test);
  if (first === null || !unconditionallyExits(statement.consequent) || mutatesSubject(statement.consequent, first.subjectKey)) {
    return null;
  }
  const cases: ESTree.Expression[] = [...first.cases];
  let branches = 1;
  let alternate = statement.alternate;
  while (alternate?.type === "IfStatement") {
    const match = matchEqualityTest(alternate.test);
    if (
      match === null ||
      match.subjectKey !== first.subjectKey ||
      !unconditionallyExits(alternate.consequent) ||
      mutatesSubject(alternate.consequent, first.subjectKey)
    ) return null;
    cases.push(...match.cases);
    branches += 1;
    alternate = alternate.alternate;
  }
  // An `if` chain with a terminal `else` is handled by `collectIfChain`.
  if (alternate !== null) return null;
  return { subjectKey: first.subjectKey, subject: first.subject, cases, branches };
}

function unconditionallyExits(statement: ESTree.Statement): boolean {
  switch (statement.type) {
    case "ReturnStatement":
    case "ThrowStatement":
    case "ContinueStatement":
      return true;
    case "BlockStatement":
      return statement.body.some(unconditionallyExits);
    case "IfStatement":
      return (
        statement.alternate !== null &&
        unconditionallyExits(statement.consequent) &&
        unconditionallyExits(statement.alternate)
      );
    case "TryStatement":
      return (
        (statement.finalizer !== null && unconditionallyExits(statement.finalizer)) ||
        (unconditionallyExits(statement.block) &&
          (statement.handler === null || unconditionallyExits(statement.handler.body)))
      );
    default:
      return false;
  }
}

function unconditionallyThrows(statement: ESTree.Statement): boolean {
  switch (statement.type) {
    case "ThrowStatement":
      return true;
    case "BlockStatement":
      return statement.body.some(unconditionallyThrows);
    case "IfStatement":
      return (
        statement.alternate !== null &&
        unconditionallyThrows(statement.consequent) &&
        unconditionallyThrows(statement.alternate)
      );
    default:
      return false;
  }
}

function mutatesSubject(node: Node, subjectKey: string): boolean {
  if (isFunction(node)) return false;
  if (node.type === "AssignmentExpression") {
    if (patternWritesSubject(node.left, subjectKey)) return true;
  } else if (node.type === "UpdateExpression") {
    if (exprWritesSubject(node.argument, subjectKey)) return true;
  } else if (node.type === "UnaryExpression" && node.operator === "delete") {
    if (exprWritesSubject(node.argument, subjectKey)) return true;
  } else if ((node.type === "ForInStatement" || node.type === "ForOfStatement") && node.left.type !== "VariableDeclaration") {
    if (patternWritesSubject(node.left, subjectKey)) return true;
  }
  return forEachOwnAstChild(node, (child) => mutatesSubject(child, subjectKey));
}

function patternWritesSubject(raw: Node, subjectKey: string): boolean {
  const node = unwrapExpression(raw);
  if (node.type === "Identifier" || node.type === "MemberExpression") return exprWritesSubject(node, subjectKey);
  if (node.type === "AssignmentPattern") return patternWritesSubject(node.left, subjectKey);
  if (node.type === "RestElement") return patternWritesSubject(node.argument, subjectKey);
  if (node.type === "ArrayPattern") {
    return node.elements.some((element) => element !== null && patternWritesSubject(element, subjectKey));
  }
  if (node.type === "ObjectPattern") {
    return node.properties.some((prop) =>
      prop.type === "RestElement"
        ? patternWritesSubject(prop.argument, subjectKey)
        : patternWritesSubject(prop.value, subjectKey));
  }
  return false;
}

function exprWritesSubject(node: Node, subjectKey: string): boolean {
  const key = pureSubjectKey(node);
  return key !== null && (subjectKey === key || subjectKey.startsWith(`${key}.`));
}

function isSparseFallbackLiteral(raw: Node): boolean {
  const node = unwrapExpression(raw);
  return (node.type === "Literal" && (node.value === null || node.value === false)) ||
    (node.type === "Identifier" && node.name === "undefined");
}

function isThrowingOrNeverBranch(statement: ESTree.Statement, subjectKey: string, ownerKey: string | null): boolean {
  if (statement.type === "ThrowStatement") return true;
  if (statement.type === "BlockStatement") {
    const last = statement.body.at(-1);
    if (last?.type === "ThrowStatement") return true;
  }
  return containsNeverWitness(statement, subjectKey, ownerKey);
}

function containsNeverWitness(node: Node, subjectKey: string, ownerKey: string | null): boolean {
  if (isFunction(node)) return false;
  if (node.type === "TSSatisfiesExpression" && node.typeAnnotation.type === "TSNeverKeyword") {
    const key = pureSubjectKey(node.expression);
    if (key === subjectKey || (ownerKey !== null && key === ownerKey)) return true;
  }
  if (
    node.type === "VariableDeclarator" &&
    node.id.type === "Identifier" &&
    node.id.typeAnnotation?.typeAnnotation.type === "TSNeverKeyword" &&
    node.init !== null
  ) {
    const key = pureSubjectKey(node.init);
    if (key === subjectKey || (ownerKey !== null && key === ownerKey)) return true;
  }
  return forEachOwnAstChild(node, (child) => containsNeverWitness(child, subjectKey, ownerKey));
}

function ownerKeyOf(subject: ESTree.Expression): string | null {
  return subjectOwner(subject)?.ownerKey ?? null;
}

function matchInequalityTest(raw: ESTree.Expression): TestMatch | null {
  const node = unwrapExpression(raw);
  if (node.type !== "BinaryExpression" || node.operator !== "!==") return null;
  return matchBinaryEquality(node.left, node.right);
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
    // Quote each segment so x["a.b"] cannot collide with x.a.b.
    return property === null ? null : `${owner}.${JSON.stringify(property)}`;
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
    if (members === undefined) return null;
    const missing = missingUnionMembers(candidate, members, tested, nameOf, file.flags.UniqueESSymbol);
    if (missing === null || isExhaustiveFallback(file, candidate, members.length, missing.members, nameOf)) return null;
    return formatMissing(missing.names);
  });
}

interface OwnerInfo {
  readonly owner: ESTree.Expression;
  readonly ownerKey: string;
  readonly subjectProp: string;
}

interface PropertyAccess {
  readonly prop: string;
  readonly accessNode: Node | null;
}

interface NarrowingConditional {
  readonly cases: readonly ESTree.Expression[];
  readonly props: readonly PropertyAccess[];
  readonly alternateProps: readonly PropertyAccess[];
}

interface TypeSink {
  readonly kind: "contextual" | "objectProperty" | "typeNode";
  readonly isSubject: boolean;
  readonly node: Node;
  readonly propName?: string | undefined;
}

interface FallbackInspect {
  readonly switches: ESTree.SwitchStatement[];
  readonly calls: (ESTree.CallExpression | ESTree.NewExpression)[];
  readonly typeSinks: TypeSink[];
  readonly indexedLookups: ESTree.Expression[];
  readonly ownerProps: PropertyAccess[];
  readonly narrowingConditionals: NarrowingConditional[];
}

function isExhaustiveFallback(
  file: TsrsFile,
  candidate: BranchCandidate,
  memberCount: number,
  missingMembers: readonly TsrsType[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
): boolean {
  const ownerInfo = subjectOwner(candidate.subject);
  const inspect: FallbackInspect = {
    switches: [],
    calls: [],
    typeSinks: [],
    indexedLookups: [],
    ownerProps: [],
    narrowingConditionals: [],
  };
  for (const node of candidate.fallback) {
    inspectFallback(node, candidate.subjectKey, ownerInfo, missingMembers.length === 1, inspect);
  }
  if (
    inspect.switches.length === 0 &&
    inspect.calls.length === 0 &&
    inspect.typeSinks.length === 0 &&
    inspect.indexedLookups.length === 0 &&
    inspect.ownerProps.length === 0 &&
    inspect.narrowingConditionals.length === 0
  ) return false;
  const native = nativeTypes(file);
  const ownerMembers = ownerInfo === null ? null : resolveOwnerUnionMembers(native, ownerInfo.owner);
  return (
    hasExhaustiveSwitch(native, inspect.switches, candidate.subjectKey, ownerInfo?.ownerKey ?? null, missingMembers, nameOf) ||
    hasNeverParamOrSubsetDelegation(native, inspect.calls, candidate.subjectKey, ownerInfo?.ownerKey ?? null, ownerMembers, memberCount) ||
    hasNarrowedTypeSink(native, inspect.typeSinks, ownerMembers, memberCount) ||
    hasFiniteRecordLookup(native, inspect.indexedLookups, missingMembers) ||
    (ownerMembers !== null && hasNarrowedPayloadAccess(native, ownerMembers, inspect.ownerProps)) ||
    (ownerMembers !== null && hasNarrowingConditionalPayload(native, ownerMembers, inspect.narrowingConditionals, missingMembers, nameOf))
  );
}

function subjectOwner(raw: ESTree.Expression): OwnerInfo | null {
  const unwrapped = unwrapExpression(raw);
  const node = unwrapped.type === "ChainExpression" ? unwrapped.expression : unwrapped;
  if (node.type !== "MemberExpression") return null;
  const ownerKey = pureSubjectKey(node.object);
  const subjectProp = getPropertyName(node);
  return ownerKey === null || subjectProp === null ? null : { owner: node.object, ownerKey, subjectProp };
}

function resolveOwnerUnionMembers(native: NativeTypes, owner: ESTree.Expression): readonly Type[] | null {
  const ownerTs = native.outerNode(owner);
  if (ownerTs === undefined) return null;
  const [ownerType] = native.checker.getTypeAtLocation([ownerTs]);
  if (ownerType === undefined || !ownerType.isUnionType()) return null;
  const nullishFlags = native.sync.TypeFlags.Null | native.sync.TypeFlags.Undefined;
  const members = ownerType.getTypes().filter((member) => (member.flags & nullishFlags) === 0);
  return members.length >= 2 ? members : null;
}

function inspectFallback(
  node: Node,
  subjectKey: string,
  ownerInfo: OwnerInfo | null,
  collectDirectOwnerProps: boolean,
  out: FallbackInspect,
): void {
  if (isFunction(node)) return;
  if (node.type === "SwitchStatement" && pureSubjectKey(node.discriminant) === subjectKey) {
    out.switches.push(node);
    return;
  }
  recordFallbackNode(node, subjectKey, ownerInfo, collectDirectOwnerProps, out);
  forEachOwnAstChild(node, (child) => {
    inspectFallback(child, subjectKey, ownerInfo, collectDirectOwnerProps, out);
  });
}

function recordFallbackNode(
  node: Node,
  subjectKey: string,
  ownerInfo: OwnerInfo | null,
  collectDirectOwnerProps: boolean,
  out: FallbackInspect,
): void {
  const ownerKey = ownerInfo?.ownerKey ?? null;
  if (node.type === "ConditionalExpression" && ownerInfo !== null) {
    recordConditionalFallback(node, subjectKey, ownerInfo, out);
  } else if (node.type === "CallExpression" || node.type === "NewExpression") {
    out.calls.push(node);
    recordCallTypeSinks(node, subjectKey, ownerKey, out);
  } else if (node.type === "MemberExpression") {
    recordMemberFallback(node, subjectKey, ownerInfo, collectDirectOwnerProps, out);
  } else if (node.type === "ReturnStatement" && node.argument !== null) {
    pushContextualSinkIfMatched(node.argument, subjectKey, ownerKey, out);
  } else if (node.type === "JSXAttribute" && node.value?.type === "JSXExpressionContainer" && node.value.expression.type !== "JSXEmptyExpression") {
    pushContextualSinkIfMatched(node.value.expression, subjectKey, ownerKey, out);
  } else if (node.type === "ObjectExpression") {
    recordObjectPropertySinks(node, subjectKey, ownerKey, out);
  } else if (node.type === "TSSatisfiesExpression") {
    pushTypeNodeSinkIfMatched(node.expression, node.typeAnnotation, subjectKey, ownerKey, out);
  } else if (node.type === "VariableDeclarator" && node.init !== null) {
    recordDeclaratorFallback(node, subjectKey, ownerInfo, collectDirectOwnerProps, out);
  }
}

function recordConditionalFallback(
  node: ESTree.ConditionalExpression,
  subjectKey: string,
  ownerInfo: OwnerInfo,
  out: FallbackInspect,
): void {
  const eq = matchEqualityTest(node.test);
  if (eq !== null && eq.subjectKey === subjectKey) {
    recordNarrowingConditional(eq.cases, node.consequent, node.alternate, ownerInfo, out);
    return;
  }
  const neq = matchInequalityTest(node.test);
  if (neq !== null && neq.subjectKey === subjectKey) {
    recordNarrowingConditional(neq.cases, node.alternate, node.consequent, ownerInfo, out);
  }
}

function recordNarrowingConditional(
  cases: readonly ESTree.Expression[],
  matchedBranch: ESTree.Expression,
  remainingBranch: ESTree.Expression,
  ownerInfo: OwnerInfo,
  out: FallbackInspect,
): void {
  const props: PropertyAccess[] = [];
  collectOwnerProps(matchedBranch, ownerInfo, props);
  if (props.length === 0) return;
  const alternateProps: PropertyAccess[] = [];
  collectOwnerProps(remainingBranch, ownerInfo, alternateProps);
  out.narrowingConditionals.push({ cases, props, alternateProps });
}

function recordCallTypeSinks(
  call: ESTree.CallExpression | ESTree.NewExpression,
  subjectKey: string,
  ownerKey: string | null,
  out: FallbackInspect,
): void {
  for (const arg of call.arguments) {
    if (arg.type !== "SpreadElement") pushContextualSinkIfMatched(arg, subjectKey, ownerKey, out);
  }
}

function recordObjectPropertySinks(
  obj: ESTree.ObjectExpression,
  subjectKey: string,
  ownerKey: string | null,
  out: FallbackInspect,
): void {
  for (const prop of obj.properties) {
    if (prop.type !== "Property" || prop.kind !== "init" || prop.computed) continue;
    const match = matchDirectSinkKey(prop.value, subjectKey, ownerKey);
    if (match === null) continue;
    const propName = propertyKeyName(prop);
    if (propName !== null) out.typeSinks.push({ kind: "objectProperty", isSubject: match.isSubject, node: obj, propName });
  }
}

function recordDeclaratorFallback(
  node: ESTree.VariableDeclarator,
  subjectKey: string,
  ownerInfo: OwnerInfo | null,
  collectDirectOwnerProps: boolean,
  out: FallbackInspect,
): void {
  if (node.init === null) return;
  if (node.id.type === "Identifier" && node.id.typeAnnotation != null) {
    pushTypeNodeSinkIfMatched(node.init, node.id.typeAnnotation.typeAnnotation, subjectKey, ownerInfo?.ownerKey ?? null, out);
  } else if (
    collectDirectOwnerProps &&
    ownerInfo !== null &&
    node.id.type === "ObjectPattern" &&
    pureSubjectKey(node.init) === ownerInfo.ownerKey
  ) {
    collectDestructuredProps(node.id, ownerInfo.subjectProp, out.ownerProps);
  }
}

function pushContextualSinkIfMatched(expr: Node, subjectKey: string, ownerKey: string | null, out: FallbackInspect): void {
  const match = matchDirectSinkKey(expr, subjectKey, ownerKey);
  if (match !== null) out.typeSinks.push({ kind: "contextual", isSubject: match.isSubject, node: expr });
}

function pushTypeNodeSinkIfMatched(
  expr: Node,
  typeNode: Node,
  subjectKey: string,
  ownerKey: string | null,
  out: FallbackInspect,
): void {
  const match = matchDirectSinkKey(expr, subjectKey, ownerKey);
  if (match !== null) out.typeSinks.push({ kind: "typeNode", isSubject: match.isSubject, node: typeNode });
}

/** Match an un-cast direct reference to `subjectKey` or `ownerKey` (never unwrapping `as` assertions). */
function matchDirectSinkKey(raw: Node, subjectKey: string, ownerKey: string | null): { readonly isSubject: boolean } | null {
  const node = raw.type === "ChainExpression" ? raw.expression : raw;
  if (node.type !== "Identifier" && node.type !== "MemberExpression") return null;
  const key = pureSubjectKey(node);
  if (key === subjectKey) return { isSubject: true };
  if (ownerKey !== null && key === ownerKey) return { isSubject: false };
  return null;
}

function propertyKeyName(prop: { readonly computed: boolean; readonly key: Node }): string | null {
  if (prop.computed) return null;
  if (prop.key.type === "Identifier") return prop.key.name;
  return prop.key.type === "Literal" && typeof prop.key.value === "string" ? prop.key.value : null;
}

function recordMemberFallback(
  node: ESTree.MemberExpression,
  subjectKey: string,
  ownerInfo: OwnerInfo | null,
  collectDirectOwnerProps: boolean,
  out: FallbackInspect,
): void {
  if (node.computed && pureSubjectKey(node.property) === subjectKey) {
    out.indexedLookups.push(node.object);
    return;
  }
  if (!collectDirectOwnerProps || ownerInfo === null || pureSubjectKey(node.object) !== ownerInfo.ownerKey) return;
  const prop = getPropertyName(node);
  if (prop !== null && prop !== ownerInfo.subjectProp) out.ownerProps.push({ prop, accessNode: node });
}

function collectOwnerProps(node: Node, ownerInfo: OwnerInfo, out: PropertyAccess[]): void {
  if (isFunction(node)) return;
  if (node.type === "MemberExpression" && pureSubjectKey(node.object) === ownerInfo.ownerKey) {
    const prop = getPropertyName(node);
    if (prop !== null && prop !== ownerInfo.subjectProp) out.push({ prop, accessNode: node });
  } else if (
    node.type === "VariableDeclarator" &&
    node.init !== null &&
    node.id.type === "ObjectPattern" &&
    pureSubjectKey(node.init) === ownerInfo.ownerKey
  ) {
    collectDestructuredProps(node.id, ownerInfo.subjectProp, out);
  }
  forEachOwnAstChild(node, (child) => {
    collectOwnerProps(child, ownerInfo, out);
  });
}

function collectDestructuredProps(pattern: ESTree.ObjectPattern, subjectProp: string, out: PropertyAccess[]): void {
  for (const prop of pattern.properties) {
    if (prop.type !== "Property") continue;
    const name = propertyKeyName(prop);
    if (name !== null && name !== subjectProp) {
      out.push({ prop: name, accessNode: prop.value.type === "Identifier" ? prop.value : null });
    }
  }
}

function hasExhaustiveSwitch(
  native: NativeTypes,
  switches: readonly ESTree.SwitchStatement[],
  subjectKey: string,
  ownerKey: string | null,
  missingMembers: readonly TsrsType[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
): boolean {
  return switches.some((sw) => switchIsExhaustiveFor(native, sw, subjectKey, ownerKey, missingMembers, nameOf));
}

function switchIsExhaustiveFor(
  native: NativeTypes,
  sw: ESTree.SwitchStatement,
  subjectKey: string,
  ownerKey: string | null,
  missingMembers: readonly TsrsType[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
): boolean {
  const defaultCase = sw.cases.find((item) => item.test === null);
  if (defaultCase !== undefined && defaultIsThrowingOrNever(native, defaultCase, subjectKey, ownerKey)) return true;
  const caseTests = sw.cases.flatMap((item) => item.test === null ? [] : [item.test]);
  const covered = resolveCaseKeys(native, caseTests);
  return missingMembers.every((member) => isMemberCovered(member, covered, nameOf, native.sync.TypeFlags.UniqueESSymbol));
}

function defaultIsThrowingOrNever(
  native: NativeTypes,
  defaultCase: ESTree.SwitchCase,
  subjectKey: string,
  ownerKey: string | null,
): boolean {
  if (
    defaultCase.consequent.some(unconditionallyThrows) ||
    defaultCase.consequent.some((stmt) => containsNeverWitness(stmt, subjectKey, ownerKey))
  ) return true;
  const calls: (ESTree.CallExpression | ESTree.NewExpression)[] = [];
  for (const stmt of defaultCase.consequent) collectCallsInNode(stmt, calls);
  return calls.some((call) => callHasNeverParamFor(native, call, subjectKey, ownerKey));
}

function collectCallsInNode(node: Node, out: (ESTree.CallExpression | ESTree.NewExpression)[]): void {
  if (isFunction(node)) return;
  if (node.type === "CallExpression" || node.type === "NewExpression") out.push(node);
  forEachOwnAstChild(node, (child) => {
    collectCallsInNode(child, out);
  });
}

function callHasNeverParamFor(
  native: NativeTypes,
  call: ESTree.CallExpression | ESTree.NewExpression,
  subjectKey: string,
  ownerKey: string | null,
): boolean {
  const callTs = native.node(call);
  if (callTs === undefined) return false;
  const signature = native.checker.getResolvedSignature(callTs);
  if (signature === undefined) return false;
  const parameters = signature.getParameters();
  const neverFlag = native.sync.TypeFlags.Never;
  return call.arguments.some((arg, argIdx) => {
    if (arg.type === "SpreadElement") return false;
    const argKey = pureSubjectKey(arg);
    if (argKey !== subjectKey && (ownerKey === null || argKey !== ownerKey)) return false;
    const param = parameters[argIdx];
    return param !== undefined && (native.checker.getTypeOfSymbol(param).flags & neverFlag) !== 0;
  });
}

// A literal enum member and its wire value compare equal even when tsrs
// prints different names. Keep the printed name for diagnostics.
function caseKey(type: TsrsType | Type, name: string): string {
  if ("value" in type && (typeof type.value === "string" || typeof type.value === "number")) {
    return `${typeof type.value}:${String(type.value)}`;
  }
  return name;
}

function resolveCaseKeys(
  native: NativeTypes,
  exprs: readonly ESTree.Expression[],
): { readonly symbols: ReadonlySet<number>; readonly names: ReadonlySet<string> } {
  const symbols = new Set<number>();
  const names = new Set<string>();
  const caseFlags = finiteCaseFlags(native.sync.TypeFlags);
  const uniqueSymbolFlag = native.sync.TypeFlags.UniqueESSymbol;
  for (const expr of exprs) {
    const tsNode = native.outerNode(expr);
    if (tsNode === undefined) continue;
    const [type] = native.checker.getTypeAtLocation([tsNode]);
    if (type === undefined || type.isUnionType() || (type.flags & caseFlags) === 0) continue;
    if ((type.flags & uniqueSymbolFlag) !== 0) symbols.add(type.id);
    else names.add(caseKey(type, native.checker.typeToString(type)));
  }
  return { symbols, names };
}

function isMemberCovered(
  member: TsrsType,
  covered: { readonly symbols: ReadonlySet<number>; readonly names: ReadonlySet<string> },
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
  uniqueSymbolFlag: number,
): boolean {
  if ((member.flags & uniqueSymbolFlag) !== 0) return covered.symbols.has(member.id);
  const name = nameOf.get(member);
  return name !== undefined && covered.names.has(caseKey(member, name));
}

function hasNeverParamOrSubsetDelegation(
  native: NativeTypes,
  calls: readonly (ESTree.CallExpression | ESTree.NewExpression)[],
  subjectKey: string,
  ownerKey: string | null,
  ownerMembers: readonly Type[] | null,
  memberCount: number,
): boolean {
  return calls.some((call) => callIsExhaustiveWitness(native, call, subjectKey, ownerKey, ownerMembers, memberCount));
}

function callIsExhaustiveWitness(
  native: NativeTypes,
  call: ESTree.CallExpression | ESTree.NewExpression,
  subjectKey: string,
  ownerKey: string | null,
  ownerMembers: readonly Type[] | null,
  memberCount: number,
): boolean {
  const callTs = native.node(call);
  if (callTs === undefined) return false;
  const signature = native.checker.getResolvedSignature(callTs);
  if (signature === undefined) return false;
  const flags = native.sync.TypeFlags;
  const parameters = signature.getParameters();
  const caseFlags = finiteCaseFlags(flags);
  const nullishFlags = flags.Null | flags.Undefined;
  return call.arguments.some((arg, argIdx) => {
    if (arg.type === "SpreadElement") return false;
    const param = parameters[argIdx];
    if (param === undefined) return false;
    const argKey = pureSubjectKey(arg);
    const matchesSubject = argKey === subjectKey;
    const matchesOwner = ownerKey !== null && argKey === ownerKey;
    if (!matchesSubject && !matchesOwner) return false;
    const paramType = native.checker.getTypeOfSymbol(param);
    return (
      (paramType.flags & flags.Never) !== 0 ||
      (matchesSubject && isStrictFiniteSubset(paramType, memberCount, caseFlags, nullishFlags)) ||
      (matchesOwner && ownerMembers !== null && isStrictOwnerSubset(native, ownerMembers, paramType))
    );
  });
}

function isStrictFiniteSubset(type: Type, memberCount: number, caseFlags: number, nullishFlags: number): boolean {
  const parts = type.isUnionType() ? type.getTypes() : [type];
  const nonNullish = parts.filter((part) => (part.flags & nullishFlags) === 0);
  return nonNullish.length > 0 && nonNullish.length < memberCount && nonNullish.every((part) => (part.flags & caseFlags) !== 0);
}

function isStrictOwnerSubset(native: NativeTypes, ownerMembers: readonly Type[], paramType: Type): boolean {
  const flags = native.sync.TypeFlags;
  const nonNull = native.checker.getNonNullableType(paramType);
  if ((nonNull.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  return ownerMembers.some((member) => !native.checker.isTypeAssignableTo(member, nonNull));
}

function hasNarrowedTypeSink(
  native: NativeTypes,
  sinks: readonly TypeSink[],
  ownerMembers: readonly Type[] | null,
  memberCount: number,
): boolean {
  return sinks.some((sink) => sinkRestrictsUnion(native, sink, ownerMembers, memberCount));
}

function sinkRestrictsUnion(
  native: NativeTypes,
  sink: TypeSink,
  ownerMembers: readonly Type[] | null,
  memberCount: number,
): boolean {
  const targetType = resolveSinkTargetType(native, sink);
  if (targetType === undefined) return false;
  const flags = native.sync.TypeFlags;
  if ((targetType.flags & (flags.Any | flags.Unknown)) !== 0) return false;
  if ((targetType.flags & flags.Never) !== 0) return true;
  const nonNull = native.checker.getNonNullableType(targetType);
  if ((nonNull.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  if (sink.isSubject) {
    return isStrictFiniteSubset(nonNull, memberCount, finiteCaseFlags(flags), flags.Null | flags.Undefined);
  }
  return ownerMembers !== null && isStrictOwnerSubset(native, ownerMembers, nonNull);
}

function resolveSinkTargetType(native: NativeTypes, sink: TypeSink): Type | undefined {
  const tsNode = native.outerNode(sink.node);
  if (tsNode === undefined) return undefined;
  if (sink.kind === "typeNode") return native.checker.getTypeFromTypeNode(tsNode as TsTypeNode);
  const ctx = native.checker.getContextualType(tsNode as TsExpression);
  if (ctx === undefined) return undefined;
  if (sink.kind === "objectProperty") {
    return sink.propName === undefined ? undefined : native.checker.getTypeOfPropertyOfType(ctx, sink.propName);
  }
  return ctx;
}

function hasFiniteRecordLookup(
  native: NativeTypes,
  objects: readonly ESTree.Expression[],
  missingMembers: readonly TsrsType[],
): boolean {
  return objects.some((expr) => {
    const tsNode = native.outerNode(expr);
    if (tsNode === undefined) return false;
    const [objType] = native.checker.getTypeAtLocation([tsNode]);
    return objType !== undefined && isFiniteTotalLookupType(native, objType, missingMembers);
  });
}

function isFiniteTotalLookupType(native: NativeTypes, objType: Type, missingMembers: readonly TsrsType[]): boolean {
  const flags = native.sync.TypeFlags;
  if ((objType.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  if (objType.isUnionType()) {
    const parts = objType.getTypes();
    return parts.length > 0 && parts.every((part) => isFiniteTotalLookupType(native, part, missingMembers));
  }
  if (native.sync.isTupleType(objType)) return hasRequiredTupleElements(native, objType, missingMembers);
  return (
    native.checker.getIndexInfoOfType(objType, native.sync.IndexKind.String) === undefined &&
    native.checker.getIndexInfoOfType(objType, native.sync.IndexKind.Number) === undefined &&
    hasRequiredLookupProperties(native, objType, missingMembers)
  );
}

function hasRequiredTupleElements(native: NativeTypes, tupleType: Type, missingMembers: readonly TsrsType[]): boolean {
  if (!native.sync.isTupleType(tupleType)) return false;
  const target = tupleType.getTarget();
  const nonRequired = native.sync.ElementFlags.Optional | native.sync.ElementFlags.Rest | native.sync.ElementFlags.Variadic;
  return missingMembers.every((member) => {
    if (typeof member.value !== "number" || !Number.isInteger(member.value) || member.value < 0) return false;
    const elementFlags = target.elementFlags[member.value];
    return elementFlags !== undefined && (elementFlags & nonRequired) === 0;
  });
}

function hasRequiredLookupProperties(native: NativeTypes, objType: Type, missingMembers: readonly TsrsType[]): boolean {
  const props = objType.getProperties();
  if (props.length === 0) return false;
  const optionalFlag = native.sync.SymbolFlags.Optional;
  const uniqueSymbolFlag = native.sync.TypeFlags.UniqueESSymbol;
  for (const member of missingMembers) {
    if ((member.flags & uniqueSymbolFlag) !== 0) {
      if (props.some((prop) => (prop.flags & optionalFlag) !== 0)) return false;
      continue;
    }
    const prop = native.checker.getPropertyOfType(objType, String(member.value));
    if (prop === undefined || (prop.flags & optionalFlag) !== 0) return false;
  }
  return true;
}

function hasNarrowedPayloadAccess(
  native: NativeTypes,
  ownerMembers: readonly Type[],
  accesses: readonly PropertyAccess[],
): boolean {
  return accesses.some((access) => propertyRequiresNarrowing(native, ownerMembers, access));
}

function propertyRequiresNarrowing(native: NativeTypes, ownerMembers: readonly Type[], access: PropertyAccess): boolean {
  if (ownerMembers.some((member) => native.checker.getPropertyOfType(member, access.prop) === undefined)) return true;
  if (access.accessNode === null) return false;
  const accessTs = native.outerNode(access.accessNode);
  if (accessTs === undefined) return false;
  const [narrowedType] = native.checker.getTypeAtLocation([accessTs]);
  if (narrowedType === undefined) return false;
  return ownerMembers.some((member) => {
    const memberPropType = native.checker.getTypeOfPropertyOfType(member, access.prop);
    return memberPropType === undefined || !native.checker.isTypeAssignableTo(memberPropType, narrowedType);
  });
}

function hasNarrowingConditionalPayload(
  native: NativeTypes,
  ownerMembers: readonly Type[],
  conditionals: readonly NarrowingConditional[],
  missingMembers: readonly TsrsType[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
): boolean {
  const uniqueSymbolFlag = native.sync.TypeFlags.UniqueESSymbol;
  for (const conditional of conditionals) {
    if (!hasNarrowedPayloadAccess(native, ownerMembers, conditional.props)) continue;
    const covered = resolveCaseKeys(native, conditional.cases);
    const remaining = missingMembers.filter((member) => !isMemberCovered(member, covered, nameOf, uniqueSymbolFlag));
    if (remaining.length === 0 || (remaining.length === 1 && hasNarrowedPayloadAccess(native, ownerMembers, conditional.alternateProps))) {
      return true;
    }
  }
  return false;
}

function missingUnionMembers(
  candidate: BranchCandidate,
  members: readonly TsrsType[],
  tested: readonly (TsrsType | undefined)[],
  nameOf: ReadonlyMap<TsrsType, string | undefined>,
  uniqueSymbolFlag: number,
): { readonly names: readonly string[]; readonly members: readonly TsrsType[] } | null {
  if (tested.some((type) => type === undefined)) return null;
  const handled = collectHandledKeys(tested, nameOf, uniqueSymbolFlag);
  if (handled.symbols.size + handled.names.size < 2) return null;

  const missingNames: string[] = [];
  const missingMembers: TsrsType[] = [];
  for (const member of members) {
    if ((member.flags & uniqueSymbolFlag) !== 0) {
      if (!handled.symbols.has(member.id)) {
        missingNames.push("symbol");
        missingMembers.push(member);
      }
    } else {
      const name = nameOf.get(member);
      if (name === undefined) return null;
      if (!handled.names.has(caseKey(member, name))) {
        missingNames.push(name);
        missingMembers.push(member);
      }
    }
  }
  // Sparse partial projections or predicates returning null/undefined/false for multiple unhandled variants are intentional filters.
  if (missingNames.length === 0 || (candidate.sparseFallback && missingNames.length >= 2)) return null;
  return { names: missingNames, members: missingMembers };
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
      if (name !== undefined) names.add(caseKey(type, name));
    }
  }
  return { symbols, names };
}

function formatMissing(names: readonly string[]): string {
  const shown = names.slice(0, MAX_DISPLAY_MISSING);
  const rest = names.length - shown.length;
  return rest > 0 ? `${shown.join(", ")} (and ${String(rest)} more)` : shown.join(", ");
}
