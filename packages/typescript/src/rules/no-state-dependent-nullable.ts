/**
 * @fileoverview no-state-dependent-nullable — use a discriminated union instead of checking that a tag-coupled nullable field is present.
 *
 * Type-aware: detects two consumer patterns on flat (non-discriminated-union) subjects where
 * TypeScript still types a payload field as nullable or optional even after narrowing a closed
 * string/number/bigint literal tag (or both polarities of a non-nullish boolean flag) on the same subject:
 * 1. Tag-gated built-in error throws (`if (x.tag === "a" && x.field == null) throw new Error(...)`,
 *    `if (x.tag !== "a" || x.field == null) throw new Error(...)`, nested `if`/early-exit/`switch` throws).
 * 2. Multi-tag nullable payload dispatches (`if / else if / else`, sibling `if` statements,
 *    early-exit continuations, or `switch (x.tag)`) where at least two distinct literal tag values
 *    (or both polarities of a non-nullish boolean flag) guard or unwrap (`if`, `??`, `?.`, or
 *    explicit nullish ternary) distinct nullable or optional payload fields of the same subject.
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

interface DispatchTagTest {
  readonly subject: SubjectPath;
  readonly tagField: string;
  readonly tagNode: ESTree.Expression;
  readonly literalKey: string;
  readonly literalLabel: string;
  readonly equal: boolean;
  readonly booleanTag: boolean;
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
  readonly dispatchKey: string;
  readonly subjectLabel: string;
  readonly tagField: string;
  readonly booleanTag: boolean;
  readonly coveredNodes: readonly Node[];
  readonly branches: readonly DispatchBranch[];
}

type Candidate = ThrowCandidate | DispatchCandidate;

interface ReportData {
  readonly messageId: "multiTagNullableDispatch" | "tagGuardedNullThrow";
  readonly data: Record<string, string>;
}

interface SiblingDispatchGroup {
  readonly head: ESTree.IfStatement;
  readonly subjectKey: string;
  readonly subjectLabel: string;
  readonly subjectNode: Node;
  readonly tagField: string;
  readonly tagNode: Node;
  readonly root: string;
  readonly booleanTag: boolean;
  allPureExits: boolean;
  hasNegatedEqualityGuard: boolean;
  complementKey: string;
  complementLabel: string;
  readonly seenTagKeys: Set<string>;
  readonly coveredNodes: Node[];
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
        const suppressedDispatch = new Map<Node, Set<string>>();
        const markSuppressed = (node: Node, dispatchKey: string): void => {
          let keys = suppressedDispatch.get(node);
          if (keys === undefined) {
            keys = new Set();
            suppressedDispatch.set(node, keys);
          }
          keys.add(dispatchKey);
        };
        candidates.forEach((candidate, index) => {
          const report = results[index];
          if (report == null) return;
          if (candidate.kind === "dispatch") {
            if (suppressedDispatch.get(candidate.reportNode)?.has(candidate.dispatchKey) === true) return;
            markSuppressed(candidate.reportNode, candidate.dispatchKey);
            for (const covered of candidate.coveredNodes) {
              markSuppressed(covered, candidate.dispatchKey);
            }
          }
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
  const state = walkIfChainBranches(head, source);
  if (state.targetKey === null) return;
  const coveredNodes: Node[] = [...state.coveredNodes];
  if (
    state.tail !== null &&
    state.allPureTagTests &&
    (!state.booleanTag || state.seenTagKeys.size === 1)
  ) {
    const tailScan = collectBranchPayloadChecks(
      asStatementList(state.tail),
      state.subjectKey,
      state.tagField,
      state.root,
      source,
    );
    appendComplementaryBranches(tailScan.presences, state);
    coveredNodes.push(...tailScan.coveredNodes);
  }
  if (hasDistinctTagPayloads(state.branches)) {
    candidates.push({
      kind: "dispatch",
      reportNode: head,
      dispatchKey: `${state.subjectKey}::${state.tagField}`,
      subjectLabel: state.subjectLabel,
      tagField: state.tagField,
      booleanTag: state.booleanTag,
      coveredNodes,
      branches: state.branches,
    });
  }
}

interface IfChainState {
  targetKey: string | null;
  subjectKey: string;
  subjectLabel: string;
  subjectNode: Node;
  tagField: string;
  tagNode: Node;
  root: string;
  booleanTag: boolean;
  allPureTagTests: boolean;
  hasNegatedTag: boolean;
  complementKey: string;
  complementLabel: string;
  readonly seenTagKeys: Set<string>;
  readonly coveredNodes: Node[];
  readonly branches: DispatchBranch[];
  tail: ESTree.Statement | null;
}

function walkIfChainBranches(head: ESTree.IfStatement, source: SourceCode): IfChainState {
  const state: IfChainState = {
    targetKey: null,
    subjectKey: "",
    subjectLabel: "",
    subjectNode: head,
    tagField: "",
    tagNode: head,
    root: "",
    booleanTag: false,
    allPureTagTests: true,
    hasNegatedTag: false,
    complementKey: "else",
    complementLabel: "else",
    seenTagKeys: new Set(),
    coveredNodes: [],
    branches: [],
    tail: head,
  };
  let current: ESTree.Statement | null = head;
  while (current?.type === "IfStatement") {
    stepIfChainBranch(current, state, source);
    current = current.alternate;
  }
  state.tail = current;
  return state;
}

function stepIfChainBranch(stmt: ESTree.IfStatement, state: IfChainState, source: SourceCode): void {
  const pureTag = matchDispatchTag(stmt.test, source);
  const matched = extractBranchPresences(stmt, source);
  if (matched !== null) {
    const key = `${matched.subject.key}::${matched.tagField}::${String(matched.booleanTag)}`;
    if (state.targetKey === null) {
      initIfChainTarget(state, key, matched);
    }
    if (
      key !== state.targetKey ||
      (pureTag !== null && !pureTag.equal && (state.branches.length > 0 || state.hasNegatedTag || state.seenTagKeys.size > 0))
    ) {
      state.allPureTagTests = false;
      return;
    }
    state.branches.push(...matched.branches);
    state.coveredNodes.push(...matched.coveredNodes);
    recordPureTagStep(stmt.test, pureTag, state);
    return;
  }
  if (pureTag !== null && state.targetKey !== null) {
    const key = `${pureTag.subject.key}::${pureTag.tagField}::${String(pureTag.booleanTag)}`;
    if (key === state.targetKey && !mutatesOrShadowsRoot(stmt.test, state.root) && pureTag.equal) {
      state.seenTagKeys.add(pureTag.literalKey);
      if (!state.booleanTag) {
        state.complementKey = "else";
        state.complementLabel = "else";
      }
      return;
    }
  }
  state.allPureTagTests = false;
}

function initIfChainTarget(
  state: IfChainState,
  key: string,
  matched: NonNullable<ReturnType<typeof extractBranchPresences>>,
): void {
  state.targetKey = key;
  state.subjectKey = matched.subject.key;
  state.subjectLabel = matched.subject.label;
  state.subjectNode = matched.subject.expr;
  state.tagField = matched.tagField;
  state.tagNode = matched.tagNode;
  state.root = matched.subject.root;
  state.booleanTag = matched.booleanTag;
}

function recordPureTagStep(test: ESTree.Expression, pureTag: DispatchTagTest | null, state: IfChainState): void {
  if (pureTag === null || mutatesOrShadowsRoot(test, state.root)) {
    state.allPureTagTests = false;
    return;
  }
  if (!pureTag.equal) state.hasNegatedTag = true;
  state.seenTagKeys.add(pureTag.literalKey);
  const comp = complementOfTag(pureTag);
  state.complementKey = state.seenTagKeys.size === 1 ? comp.key : (state.booleanTag ? comp.key : "else");
  state.complementLabel = state.seenTagKeys.size === 1 ? comp.label : (state.booleanTag ? comp.label : "else");
}

function appendComplementaryBranches(presences: readonly PresenceTest[], state: IfChainState): void {
  for (const presence of presences) {
    state.branches.push({
      subjectNode: state.subjectNode,
      tagNode: state.tagNode,
      literalKey: state.complementKey,
      literalLabel: state.complementLabel,
      field: presence.field,
      fieldNode: presence.fieldNode,
      explicitNullish: presence.explicitNullish,
    });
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
        dispatchKey: `${group.subjectKey}::${group.tagField}`,
        subjectLabel: group.subjectLabel,
        tagField: group.tagField,
        booleanTag: group.booleanTag,
        coveredNodes: group.coveredNodes,
        branches: group.branches,
      });
    }
    activeGroups.delete(key);
  };

  for (const stmt of statements) {
    for (const [key, group] of activeGroups) {
      if (mutatesOrShadowsRoot(stmt, group.root)) flushGroup(key);
    }
    const handledGroupKey = processSiblingIfStatement(stmt, activeGroups, flushGroup, source);
    for (const [key, group] of activeGroups) {
      if (key === handledGroupKey || !group.allPureExits || group.branches.length === 0) continue;
      collectContinuationStatementChecks(stmt, group, source);
    }
    if (unconditionallyExits(stmt)) {
      for (const key of [...activeGroups.keys()]) flushGroup(key);
    }
  }
  for (const key of [...activeGroups.keys()]) flushGroup(key);
}

function processSiblingIfStatement(
  stmt: ESTree.Statement,
  activeGroups: Map<string, SiblingDispatchGroup>,
  flushGroup: (key: string) => void,
  source: SourceCode,
): string | null {
  if (stmt.type !== "IfStatement" || stmt.alternate !== null) return null;
  const pureTag = matchDispatchTag(stmt.test, source);
  const matched = extractBranchPresences(stmt, source);
  if (matched !== null) {
    return registerMatchedSiblingBranch(stmt, matched, pureTag, activeGroups, flushGroup);
  }
  return advanceUnmatchedPureExit(stmt, pureTag, activeGroups);
}

function registerMatchedSiblingBranch(
  stmt: ESTree.IfStatement,
  matched: NonNullable<ReturnType<typeof extractBranchPresences>>,
  pureTag: DispatchTagTest | null,
  activeGroups: Map<string, SiblingDispatchGroup>,
  flushGroup: (key: string) => void,
): string | null {
  const isPureExit =
    pureTag !== null &&
    !mutatesOrShadowsRoot(stmt.test, matched.subject.root) &&
    unconditionallyExits(stmt.consequent);
  if (pureTag !== null && !pureTag.equal && !isPureExit) return null;
  const key = `${matched.subject.key}::${matched.tagField}::${String(matched.booleanTag)}`;
  const existing = activeGroups.get(key);
  if (existing === undefined) {
    activeGroups.set(key, createSiblingGroup(stmt, matched, pureTag, isPureExit));
  } else {
    updateSiblingGroup(existing, matched, pureTag, isPureExit);
  }
  if (mutatesOrShadowsRoot(stmt.consequent, matched.subject.root)) flushGroup(key);
  return key;
}

function createSiblingGroup(
  stmt: ESTree.IfStatement,
  matched: NonNullable<ReturnType<typeof extractBranchPresences>>,
  pureTag: DispatchTagTest | null,
  isPureExit: boolean,
): SiblingDispatchGroup {
  const comp = pureTag !== null ? complementOfTag(pureTag) : { key: "else", label: "else" };
  return {
    head: stmt,
    subjectKey: matched.subject.key,
    subjectLabel: matched.subject.label,
    subjectNode: matched.subject.expr,
    tagField: matched.tagField,
    tagNode: matched.tagNode,
    root: matched.subject.root,
    booleanTag: matched.booleanTag,
    allPureExits: isPureExit,
    hasNegatedEqualityGuard: pureTag !== null && !pureTag.booleanTag && !pureTag.equal,
    complementKey: comp.key,
    complementLabel: comp.label,
    seenTagKeys: new Set(pureTag !== null ? [pureTag.literalKey] : []),
    coveredNodes: [...matched.coveredNodes],
    branches: [...matched.branches],
  };
}

function advanceUnmatchedPureExit(
  stmt: ESTree.IfStatement,
  pureTag: DispatchTagTest | null,
  activeGroups: Map<string, SiblingDispatchGroup>,
): string | null {
  if (
    pureTag === null ||
    !pureTag.equal ||
    mutatesOrShadowsRoot(stmt.test, pureTag.subject.root) ||
    !unconditionallyExits(stmt.consequent)
  ) {
    return null;
  }
  const key = `${pureTag.subject.key}::${pureTag.tagField}::${String(pureTag.booleanTag)}`;
  const existing = activeGroups.get(key);
  if (existing === undefined) return null;
  advancePureExitGroup(existing, pureTag);
  return key;
}

function updateSiblingGroup(
  group: SiblingDispatchGroup,
  matched: NonNullable<ReturnType<typeof extractBranchPresences>>,
  pureTag: DispatchTagTest | null,
  isPureExit: boolean,
): void {
  if (pureTag !== null && !pureTag.equal) {
    group.allPureExits = false;
    return;
  }
  group.branches.push(...matched.branches);
  group.coveredNodes.push(...matched.coveredNodes);
  if (!isPureExit || pureTag === null) {
    group.allPureExits = false;
    return;
  }
  advancePureExitGroup(group, pureTag);
}

function advancePureExitGroup(group: SiblingDispatchGroup, pureTag: DispatchTagTest): void {
  group.seenTagKeys.add(pureTag.literalKey);
  if (group.booleanTag && group.seenTagKeys.size >= 2) {
    group.allPureExits = false;
  } else if (!group.booleanTag) {
    group.complementKey = "else";
    group.complementLabel = "else";
  }
}

function collectContinuationStatementChecks(
  stmt: ESTree.Statement,
  group: SiblingDispatchGroup,
  source: SourceCode,
): void {
  const presences: PresenceTest[] = [];
  if (stmt.type === "IfStatement" && !mutatesOrShadowsRoot(stmt.test, group.root)) {
    const presence = parsePresenceTest(stmt.test, group.subjectKey, group.tagField, source);
    const skipForEarlyExitThrow =
      stmt.alternate === null && throwsBuiltinError(stmt.consequent) && !group.booleanTag && group.hasNegatedEqualityGuard;
    if (
      presence !== null &&
      !skipForEarlyExitThrow &&
      (presence.present || stmt.alternate !== null || unconditionallyExits(stmt.consequent))
    ) {
      presences.push(presence);
    }
  }
  scanStatementForNullishUnwraps(stmt, {
    subjectKey: group.subjectKey,
    tagField: group.tagField,
    root: group.root,
    names: new Set([group.root]),
    source,
    record: (presence) => {
      presences.push(presence);
    },
    coveredNodes: group.coveredNodes,
  });
  for (const presence of presences) {
    group.branches.push({
      subjectNode: group.subjectNode,
      tagNode: group.tagNode,
      literalKey: group.complementKey,
      literalLabel: group.complementLabel,
      field: presence.field,
      fieldNode: presence.fieldNode,
      explicitNullish: presence.explicitNullish,
    });
  }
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
    for (const presence of collectBranchPayloadChecks(stmts, disc.subject.key, disc.field, disc.subject.root, source)
      .presences) {
      dispatchBranches.push(toDispatchBranch(tag, presence));
    }
  }
  if (hasDistinctTagPayloads(dispatchBranches)) {
    candidates.push({
      kind: "dispatch",
      reportNode: node,
      dispatchKey: `${disc.subject.key}::${disc.field}`,
      subjectLabel: disc.subject.label,
      tagField: disc.field,
      booleanTag: false,
      coveredNodes: [],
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
): {
  readonly subject: SubjectPath;
  readonly tagField: string;
  readonly tagNode: ESTree.Expression;
  readonly booleanTag: boolean;
  readonly coveredNodes: readonly Node[];
  readonly branches: readonly DispatchBranch[];
} | null {
  const test = unwrapExpression(ifStmt.test);
  const inline = extractConjunctionBranchPresences(test, source);
  if (inline !== null) return { ...inline, coveredNodes: [] };
  const tag = matchDispatchTag(test, source);
  if (tag === null) return null;
  const stmts = ifStmt.consequent.type === "BlockStatement" ? ifStmt.consequent.body : [ifStmt.consequent];
  const { presences, coveredNodes } = collectBranchPayloadChecks(
    stmts,
    tag.subject.key,
    tag.tagField,
    tag.subject.root,
    source,
  );
  return presences.length === 0
    ? null
    : {
        subject: tag.subject,
        tagField: tag.tagField,
        tagNode: tag.tagNode,
        booleanTag: tag.booleanTag,
        coveredNodes,
        branches: presences.map((presence) => toDispatchBranch(tag, presence)),
      };
}

interface UnwrapScanContext {
  readonly subjectKey: string;
  readonly tagField: string;
  readonly root: string;
  readonly names: ReadonlySet<string>;
  readonly source: SourceCode;
  readonly record: (presence: PresenceTest) => void;
  readonly coveredNodes: Node[];
}

interface BranchPayloadScan {
  readonly presences: readonly PresenceTest[];
  readonly coveredNodes: readonly Node[];
}

function collectBranchPayloadChecks(
  statements: readonly ESTree.Statement[],
  subjectKey: string,
  tagField: string,
  root: string,
  source: SourceCode,
): BranchPayloadScan {
  const found: PresenceTest[] = [];
  const coveredNodes: Node[] = [];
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
    coveredNodes,
  });
  return { presences: found, coveredNodes };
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
  ctx.coveredNodes.push(stmt);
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
  if (node.type === "IfStatement" || node.type === "SwitchStatement") {
    ctx.coveredNodes.push(node);
  }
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
  if (node.type === "ConditionalExpression") {
    if (mutatesOrShadowsRoot(node.test, ctx.root)) return null;
    const presence = parsePresenceTest(node.test, ctx.subjectKey, ctx.tagField, ctx.source);
    return presence !== null && presence.explicitNullish ? presence : null;
  }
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
): {
  readonly subject: SubjectPath;
  readonly tagField: string;
  readonly tagNode: ESTree.Expression;
  readonly booleanTag: boolean;
  readonly branches: readonly DispatchBranch[];
} | null {
  if (test.type !== "LogicalExpression" || test.operator !== "&&") return null;
  const [first, ...rest] = flattenLogical(test, "&&");
  const tag = first !== undefined ? matchDispatchTag(first, source) : null;
  if (tag === null || !tag.equal) return null;
  const branches: DispatchBranch[] = [];
  for (const part of rest) {
    const presence = parsePresenceTest(part, tag.subject.key, tag.tagField, source);
    if (presence !== null && presence.present) {
      branches.push(toDispatchBranch(tag, presence));
    }
  }
  return branches.length === 0
    ? null
    : {
        subject: tag.subject,
        tagField: tag.tagField,
        tagNode: tag.tagNode,
        booleanTag: tag.booleanTag,
        branches,
      };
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
      if (mutatesOrShadowsRoot(stmt.test, root)) return null;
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

function matchDispatchTag(node: Node, source: SourceCode): DispatchTagTest | null {
  const expr = unwrapExpression(node);
  const literal = matchTagComparison(expr, source);
  if (literal !== null) {
    return {
      ...literal,
      literalKey: literal.equal ? literal.literalKey : `!${literal.literalKey}`,
      booleanTag: false,
    };
  }
  if (expr.type === "BinaryExpression") return matchBooleanComparisonTag(expr, source);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return toBooleanDispatchTag(readMemberOf(expr.argument, source), false);
  }
  return toBooleanDispatchTag(readMemberOf(expr, source), true);
}

function matchBooleanComparisonTag(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  source: SourceCode,
): DispatchTagTest | null {
  if (expr.operator !== "===" && expr.operator !== "!==") return null;
  const equal = expr.operator === "===";
  for (const [side, other] of [[expr.left, expr.right], [expr.right, expr.left]] as const) {
    const otherExpr = unwrapExpression(other);
    if (otherExpr.type !== "Literal" || typeof otherExpr.value !== "boolean") continue;
    const tag = toBooleanDispatchTag(readMemberOf(side, source), equal ? otherExpr.value : !otherExpr.value);
    if (tag !== null) return tag;
  }
  return null;
}

function toBooleanDispatchTag(
  member: ReturnType<typeof readMemberOf>,
  truthy: boolean,
): DispatchTagTest | null {
  if (member === null) return null;
  return {
    subject: member.subject,
    tagField: member.field,
    tagNode: member.expr,
    literalKey: truthy ? "b:true" : "b:false",
    literalLabel: truthy ? "true" : "false",
    equal: true,
    booleanTag: true,
  };
}

function complementOfTag(tag: DispatchTagTest): { readonly key: string; readonly label: string } {
  if (tag.booleanTag) {
    return tag.literalKey === "b:true" ? { key: "b:false", label: "false" } : { key: "b:true", label: "true" };
  }
  if (!tag.equal) {
    return { key: tag.literalKey.slice(1), label: tag.literalLabel };
  }
  return { key: "else", label: "else" };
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
    !(candidate.booleanTag ? isStrictBooleanTagType(tagType, native) : isFiniteLiteralTagType(tagType, native))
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
    const keys = finiteTagLiteralKeys(tagPropType, native, { allowBoolean: true });
    if (keys === null || keys.length === 0) return false;
    for (const key of keys) {
      if (seenKeys.has(key)) return false;
      seenKeys.add(key);
    }
  }
  return seenKeys.size >= MIN_TAG_MEMBERS;
}

function finiteTagLiteralKeys(
  type: Type,
  native: NativeTypes,
  options: { readonly allowBoolean: boolean },
): readonly string[] | null {
  const flags = native.sync.TypeFlags;
  const nullishMask = flags.Null | flags.Undefined;
  const members = unionMembers(type);
  if (members.some((member) => (member.flags & nullishMask) !== 0)) return null;
  const keys: string[] = [];
  for (const member of members) {
    if (member.isStringLiteralType()) keys.push(`s:${member.value}`);
    else if (member.isNumberLiteralType()) keys.push(`n:${String(member.value)}`);
    else if (member.isBigIntLiteralType()) keys.push(`bi:${String(member.value)}`);
    else if (options.allowBoolean) {
      const boolKey = booleanLiteralTypeKey(member, native);
      if (boolKey === null) return null;
      keys.push(boolKey);
    } else return null;
  }
  return keys;
}

function booleanLiteralTypeKey(member: Type, native: NativeTypes): "b:false" | "b:true" | null {
  if ((member.flags & native.sync.TypeFlags.BooleanLiteral) === 0) return null;
  const text = native.checker.typeToString(member);
  if (text === "true") return "b:true";
  if (text === "false") return "b:false";
  return null;
}

function isStrictBooleanTagType(type: Type, native: NativeTypes): boolean {
  const flags = native.sync.TypeFlags;
  const nullishMask = flags.Null | flags.Undefined;
  const members = unionMembers(type);
  if (members.length === 0 || members.some((member) => (member.flags & nullishMask) !== 0)) return false;
  const [only, extra] = members;
  if (only !== undefined && extra === undefined && (only.flags & flags.Boolean) !== 0) return true;
  let hasTrue = false;
  let hasFalse = false;
  for (const member of members) {
    const key = booleanLiteralTypeKey(member, native);
    if (key === null) return false;
    if (key === "b:true") hasTrue = true;
    else hasFalse = true;
  }
  return hasTrue && hasFalse;
}

function isFiniteLiteralTagType(type: Type, native: NativeTypes): boolean {
  const keys = finiteTagLiteralKeys(type, native, { allowBoolean: false });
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
