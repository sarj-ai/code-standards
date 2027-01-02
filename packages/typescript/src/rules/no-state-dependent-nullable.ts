/**
 * @fileoverview no-state-dependent-nullable — use a discriminated union instead of checking that a tag-coupled nullable field is present.
 *
 * Type-aware: detects two consumer patterns on flat (non-discriminated-union) subjects where
 * TypeScript still types a payload field as nullable or optional even after narrowing a closed
 * string/number/bigint literal tag on the same subject:
 * 1. Tag-gated built-in error throws (`if (x.tag === "a" && x.field == null) throw new Error(...)`,
 *    `if (x.tag !== "a" || x.field == null) throw new Error(...)`, nested `if`/early-exit/`switch` throws).
 * 2. Multi-tag nullable payload dispatches (`if / else if`, sibling `if` statements, or
 *    `switch (x.tag)`) where at least two distinct literal tag values guard distinct nullable
 *    or optional payload fields of the same subject.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { declarationBindsAny, forEachOwnAstChild, parentOf, patternBindsAny, unwrapExpression } from "../utils/ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { type TsrsFile, type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-state-dependent-nullable";
const MIN_TAG_MEMBERS = 2;
const MAX_TAG_MEMBERS = 32;
const MAX_SUBJECT_DEPTH = 4;
const REFINEMENT_METHODS: ReadonlySet<string> = new Set(["refine", "superRefine"]);
const BUILTIN_ERROR_NAMES: ReadonlySet<string> = new Set(["Error", "TypeError", "RangeError", "AssertionError"]);

interface SubjectPath {
  readonly key: string;
  readonly root: string;
  readonly label: string;
  readonly expr: Node;
}

interface TagTest {
  readonly subject: SubjectPath;
  readonly tagField: string;
  readonly tagNode: ESTree.Expression;
  readonly literalKey: string;
  readonly literalLabel: string;
  readonly equal: boolean;
}

interface PresenceTest {
  readonly field: string;
  readonly fieldNode: ESTree.Expression;
  readonly present: boolean;
  readonly explicitNullish: boolean;
}

interface ThrowCandidate {
  readonly kind: "throw";
  readonly reportNode: Node;
  readonly subjectLabel: string;
  readonly subjectNode: Node;
  readonly tagField: string;
  readonly tagNode: Node;
  readonly literalLabel: string;
  readonly field: string;
  readonly fieldNode: Node;
  readonly explicitNullish: boolean;
}

interface DispatchBranch {
  readonly subjectNode: Node;
  readonly tagNode: Node;
  readonly literalKey: string;
  readonly literalLabel: string;
  readonly field: string;
  readonly fieldNode: Node;
  readonly explicitNullish: boolean;
}

interface DispatchCandidate {
  readonly kind: "dispatch";
  readonly reportNode: Node;
  readonly subjectLabel: string;
  readonly tagField: string;
  readonly branches: readonly DispatchBranch[];
}

type Candidate = ThrowCandidate | DispatchCandidate;

interface ReportData {
  readonly messageId: "multiTagNullableDispatch" | "tagGuardedNullThrow";
  readonly data: Record<string, string>;
}

interface SiblingDispatchGroup {
  readonly head: ESTree.IfStatement;
  readonly subjectLabel: string;
  readonly tagField: string;
  readonly root: string;
  readonly branches: DispatchBranch[];
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Use a discriminated union instead of checking that a tag-coupled nullable field is present.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      tagGuardedNullThrow:
        "`{{subject}}.{{field}}` is required when `{{subject}}.{{tag}}` is {{literal}}, yet its type still allows `null` or `undefined`. Model each state as a discriminated union variant so `{{field}}` is non-nullable under that tag.",
      multiTagNullableDispatch:
        "`{{subject}}.{{tag}}` dispatches to distinct nullable or optional payload fields ({{fields}}) across literal tag branches. Model `{{subject}}` as a discriminated union on `{{tag}}` so each variant carries its own required payload.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];
    let reportedNodes = new Set<Node>();

    return {
      before() {
        candidates = [];
        reportedNodes = new Set();
        if (isTestFile(context) || isGeneratedFile(context, context.sourceCode.text)) {
          tsrs = null;
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      IfStatement(node) {
        if (isInsideZodRefinement(node)) return;
        collectIfThrowCandidates(node, context.sourceCode, candidates, reportedNodes);
        const parent = parentOf(node);
        if (parent?.type !== "IfStatement" || parent.alternate !== node) {
          collectIfChainDispatch(node, context.sourceCode, candidates);
        }
      },
      SwitchStatement(node) {
        if (isInsideZodRefinement(node)) return;
        collectSwitchCandidates(node, context.sourceCode, candidates, reportedNodes);
      },
      BlockStatement(node) {
        if (isInsideZodRefinement(node)) return;
        collectStatementListCandidates(node.body, context.sourceCode, candidates, reportedNodes);
      },
      SwitchCase(node) {
        if (isInsideZodRefinement(node)) return;
        collectStatementListCandidates(node.consequent, context.sourceCode, candidates, reportedNodes);
      },
      "Program:exit"() {
        if (tsrs === null || candidates.length === 0) return;
        const results = tsrs.run((file) => evaluateCandidates(file, candidates));
        if (results === null) return;
        candidates.forEach((candidate, index) => {
          const report = results[index];
          if (report == null) return;
          context.report({
            node: candidate.reportNode,
            messageId: report.messageId,
            data: report.data,
          });
        });
      },
    };
  },
});

function isInsideZodRefinement(node: Node): boolean {
  let current = parentOf(node);
  while (current !== null) {
    if (current.type === "CallExpression" && !current.optional) {
      const callee = unwrapExpression(current.callee);
      if (callee.type === "MemberExpression" && !callee.optional) {
        const name = getPropertyName(callee);
        if (name !== null && REFINEMENT_METHODS.has(name)) return true;
      }
    }
    current = parentOf(current);
  }
  return false;
}

function collectIfThrowCandidates(
  node: ESTree.IfStatement,
  source: SourceCode,
  candidates: Candidate[],
  reportedNodes: Set<Node>,
): void {
  const test = unwrapExpression(node.test);
  const direct = matchDirectThrowCandidate(node, test, source);
  if (direct !== null) {
    pushThrowCandidate(candidates, reportedNodes, direct);
    return;
  }
  const tag = matchTagComparison(test, source);
  if (tag !== null && tag.equal) {
    const bodyStatements = node.consequent.type === "BlockStatement" ? node.consequent.body : [node.consequent];
    scanBlockForAbsenceThrows(bodyStatements, tag, source, candidates, reportedNodes);
  }
}

function matchDirectThrowCandidate(
  node: ESTree.IfStatement,
  test: Node,
  source: SourceCode,
): ThrowCandidate | null {
  if (
    node.alternate !== null ||
    !throwsBuiltinError(node.consequent) ||
    test.type !== "LogicalExpression" ||
    (test.operator !== "&&" && test.operator !== "||")
  ) {
    return null;
  }
  if (test.operator === "&&") {
    const [left, right, extra] = flattenLogical(test, "&&");
    if (left === undefined || right === undefined || extra !== undefined) return null;
    const tag = matchTagComparison(left, source);
    if (tag === null || !tag.equal) return null;
    const absence = parsePresenceTest(right, tag.subject.key, tag.tagField, source);
    return absence !== null && !absence.present ? toThrowCandidate(node, tag, absence) : null;
  }
  const [first, ...rest] = flattenLogical(test, "||");
  if (first === undefined || rest.length === 0) return null;
  const tag = matchTagComparison(first, source);
  if (tag === null || tag.equal) return null;
  const absence = parseUniformAbsenceList(rest, tag.subject.key, tag.tagField, source);
  return absence === null ? null : toThrowCandidate(node, tag, absence);
}

function parseUniformAbsenceList(
  parts: readonly Node[],
  subjectKey: string,
  tagField: string,
  source: SourceCode,
): PresenceTest | null {
  const [firstPart] = parts;
  if (firstPart === undefined) return null;
  const first = parsePresenceTest(firstPart, subjectKey, tagField, source);
  if (first === null || first.present) return null;
  let explicitNullish = first.explicitNullish;
  for (let i = 1; i < parts.length; i += 1) {
    const part = parts[i];
    if (part === undefined) return null;
    const parsed = parsePresenceTest(part, subjectKey, tagField, source);
    if (parsed === null || parsed.present || parsed.field !== first.field) return null;
    explicitNullish = explicitNullish && parsed.explicitNullish;
  }
  return { field: first.field, fieldNode: first.fieldNode, present: false, explicitNullish };
}

function collectIfChainDispatch(
  head: ESTree.IfStatement,
  source: SourceCode,
  candidates: Candidate[],
): void {
  if (head.alternate === null) return;
  const branches: DispatchBranch[] = [];
  let targetKey: string | null = null;
  let subjectLabel = "";
  let tagField = "";
  let current: ESTree.Statement | null = head;
  while (current?.type === "IfStatement") {
    const matched = extractBranchPresences(current, source);
    if (matched !== null) {
      const key = `${matched.subject.key}::${matched.tagField}`;
      if (targetKey === null) {
        targetKey = key;
        subjectLabel = matched.subject.label;
        tagField = matched.tagField;
      }
      if (key === targetKey) branches.push(...matched.branches);
    }
    current = current.alternate;
  }
  if (targetKey !== null && hasDistinctTagPayloads(branches)) {
    candidates.push({ kind: "dispatch", reportNode: head, subjectLabel, tagField, branches });
  }
}

function collectStatementListCandidates(
  statements: readonly ESTree.Statement[],
  source: SourceCode,
  candidates: Candidate[],
  reportedNodes: Set<Node>,
): void {
  collectEarlyExitThrows(statements, source, candidates, reportedNodes);
  collectSiblingDispatchIfs(statements, source, candidates);
}

function collectEarlyExitThrows(
  statements: readonly ESTree.Statement[],
  source: SourceCode,
  candidates: Candidate[],
  reportedNodes: Set<Node>,
): void {
  for (let i = 0; i < statements.length; i += 1) {
    const stmt = statements[i];
    if (stmt?.type !== "IfStatement" || stmt.alternate !== null || !unconditionallyExits(stmt.consequent)) continue;
    const tag = matchTagComparison(stmt.test, source);
    if (tag === null || tag.equal) continue;
    scanBlockForAbsenceThrows(statements.slice(i + 1), { ...tag, equal: true }, source, candidates, reportedNodes);
  }
}

function collectSiblingDispatchIfs(
  statements: readonly ESTree.Statement[],
  source: SourceCode,
  candidates: Candidate[],
): void {
  const activeGroups = new Map<string, SiblingDispatchGroup>();
  const flushGroup = (key: string) => {
    const group = activeGroups.get(key);
    if (group !== undefined && hasDistinctTagPayloads(group.branches)) {
      candidates.push({
        kind: "dispatch",
        reportNode: group.head,
        subjectLabel: group.subjectLabel,
        tagField: group.tagField,
        branches: group.branches,
      });
    }
    activeGroups.delete(key);
  };

  for (const stmt of statements) {
    for (const [key, group] of activeGroups) {
      if (mutatesOrShadowsRoot(stmt, group.root)) flushGroup(key);
    }
    if (stmt.type !== "IfStatement" || stmt.alternate !== null) continue;
    const matched = extractBranchPresences(stmt, source);
    if (matched === null) continue;
    const key = `${matched.subject.key}::${matched.tagField}`;
    const existing = activeGroups.get(key);
    if (existing === undefined) {
      activeGroups.set(key, {
        head: stmt,
        subjectLabel: matched.subject.label,
        tagField: matched.tagField,
        root: matched.subject.root,
        branches: [...matched.branches],
      });
    } else {
      existing.branches.push(...matched.branches);
    }
    if (mutatesOrShadowsRoot(stmt.consequent, matched.subject.root)) flushGroup(key);
  }
  for (const key of [...activeGroups.keys()]) flushGroup(key);
}

function collectSwitchCandidates(
  node: ESTree.SwitchStatement,
  source: SourceCode,
  candidates: Candidate[],
  reportedNodes: Set<Node>,
): void {
  const disc = readMemberOf(node.discriminant, source);
  if (disc === null) return;
  const dispatchBranches: DispatchBranch[] = [];
  for (let i = 0; i < node.cases.length; i += 1) {
    const clause = node.cases[i];
    const prev = i > 0 ? node.cases[i - 1] : undefined;
    const stmts = isolatedLiteralCaseStatements(clause, prev);
    if (stmts === null || clause?.test === null || clause === undefined) continue;
    const lit = literalTag(clause.test);
    if (lit === null) continue;
    const tag: TagTest = {
      subject: disc.subject,
      tagField: disc.field,
      tagNode: disc.expr,
      literalKey: lit.key,
      literalLabel: lit.label,
      equal: true,
    };
    scanBlockForAbsenceThrows(stmts, tag, source, candidates, reportedNodes);
    for (const presence of collectBranchPayloadChecks(stmts, disc.subject.key, disc.field, disc.subject.root, source)) {
      dispatchBranches.push(toDispatchBranch(tag, presence));
    }
  }
  if (hasDistinctTagPayloads(dispatchBranches)) {
    candidates.push({
      kind: "dispatch",
      reportNode: node,
      subjectLabel: disc.subject.label,
      tagField: disc.field,
      branches: dispatchBranches,
    });
  }
}

function isolatedLiteralCaseStatements(
  clause: ESTree.SwitchCase | undefined,
  prev: ESTree.SwitchCase | undefined,
): readonly ESTree.Statement[] | null {
  if (clause === undefined || clause.test === null) return null;
  const [first, second] = clause.consequent;
  if (first === undefined) return null;
  if (prev !== undefined) {
    const [prevFirst] = prev.consequent;
    if (prevFirst === undefined || !caseTerminates(prev.consequent)) return null;
  }
  return second === undefined && first.type === "BlockStatement" ? first.body : clause.consequent;
}

function caseTerminates(consequent: readonly ESTree.Statement[]): boolean {
  const [first, second] = consequent;
  const stmts = first !== undefined && second === undefined && first.type === "BlockStatement" ? first.body : consequent;
  const last = stmts.at(-1);
  return last !== undefined && unconditionallyExits(last);
}

function scanBlockForAbsenceThrows(
  statements: readonly ESTree.Statement[],
  tag: TagTest,
  source: SourceCode,
  candidates: Candidate[],
  reportedNodes: Set<Node>,
): void {
  for (const stmt of statements) {
    if (stmt.type === "IfStatement" && stmt.alternate === null && throwsBuiltinError(stmt.consequent)) {
      const absence = parsePresenceTest(stmt.test, tag.subject.key, tag.tagField, source);
      if (absence !== null && !absence.present) {
        pushThrowCandidate(candidates, reportedNodes, toThrowCandidate(stmt, tag, absence));
      }
    }
    if (unconditionallyExits(stmt) || mutatesOrShadowsRoot(stmt, tag.subject.root)) break;
  }
}

function extractBranchPresences(
  ifStmt: ESTree.IfStatement,
  source: SourceCode,
): { readonly subject: SubjectPath; readonly tagField: string; readonly branches: readonly DispatchBranch[] } | null {
  const test = unwrapExpression(ifStmt.test);
  const inline = extractConjunctionBranchPresences(test, source);
  if (inline !== null) return inline;
  const tag = matchTagComparison(test, source);
  if (tag === null || !tag.equal) return null;
  const stmts = ifStmt.consequent.type === "BlockStatement" ? ifStmt.consequent.body : [ifStmt.consequent];
  const presences = collectBranchPayloadChecks(stmts, tag.subject.key, tag.tagField, tag.subject.root, source);
  return presences.length === 0
    ? null
    : { subject: tag.subject, tagField: tag.tagField, branches: presences.map((presence) => toDispatchBranch(tag, presence)) };
}

interface UnwrapScanContext {
  readonly subjectKey: string;
  readonly tagField: string;
  readonly root: string;
  readonly names: ReadonlySet<string>;
  readonly source: SourceCode;
  readonly record: (presence: PresenceTest) => void;
}

function collectBranchPayloadChecks(
  statements: readonly ESTree.Statement[],
  subjectKey: string,
  tagField: string,
  root: string,
  source: SourceCode,
): readonly PresenceTest[] {
  const found: PresenceTest[] = [];
  const leading = findLeadingPresenceGuard(statements, subjectKey, tagField, root, source);
  if (leading !== null) found.push(leading);
  collectNullishUnwrapsInStatements(statements, {
    subjectKey,
    tagField,
    root,
    names: new Set([root]),
    source,
    record: (presence) => {
      found.push(presence);
    },
  });
  return found;
}

function collectNullishUnwrapsInStatements(statements: readonly ESTree.Statement[], ctx: UnwrapScanContext): boolean {
  for (const stmt of statements) {
    if (shadowsRootDeclaration(stmt, ctx.names) || scanStatementForNullishUnwraps(stmt, ctx)) return true;
    if (unconditionallyExits(stmt)) break;
  }
  return false;
}

function shadowsRootDeclaration(stmt: ESTree.Statement, names: ReadonlySet<string>): boolean {
  return (
    (stmt.type === "VariableDeclaration" || stmt.type === "FunctionDeclaration" || stmt.type === "ClassDeclaration") &&
    declarationBindsAny(stmt, names)
  );
}

function scanStatementForNullishUnwraps(stmt: ESTree.Statement, ctx: UnwrapScanContext): boolean {
  switch (stmt.type) {
    case "BlockStatement":
      return collectNullishUnwrapsInStatements(stmt.body, ctx);
    case "IfStatement":
      return scanIfStatementForUnwraps(stmt, ctx);
    case "TryStatement":
      return scanTryStatementForUnwraps(stmt, ctx);
    case "ForStatement":
    case "WhileStatement":
    case "DoWhileStatement":
    case "ForInStatement":
    case "ForOfStatement":
    case "SwitchStatement":
      return mutatesOrShadowsRoot(stmt, ctx.root) || scanExprForNullishUnwraps(stmt, ctx);
    case "LabeledStatement":
      return scanStatementForNullishUnwraps(stmt.body, ctx);
    case "FunctionDeclaration":
    case "ClassDeclaration":
      return false;
    default:
      return scanExprForNullishUnwraps(stmt, ctx);
  }
}

function scanIfStatementForUnwraps(stmt: ESTree.IfStatement, ctx: UnwrapScanContext): boolean {
  if (scanExprForNullishUnwraps(stmt.test, ctx)) return true;
  const consMutated = collectNullishUnwrapsInStatements(asStatementList(stmt.consequent), ctx);
  const altMutated = stmt.alternate !== null && collectNullishUnwrapsInStatements(asStatementList(stmt.alternate), ctx);
  return consMutated || altMutated;
}

function scanTryStatementForUnwraps(stmt: ESTree.TryStatement, ctx: UnwrapScanContext): boolean {
  if (collectNullishUnwrapsInStatements(stmt.block.body, ctx)) return true;
  const catchMutated =
    stmt.handler !== null &&
    !(stmt.handler.param !== null && patternBindsAny(stmt.handler.param, ctx.names)) &&
    collectNullishUnwrapsInStatements(stmt.handler.body.body, ctx);
  const finalizerMutated =
    !catchMutated && stmt.finalizer !== null && collectNullishUnwrapsInStatements(stmt.finalizer.body, ctx);
  return catchMutated || finalizerMutated;
}

function asStatementList(stmt: ESTree.Statement): readonly ESTree.Statement[] {
  return stmt.type === "BlockStatement" ? stmt.body : [stmt];
}

function scanExprForNullishUnwraps(node: Node, ctx: UnwrapScanContext): boolean {
  if (isNestedScopeBoundary(node)) return false;
  if (mutatesOrShadowsNode(node, ctx)) return true;
  const unwrap = matchNullishUnwrapNode(node, ctx);
  if (unwrap !== null) ctx.record(unwrap);
  return forEachOwnAstChild(node, (child) => scanExprForNullishUnwraps(child, ctx));
}

function isNestedScopeBoundary(node: Node): boolean {
  return (
    node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression" ||
    node.type === "ArrowFunctionExpression" ||
    node.type === "ClassDeclaration" ||
    node.type === "ClassExpression"
  );
}

function mutatesOrShadowsNode(node: Node, ctx: UnwrapScanContext): boolean {
  if (node.type === "VariableDeclaration") return declarationBindsAny(node, ctx.names);
  if (node.type === "CatchClause") return node.param !== null && patternBindsAny(node.param, ctx.names);
  if (node.type === "AssignmentExpression") return targetHasRoot(node.left, ctx.root, ctx.names);
  if (node.type === "UpdateExpression" || (node.type === "UnaryExpression" && node.operator === "delete")) {
    return targetHasRoot(node.argument, ctx.root, ctx.names);
  }
  return false;
}

function matchNullishUnwrapNode(node: Node, ctx: UnwrapScanContext): PresenceTest | null {
  let target: Node | null = null;
  if (node.type === "LogicalExpression" && node.operator === "??") {
    target = node.left;
  } else if (node.type === "MemberExpression" && node.optional) {
    target = node.object;
  } else if (node.type === "CallExpression" && node.optional) {
    target = node.callee;
  }
  return target === null
    ? null
    : matchFieldRead(target, ctx.subjectKey, ctx.tagField, ctx.source, { present: true, explicitNullish: true });
}

function extractConjunctionBranchPresences(
  test: Node,
  source: SourceCode,
): { readonly subject: SubjectPath; readonly tagField: string; readonly branches: readonly DispatchBranch[] } | null {
  if (test.type !== "LogicalExpression" || test.operator !== "&&") return null;
  const [first, ...rest] = flattenLogical(test, "&&");
  const tag = first !== undefined ? matchTagComparison(first, source) : null;
  if (tag === null || !tag.equal) return null;
  const branches: DispatchBranch[] = [];
  for (const part of rest) {
    const presence = parsePresenceTest(part, tag.subject.key, tag.tagField, source);
    if (presence !== null && presence.present) {
      branches.push(toDispatchBranch(tag, presence));
    }
  }
  return branches.length === 0 ? null : { subject: tag.subject, tagField: tag.tagField, branches };
}

function findLeadingPresenceGuard(
  statements: readonly ESTree.Statement[],
  subjectKey: string,
  tagField: string,
  root: string,
  source: SourceCode,
): PresenceTest | null {
  for (const stmt of statements) {
    if (stmt.type === "IfStatement") {
      const presence = parsePresenceTest(stmt.test, subjectKey, tagField, source);
      if (
        presence !== null &&
        (presence.present ||
          (stmt.alternate === null && unconditionallyExits(stmt.consequent) && !unconditionallyThrows(stmt.consequent)))
      ) {
        return presence;
      }
      return null;
    }
    if (stmt.type === "VariableDeclaration" && !mutatesOrShadowsRoot(stmt, root)) continue;
    return null;
  }
  return null;
}

function toThrowCandidate(reportNode: Node, tag: TagTest, absence: PresenceTest): ThrowCandidate {
  return {
    kind: "throw",
    reportNode,
    subjectLabel: tag.subject.label,
    subjectNode: tag.subject.expr,
    tagField: tag.tagField,
    tagNode: tag.tagNode,
    literalLabel: tag.literalLabel,
    field: absence.field,
    fieldNode: absence.fieldNode,
    explicitNullish: absence.explicitNullish,
  };
}

function toDispatchBranch(tag: TagTest, presence: PresenceTest): DispatchBranch {
  return {
    subjectNode: tag.subject.expr,
    tagNode: tag.tagNode,
    literalKey: tag.literalKey,
    literalLabel: tag.literalLabel,
    field: presence.field,
    fieldNode: presence.fieldNode,
    explicitNullish: presence.explicitNullish,
  };
}

function pushThrowCandidate(candidates: Candidate[], reportedNodes: Set<Node>, candidate: ThrowCandidate): void {
  if (reportedNodes.has(candidate.reportNode)) return;
  reportedNodes.add(candidate.reportNode);
  candidates.push(candidate);
}

function hasDistinctTagPayloads(branches: readonly DispatchBranch[]): boolean {
  const tags = new Set<string>();
  const fields = new Set<string>();
  const tagsPerField = new Map<string, Set<string>>();
  for (const branch of branches) {
    tags.add(branch.literalKey);
    fields.add(branch.field);
    let set = tagsPerField.get(branch.field);
    if (set === undefined) {
      set = new Set();
      tagsPerField.set(branch.field, set);
    }
    set.add(branch.literalKey);
  }
  if (tags.size < 2 || fields.size < 2) return false;
  let specializedFields = 0;
  for (const fieldTags of tagsPerField.values()) {
    if (fieldTags.size < tags.size) specializedFields += 1;
  }
  return specializedFields >= 2;
}

function matchTagComparison(node: Node, source: SourceCode): TagTest | null {
  const expr = unwrapExpression(node);
  if (expr.type !== "BinaryExpression" || (expr.operator !== "===" && expr.operator !== "!==")) return null;
  const equal = expr.operator === "===";
  for (const [side, other] of [[expr.left, expr.right], [expr.right, expr.left]] as const) {
    const member = readMemberOf(side, source);
    const lit = literalTag(other);
    if (member !== null && lit !== null) {
      return {
        subject: member.subject,
        tagField: member.field,
        tagNode: member.expr,
        literalKey: lit.key,
        literalLabel: lit.label,
        equal,
      };
    }
  }
  return null;
}

function parsePresenceTest(
  node: Node,
  subjectKey: string,
  tagField: string,
  source: SourceCode,
): PresenceTest | null {
  const expr = unwrapExpression(node);
  if (expr.type === "LogicalExpression") return parseCompoundPresence(expr, subjectKey, tagField, source);
  if (expr.type === "BinaryExpression") return parseBinaryPresence(expr, subjectKey, tagField, source);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return matchFieldRead(expr.argument, subjectKey, tagField, source, { present: false, explicitNullish: false });
  }
  return matchFieldRead(expr, subjectKey, tagField, source, { present: true, explicitNullish: false });
}

function parseCompoundPresence(
  expr: ESTree.LogicalExpression,
  subjectKey: string,
  tagField: string,
  source: SourceCode,
): PresenceTest | null {
  if (expr.operator !== "||" && expr.operator !== "&&") return null;
  const left = parsePresenceTest(expr.left, subjectKey, tagField, source);
  const right = parsePresenceTest(expr.right, subjectKey, tagField, source);
  if (left === null || right === null || left.field !== right.field || left.present !== right.present) return null;
  const matchesOp = (expr.operator === "||" && !left.present) || (expr.operator === "&&" && left.present);
  return matchesOp
    ? { field: left.field, fieldNode: left.fieldNode, present: left.present, explicitNullish: left.explicitNullish && right.explicitNullish }
    : null;
}

function parseBinaryPresence(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  subjectKey: string,
  tagField: string,
  source: SourceCode,
): PresenceTest | null {
  if (expr.operator !== "===" && expr.operator !== "!==" && expr.operator !== "==" && expr.operator !== "!=") return null;
  const present = expr.operator === "!==" || expr.operator === "!=";
  for (const [side, other] of [[expr.left, expr.right], [expr.right, expr.left]] as const) {
    if (isNullishLiteral(other)) {
      const matched = matchFieldRead(side, subjectKey, tagField, source, { present, explicitNullish: true });
      if (matched !== null) return matched;
    }
    const sideExpr = unwrapExpression(side);
    if (sideExpr.type === "UnaryExpression" && sideExpr.operator === "typeof" && staticString(other) === "undefined") {
      const matched = matchFieldRead(sideExpr.argument, subjectKey, tagField, source, { present, explicitNullish: true });
      if (matched !== null) return matched;
    }
  }
  return null;
}

function matchFieldRead(
  node: Node,
  subjectKey: string,
  tagField: string,
  source: SourceCode,
  flags: { readonly present: boolean; readonly explicitNullish: boolean },
): PresenceTest | null {
  const member = readMemberOf(node, source);
  if (member === null || member.subject.key !== subjectKey || member.field === tagField) return null;
  return { field: member.field, fieldNode: member.expr, present: flags.present, explicitNullish: flags.explicitNullish };
}

function isNullishLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Literal") return expr.value === null && !("regex" in expr && expr.regex !== undefined);
  if (expr.type === "Identifier") return expr.name === "undefined";
  return expr.type === "UnaryExpression" && expr.operator === "void";
}

function readMemberOf(
  node: Node,
  source: SourceCode,
): { readonly subject: SubjectPath; readonly field: string; readonly expr: ESTree.Expression } | null {
  const expr = unwrapExpression(node);
  if (expr.type !== "MemberExpression" || expr.optional) return null;
  const field = getPropertyName(expr);
  if (field === null) return null;
  const subject = subjectPath(expr.object, source);
  return subject === null ? null : { subject, field, expr };
}

function subjectPath(node: Node, source: SourceCode, depth = 0): SubjectPath | null {
  if (depth > MAX_SUBJECT_DEPTH) return null;
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") return { key: `id:${expr.name}`, root: expr.name, label: expr.name, expr };
  if (expr.type === "ThisExpression") return { key: "this", root: "this", label: "this", expr };
  if (expr.type === "MemberExpression" && !expr.optional) {
    const prop = getPropertyName(expr);
    if (prop === null) return null;
    const base = subjectPath(expr.object, source, depth + 1);
    return base === null
      ? null
      : { key: `${base.key}[${JSON.stringify(prop)}]`, root: base.root, label: source.getText(expr), expr };
  }
  return null;
}

function literalTag(node: Node): { readonly key: string; readonly label: string } | null {
  const expr = unwrapExpression(node);
  if (expr.type === "Literal") {
    if ("regex" in expr && expr.regex !== undefined) return null;
    if (typeof expr.value === "string") return { key: `s:${expr.value}`, label: JSON.stringify(expr.value) };
    if (typeof expr.value === "number") return { key: `n:${String(expr.value)}`, label: String(expr.value) };
    return null;
  }
  if (expr.type === "UnaryExpression" && expr.operator === "-") {
    const arg = unwrapExpression(expr.argument);
    if (arg.type === "Literal" && typeof arg.value === "number") {
      return { key: `n:${String(-arg.value)}`, label: String(-arg.value) };
    }
  }
  const str = staticString(expr);
  return str === null ? null : { key: `s:${str}`, label: JSON.stringify(str) };
}

function flattenLogical(node: Node, operator: "&&" | "||"): Node[] {
  const expr = unwrapExpression(node);
  if (expr.type === "LogicalExpression" && expr.operator === operator) {
    return [...flattenLogical(expr.left, operator), ...flattenLogical(expr.right, operator)];
  }
  return [expr];
}

function throwsBuiltinError(node: ESTree.Statement): boolean {
  if (!unconditionallyThrows(node)) return false;
  const throwStmt = node.type === "ThrowStatement" ? node : (node.type === "BlockStatement" ? node.body.at(-1) : undefined);
  if (throwStmt?.type !== "ThrowStatement") return false;
  const arg = unwrapExpression(throwStmt.argument);
  if (arg.type !== "NewExpression" && arg.type !== "CallExpression") return false;
  const callee = unwrapExpression(arg.callee);
  return callee.type === "Identifier" && BUILTIN_ERROR_NAMES.has(callee.name);
}

function unconditionallyThrows(node: ESTree.Statement): boolean {
  if (node.type === "ThrowStatement") return true;
  if (node.type !== "BlockStatement" || node.body.length === 0) return false;
  for (let index = 0; index < node.body.length - 1; index += 1) {
    const stmt = node.body[index];
    if (stmt === undefined || containsNonThrowExit(stmt)) return false;
  }
  return node.body.at(-1)?.type === "ThrowStatement";
}

function containsNonThrowExit(node: Node): boolean {
  if (node.type === "ReturnStatement" || node.type === "BreakStatement" || node.type === "ContinueStatement") {
    return true;
  }
  if (node.type === "FunctionDeclaration" || node.type === "FunctionExpression" || node.type === "ArrowFunctionExpression") {
    return false;
  }
  return forEachOwnAstChild(node, containsNonThrowExit);
}

function unconditionallyExits(node: ESTree.Statement): boolean {
  const single = unwrapSingleStatement(node);
  const target = single ?? (node.type === "BlockStatement" ? node.body.at(-1) : undefined);
  return (
    target?.type === "ReturnStatement" ||
    target?.type === "ThrowStatement" ||
    target?.type === "BreakStatement" ||
    target?.type === "ContinueStatement"
  );
}

function unwrapSingleStatement(node: ESTree.Statement): ESTree.Statement | null {
  if (node.type !== "BlockStatement") return node;
  const [only, extra] = node.body;
  return only !== undefined && extra === undefined ? only : null;
}

function mutatesOrShadowsRoot(node: Node, root: string): boolean {
  const names = new Set([root]);
  return checkMutatesOrShadows(node, root, names);
}

function checkMutatesOrShadows(node: Node, root: string, names: ReadonlySet<string>): boolean {
  if (directlyMutatesOrShadows(node, root, names)) return true;
  return forEachOwnAstChild(node, (child) => {
    if (child.type === "FunctionDeclaration" || child.type === "FunctionExpression" || child.type === "ArrowFunctionExpression") {
      return false;
    }
    return checkMutatesOrShadows(child, root, names);
  });
}

function directlyMutatesOrShadows(node: Node, root: string, names: ReadonlySet<string>): boolean {
  switch (node.type) {
    case "VariableDeclaration":
    case "FunctionDeclaration":
    case "ClassDeclaration":
      return declarationBindsAny(node, names);
    case "CatchClause":
      return node.param !== null && patternBindsAny(node.param, names);
    case "AssignmentExpression":
      return targetHasRoot(node.left, root, names);
    case "UpdateExpression":
      return targetHasRoot(node.argument, root, names);
    case "UnaryExpression":
      return node.operator === "delete" && targetHasRoot(node.argument, root, names);
    case "ForInStatement":
    case "ForOfStatement":
      return node.left.type === "VariableDeclaration"
        ? declarationBindsAny(node.left, names)
        : targetHasRoot(node.left, root, names);
    default:
      return false;
  }
}

function targetHasRoot(node: Node, root: string, names: ReadonlySet<string>): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") return expr.name === root;
  if (expr.type === "ThisExpression") return root === "this";
  if (expr.type === "MemberExpression") return targetHasRoot(expr.object, root, names);
  if (expr.type === "AssignmentPattern") return targetHasRoot(expr.left, root, names);
  if (expr.type === "RestElement") return targetHasRoot(expr.argument, root, names);
  if (expr.type === "ArrayPattern") {
    return expr.elements.some((element) => element !== null && targetHasRoot(element, root, names));
  }
  if (expr.type === "ObjectPattern") {
    return expr.properties.some((prop) =>
      prop.type === "RestElement"
        ? targetHasRoot(prop.argument, root, names)
        : targetHasRoot(prop.value, root, names),
    );
  }
  return patternBindsAny(expr, names);
}

function evaluateCandidates(file: TsrsFile, candidates: readonly Candidate[]): (ReportData | null)[] {
  const native = nativeTypes(file);
  const queryNodes: Node[] = [];
  const indexByNode = new Map<Node, number>();
  const enqueue = (expr: Node): void => {
    if (indexByNode.has(expr)) return;
    indexByNode.set(expr, queryNodes.length);
    queryNodes.push(expr);
  };

  for (const candidate of candidates) {
    if (candidate.kind === "throw") {
      enqueue(candidate.subjectNode);
      enqueue(candidate.tagNode);
      enqueue(candidate.fieldNode);
    } else {
      for (const branch of candidate.branches) {
        enqueue(branch.subjectNode);
        enqueue(branch.tagNode);
        enqueue(branch.fieldNode);
      }
    }
  }

  const tsNodes = queryNodes.map((expr) => native.outerNode(expr));
  const validIndices: number[] = [];
  const validTsNodes = [];
  for (let i = 0; i < tsNodes.length; i += 1) {
    const tsNode = tsNodes[i];
    if (tsNode !== undefined) {
      validIndices.push(i);
      validTsNodes.push(tsNode);
    }
  }
  const resolved: (Type | undefined)[] = Array.from({ length: queryNodes.length });
  if (validTsNodes.length > 0) {
    const types = native.checker.getTypeAtLocation(validTsNodes);
    validIndices.forEach((origIdx, pos) => {
      resolved[origIdx] = types[pos];
    });
  }

  const typeOf = (expr: Node): Type | undefined => {
    const idx = indexByNode.get(expr);
    return idx === undefined ? undefined : resolved[idx];
  };

  return candidates.map((candidate) =>
    candidate.kind === "throw"
      ? checkThrowCandidate(candidate, typeOf, native)
      : checkDispatchCandidate(candidate, typeOf, native),
  );
}

function checkThrowCandidate(
  candidate: ThrowCandidate,
  typeOf: (expr: Node) => Type | undefined,
  native: NativeTypes,
): ReportData | null {
  const subjectType = typeOf(candidate.subjectNode);
  const tagType = typeOf(candidate.tagNode);
  const fieldType = typeOf(candidate.fieldNode);
  if (
    subjectType === undefined ||
    tagType === undefined ||
    fieldType === undefined ||
    isAlreadyDiscriminatedUnion(subjectType, candidate.tagField, native) ||
    !isFiniteLiteralTagType(tagType, native) ||
    !isStillNullableAtCheck(fieldType, candidate.explicitNullish, native)
  ) {
    return null;
  }
  return {
    messageId: "tagGuardedNullThrow",
    data: {
      subject: candidate.subjectLabel,
      field: candidate.field,
      tag: candidate.tagField,
      literal: candidate.literalLabel,
    },
  };
}

function checkDispatchCandidate(
  candidate: DispatchCandidate,
  typeOf: (expr: Node) => Type | undefined,
  native: NativeTypes,
): ReportData | null {
  const [firstBranch] = candidate.branches;
  if (firstBranch === undefined) return null;
  const subjectType = typeOf(firstBranch.subjectNode);
  const tagType = typeOf(firstBranch.tagNode);
  if (
    subjectType === undefined ||
    tagType === undefined ||
    isAlreadyDiscriminatedUnion(subjectType, candidate.tagField, native) ||
    !isFiniteLiteralTagType(tagType, native)
  ) {
    return null;
  }
  const proven: DispatchBranch[] = [];
  for (const branch of candidate.branches) {
    const fieldType = typeOf(branch.fieldNode);
    if (fieldType !== undefined && isStillNullableAtCheck(fieldType, branch.explicitNullish, native)) {
      proven.push(branch);
    }
  }
  if (!hasDistinctTagPayloads(proven)) return null;
  const distinctFields = [...new Set(proven.map((branch) => `\`${branch.field}\``))].slice(0, 4).join(", ");
  return {
    messageId: "multiTagNullableDispatch",
    data: {
      subject: candidate.subjectLabel,
      tag: candidate.tagField,
      fields: distinctFields,
    },
  };
}

function isAlreadyDiscriminatedUnion(subjectType: Type, tagField: string, native: NativeTypes): boolean {
  const flags = native.sync.TypeFlags;
  const nullishMask = flags.Null | flags.Undefined;
  const variants = unionMembers(subjectType).filter((member) => (member.flags & nullishMask) === 0);
  if (variants.length < MIN_TAG_MEMBERS) return false;
  const seenKeys = new Set<string>();
  for (const variant of variants) {
    const tagPropType = native.checker.getTypeOfPropertyOfType(variant, tagField);
    if (tagPropType === undefined) return false;
    const keys = finiteTagLiteralKeys(tagPropType, native);
    if (keys === null || keys.length === 0) return false;
    for (const key of keys) {
      if (seenKeys.has(key)) return false;
      seenKeys.add(key);
    }
  }
  return seenKeys.size >= MIN_TAG_MEMBERS;
}

function finiteTagLiteralKeys(type: Type, native: NativeTypes): readonly string[] | null {
  const flags = native.sync.TypeFlags;
  const nullishMask = flags.Null | flags.Undefined;
  const members = unionMembers(type);
  if (members.some((member) => (member.flags & nullishMask) !== 0)) return null;
  const keys: string[] = [];
  for (const member of members) {
    if (member.isStringLiteralType()) keys.push(`s:${member.value}`);
    else if (member.isNumberLiteralType()) keys.push(`n:${String(member.value)}`);
    else if (member.isBigIntLiteralType()) keys.push(`bi:${String(member.value)}`);
    else return null;
  }
  return keys;
}

function isFiniteLiteralTagType(type: Type, native: NativeTypes): boolean {
  const keys = finiteTagLiteralKeys(type, native);
  return keys !== null && keys.length >= MIN_TAG_MEMBERS && keys.length <= MAX_TAG_MEMBERS;
}

function isStillNullableAtCheck(type: Type, explicitNullish: boolean, native: NativeTypes): boolean {
  const flags = native.sync.TypeFlags;
  const nullishMask = flags.Null | flags.Undefined;
  const members = unionMembers(type);
  if (members.some((member) => (member.flags & (flags.Any | flags.Unknown)) !== 0)) return false;
  let hasNullish = false;
  let hasValue = false;
  const falsyScalarMask = flags.Boolean | flags.BooleanLiteral | flags.Number | flags.NumberLiteral | flags.BigInt | flags.BigIntLiteral;
  for (const member of members) {
    if ((member.flags & nullishMask) !== 0) {
      hasNullish = true;
    } else if ((member.flags & flags.Never) === 0) {
      hasValue = true;
      if (!explicitNullish && (member.flags & falsyScalarMask) !== 0) return false;
    }
  }
  return hasNullish && hasValue;
}
