/** @fileoverview _growing-array-cap — whether a loop-grown array stays bounded by length caps or finite-domain deduplication. */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { forEachAstChild, isWrittenOrDeleted, outerExpression, parentOf, unwrapChain } from "../utils/ast.js";
import {
  enclosingFunction,
  stableConstInitializer,
  stableValueBinding,
  writtenMember,
} from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { LOOP_TYPES } from "../utils/syntax-kinds.js";

export const MUTATING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "copyWithin", "fill", "pop", "push", "reverse", "shift", "sort", "splice", "unshift",
]);

export interface IterationShape {
  readonly node: Node;
  readonly body: Node;
  readonly isLoopStatement: boolean;
}

export interface DedupLookupShape {
  readonly receiver: Node;
  readonly method: string;
  readonly predicateKeys: readonly Node[] | null;
  readonly predicateParamKey: Node | null;
  readonly predicateParam: ESTree.ArrowFunctionExpression["params"][number] | null;
}

export interface DedupKeyInfo {
  readonly keyNodes: readonly Node[];
  readonly limit: number;
}

export interface GrowingCapContext {
  readonly sourceCode: Readonly<SourceCode>;
  readonly limit: number;
  readonly staticNumericRange: (node: Node) => { readonly min: number; readonly max: number } | null;
  readonly staticArrayLength: (node: Node) => number | null;
  readonly enclosingIteration: (node: Node) => IterationShape | null;
  readonly alwaysExitsLoop: (stmt: Node) => boolean;
  readonly mayContinueLoop: (node: Node) => boolean;
}

interface LengthGuard {
  readonly cap: number;
  readonly guardNode: Node;
}

interface PushScan {
  readonly calls: readonly ESTree.CallExpression[];
  readonly hasOptional: boolean;
}

// Whether an early-exit guard (`if (arr.length >= K) break`), inline guard (`arr.length < K && ...`),
// or loop-header cap (`while (arr.length < K)`) keeps a growing array within `ctx.limit`.
export function hasSmallLengthCap(
  iteration: IterationShape,
  outermostIteration: IterationShape,
  call: Node,
  receiver: Node,
  ctx: GrowingCapContext,
): boolean {
  const receiverName = ctx.sourceCode.getText(receiver);
  return (
    hasStatementLengthExitCap(iteration, outermostIteration, call, receiverName, ctx) ||
    hasInlineSmallLengthCap(iteration, outermostIteration, call, receiverName, ctx)
  );
}

// Whether every `receiver.push(...)` in `outermostIteration` deduplicates a fresh local array on a pure stable key,
// returning the key nodes whose finite literal union type would bound the array length.
export function finiteDomainDedupKey(
  outermostIteration: IterationShape,
  call: ESTree.CallExpression,
  lookup: DedupLookupShape,
  ctx: GrowingCapContext,
): DedupKeyInfo | null {
  const { sourceCode } = ctx;
  const receiver = unwrapChain(lookup.receiver);
  const initLen = freshLocalArrayInitLength(receiver, outermostIteration, ctx);
  if (initLen === null) return null;

  const { calls: pushCalls, hasOptional } = collectPushCalls(
    outermostIteration.body,
    sourceCode.getText(receiver),
    sourceCode,
  );
  const comparedKeyNode = lookup.predicateKeys?.[0] ?? call.arguments[0];
  const keyPropPath = lookup.predicateKeys !== null ? extractParamKeyPropPath(lookup) : null;
  if (
    hasOptional ||
    pushCalls.length === 0 ||
    comparedKeyNode === undefined ||
    comparedKeyNode.type === "SpreadElement" ||
    (lookup.predicateKeys !== null && keyPropPath === null)
  ) {
    return null;
  }

  const limit = Math.floor((ctx.limit - initLen) / pushCalls.length);
  if (limit < 1) return null;

  const resultVar = lookupResultVariable(call, sourceCode);
  const isObjectElement = keyPropPath !== null && keyPropPath.length > 0;
  for (const pushCall of pushCalls) {
    const [pushedArg, extraArg] = pushCall.arguments;
    if (
      pushedArg === undefined ||
      extraArg !== undefined ||
      pushedArg.type === "SpreadElement" ||
      !isDedupGuardedPush(pushCall, call, resultVar, lookup.method, isObjectElement, outermostIteration.body, ctx) ||
      !pushedArgMatchesComparedKey(pushedArg, comparedKeyNode, keyPropPath, outermostIteration.body, sourceCode)
    ) {
      return null;
    }
  }

  const keyNodes = lookup.predicateParamKey !== null ? [lookup.predicateParamKey, comparedKeyNode] : [comparedKeyNode];
  return { keyNodes, limit };
}

function hasStatementLengthExitCap(
  iteration: IterationShape,
  outermostIteration: IterationShape,
  call: Node,
  receiverName: string,
  ctx: GrowingCapContext,
): boolean {
  if (!iteration.isLoopStatement || iteration.body.type !== "BlockStatement") return false;
  const statements = iteration.body.body;
  const lookupIndex = statements.findIndex((stmt) => isInside(call, stmt));
  if (lookupIndex === -1) return false;
  for (let index = 0; index < statements.length; index += 1) {
    const stmt = statements[index];
    if (stmt === undefined || !isSmallLengthExitGuard(stmt, receiverName, ctx)) continue;
    if (
      index < lookupIndex ||
      (index > lookupIndex &&
        iteration.node === outermostIteration.node &&
        !statements.slice(lookupIndex, index).some((step) => ctx.mayContinueLoop(step)))
    ) {
      return true;
    }
  }
  return false;
}

function hasInlineSmallLengthCap(
  iteration: IterationShape,
  outermostIteration: IterationShape,
  call: Node,
  receiverName: string,
  ctx: GrowingCapContext,
): boolean {
  if (smallLengthGuard(call, iteration, receiverName, ctx) === null) return false;
  const { calls: pushCalls, hasOptional } = collectPushCalls(outermostIteration.body, receiverName, ctx.sourceCode);
  if (hasOptional || pushCalls.length === 0) return false;
  const guardTotals = new Map<Node, { readonly cap: number; args: number }>();
  for (const pushCall of pushCalls) {
    if (pushCall.arguments.length === 0 || pushCall.arguments.some((arg) => arg.type === "SpreadElement")) {
      return false;
    }
    const pushLoop = ctx.enclosingIteration(pushCall);
    if (pushLoop === null || !isInside(pushLoop.node, outermostIteration.node)) return false;
    const guard = smallLengthGuard(pushCall, pushLoop, receiverName, ctx);
    if (guard === null) return false;
    const bucket = guardTotals.get(guard.guardNode) ?? { cap: guard.cap, args: 0 };
    bucket.args += pushCall.arguments.length;
    if (bucket.cap + bucket.args > ctx.limit) return false;
    guardTotals.set(guard.guardNode, bucket);
  }
  return true;
}

function smallLengthGuard(
  node: Node,
  iteration: IterationShape,
  receiverName: string,
  ctx: GrowingCapContext,
): LengthGuard | null {
  return (
    inlineSmallLengthGuard(node, iteration.body, receiverName, ctx) ??
    loopHeaderSmallLengthGuard(iteration.node, receiverName, ctx)
  );
}

// Innermost enclosing `&&` (left-hand guard), `if`, or `?:` length guard protecting `node` inside `stopAt`.
function inlineSmallLengthGuard(
  node: Node,
  stopAt: Node,
  receiverName: string,
  ctx: GrowingCapContext,
): LengthGuard | null {
  for (
    let current = node, parent = parentOf(node);
    parent !== null && current !== stopAt;
    current = parent, parent = parentOf(parent)
  ) {
    if (isFunctionOrLoop(parent)) break;
    let guardExpr: Node | null = null;
    if (parent.type === "LogicalExpression" && parent.operator === "&&" && parent.right === current) {
      guardExpr = parent.left;
    } else if (
      (parent.type === "IfStatement" || parent.type === "ConditionalExpression") &&
      parent.consequent === current
    ) {
      guardExpr = parent.test;
    }
    if (guardExpr !== null) {
      const cap = minSmallLengthContinueCap(splitLogical(guardExpr, "&&"), receiverName, ctx);
      if (cap !== null) return { cap, guardNode: parent };
    }
  }
  return null;
}

function loopHeaderSmallLengthGuard(
  loop: Node,
  receiverName: string,
  ctx: GrowingCapContext,
): LengthGuard | null {
  if ((loop.type !== "WhileStatement" && loop.type !== "ForStatement") || loop.test === null) return null;
  const cap = minSmallLengthContinueCap(splitLogical(loop.test, "&&"), receiverName, ctx);
  return cap === null ? null : { cap, guardNode: loop };
}

function minSmallLengthContinueCap(
  conditions: readonly Node[],
  receiverName: string,
  ctx: GrowingCapContext,
): number | null {
  let best: number | null = null;
  for (const cond of conditions) {
    const cap = smallLengthContinueCap(cond, receiverName, ctx);
    if (cap !== null) best = best === null ? cap : Math.min(best, cap);
  }
  return best;
}

function smallLengthContinueCap(expr: Node, receiverName: string, ctx: GrowingCapContext): number | null {
  const test = unwrapChain(expr);
  if (test.type !== "BinaryExpression") return null;
  if (isReceiverLength(test.left, receiverName, ctx.sourceCode)) {
    return smallContinueCapBound(test.right, test.operator, "<", "<=", ctx);
  }
  if (isReceiverLength(test.right, receiverName, ctx.sourceCode)) {
    return smallContinueCapBound(test.left, test.operator, ">", ">=", ctx);
  }
  return null;
}

function smallContinueCapBound(
  node: Node,
  operator: string,
  strictOp: string,
  inclusiveOp: string,
  ctx: GrowingCapContext,
): number | null {
  if (operator !== strictOp && operator !== inclusiveOp) return null;
  const bound = ctx.staticNumericRange(node);
  if (bound === null || bound.min < 0) return null;
  const maxBeforePush = operator === strictOp ? bound.max - 1 : bound.max;
  return maxBeforePush >= 0 && maxBeforePush + 1 <= ctx.limit ? maxBeforePush : null;
}

function isSmallLengthExitGuard(stmt: ESTree.Statement, receiverName: string, ctx: GrowingCapContext): boolean {
  if (stmt.type !== "IfStatement" || stmt.alternate !== null || !ctx.alwaysExitsLoop(stmt.consequent)) return false;
  const test = unwrapChain(stmt.test);
  if (test.type !== "BinaryExpression") return false;
  if (isReceiverLength(test.left, receiverName, ctx.sourceCode)) {
    return isSmallUpperBound(test.right, test.operator, ">=", ">", ctx);
  }
  if (isReceiverLength(test.right, receiverName, ctx.sourceCode)) {
    return isSmallUpperBound(test.left, test.operator, "<=", "<", ctx);
  }
  return false;
}

function isSmallUpperBound(
  node: Node,
  operator: string,
  inclusive: string,
  exclusive: string,
  ctx: GrowingCapContext,
): boolean {
  if (operator !== inclusive && operator !== exclusive) return false;
  const bound = ctx.staticNumericRange(node);
  if (bound === null || bound.min < 0) return false;
  const maxLength = operator === exclusive ? bound.max + 1 : bound.max;
  return maxLength <= ctx.limit;
}

function isReceiverLength(node: Node, receiverName: string, sourceCode: Readonly<SourceCode>): boolean {
  const member = unwrapChain(node);
  return (
    member.type === "MemberExpression" &&
    !member.optional &&
    getPropertyName(member) === "length" &&
    sourceCode.getText(unwrapChain(member.object)) === receiverName
  );
}

function collectPushCalls(container: Node, receiverName: string, sourceCode: Readonly<SourceCode>): PushScan {
  const calls: ESTree.CallExpression[] = [];
  let hasOptional = false;
  const visit = (node: Node): boolean => {
    if (node.type === "CallExpression") {
      const callee = unwrapChain(node.callee);
      if (
        callee.type === "MemberExpression" &&
        getPropertyName(callee) === "push" &&
        sourceCode.getText(unwrapChain(callee.object)) === receiverName
      ) {
        if (node.optional || callee.optional) hasOptional = true;
        calls.push(node);
      }
    }
    return forEachAstChild(node, sourceCode.visitorKeys, visit);
  };
  visit(container);
  return { calls, hasOptional };
}

function freshLocalArrayInitLength(
  receiver: Node,
  outermostIteration: IterationShape,
  ctx: GrowingCapContext,
): number | null {
  const target = resolveFreshLocalArrayTarget(receiver, ctx.sourceCode);
  if (target === null) return null;
  const initLen = ctx.staticArrayLength(target.initValue);
  if (initLen === null || initLen >= ctx.limit) return null;
  const ownerFn = enclosingFunction(outermostIteration.node);
  const unsafeReference = target.local.variable.references.some((ref) => {
    if (ref.identifier === target.local.declaration.id) return false;
    return isInside(ref.identifier, outermostIteration.body)
      ? isUnsafeInLoopArrayRef(ref.identifier, target.propName, outermostIteration, ctx)
      : isUnsafeOutsideLoopArrayRef(ref.identifier, ref.isWrite(), target.propName, outermostIteration, ownerFn);
  });
  return unsafeReference ? null : initLen;
}

function resolveFreshLocalArrayTarget(
  receiver: Node,
  sourceCode: Readonly<SourceCode>,
): { readonly local: NonNullable<ReturnType<typeof stableConstInitializer>>; readonly initValue: Node; readonly propName: string | null } | null {
  if (receiver.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, receiver);
    return local === null || unwrapChain(local.value).type !== "ArrayExpression"
      ? null
      : { local, initValue: local.value, propName: null };
  }
  if (receiver.type !== "MemberExpression" || receiver.computed || receiver.optional) return null;
  const obj = unwrapChain(receiver.object);
  const propName = getPropertyName(receiver);
  if (obj.type !== "Identifier" || propName === null) return null;
  const local = stableConstInitializer(sourceCode, obj);
  const propInit = local === null ? null : findObjectLiteralPathValue(local.value, [propName]);
  return local === null || propInit === null || unwrapChain(propInit).type !== "ArrayExpression"
    ? null
    : { local, initValue: propInit, propName };
}

function isUnsafeInLoopArrayRef(
  id: Identifier,
  propName: string | null,
  outermostIteration: IterationShape,
  ctx: GrowingCapContext,
): boolean {
  const outer = outerExpression(id);
  const parent = parentOf(outer);
  if (!(parent?.type === "MemberExpression" && parent.object === outer)) return true;
  const refIter = ctx.enclosingIteration(id);
  if (refIter === null || !isInside(refIter.node, outermostIteration.node)) return true;
  if (propName === null) return false;
  if (parent.computed) return true;
  if (getPropertyName(parent) !== propName) return false;
  const outerProp = outerExpression(parent);
  const grandParent = parentOf(outerProp);
  return !(grandParent?.type === "MemberExpression" && grandParent.object === outerProp);
}

function isUnsafeOutsideLoopArrayRef(
  id: Identifier,
  isWrite: boolean,
  propName: string | null,
  outermostIteration: IterationShape,
  ownerFn: Node | null,
): boolean {
  if (isWrite || id.range[0] < outermostIteration.node.range[0] || enclosingFunction(id) !== ownerFn) return true;
  const outer = outerExpression(id);
  if (propName === null) return isMutatingArrayUsage(outer);
  const parent = parentOf(outer);
  if (parent?.type === "MemberExpression" && parent.object === outer) {
    if (parent.computed) return true;
    if (getPropertyName(parent) !== propName) return false;
    return isWrittenOrDeleted(parent) || isMutatingArrayUsage(outerExpression(parent));
  }
  return parent?.type === "CallExpression" || parent?.type === "NewExpression";
}

function isMutatingArrayUsage(outer: Node): boolean {
  const parent = parentOf(outer);
  if (parent?.type === "MemberExpression" && parent.object === outer) {
    const method = getPropertyName(parent);
    return isWrittenOrDeleted(parent) || (method !== null && MUTATING_ARRAY_METHODS.has(method));
  }
  return parent?.type === "CallExpression" || parent?.type === "NewExpression";
}

function lookupResultVariable(call: ESTree.CallExpression, sourceCode: Readonly<SourceCode>): TsVariable | null {
  const outer = outerExpression(call);
  const decl = parentOf(outer);
  if (decl?.type !== "VariableDeclarator" || decl.init !== outer || decl.id.type !== "Identifier") return null;
  const declList = parentOf(decl);
  if (declList?.type !== "VariableDeclaration" || declList.kind !== "const") return null;
  const variable = findVariable(sourceCode.getScope(decl.id), decl.id.name);
  return variable !== null && stableValueBinding(variable) ? variable : null;
}

function extractParamKeyPropPath(lookup: DedupLookupShape): readonly string[] | null {
  if (lookup.predicateParamKey === null || lookup.predicateParam === null) return null;
  const segments: string[] = [];
  let current = unwrapChain(lookup.predicateParamKey);
  while (current.type === "MemberExpression") {
    const prop = getPropertyName(current);
    if (prop === null) return null;
    segments.unshift(prop);
    current = unwrapChain(current.object);
  }
  if (current.type !== "Identifier") return null;
  if (lookup.predicateParam.type === "Identifier") {
    return current.name === lookup.predicateParam.name ? segments : null;
  }
  if (lookup.predicateParam.type === "ObjectPattern") {
    const prefix = findObjectPatternPath(lookup.predicateParam, current.name);
    return prefix === null ? null : [...prefix, ...segments];
  }
  return null;
}

function findObjectPatternPath(pattern: ESTree.ObjectPattern, targetName: string): readonly string[] | null {
  for (const prop of pattern.properties) {
    if (prop.type === "RestElement") continue;
    const propName = getPropertyName(prop);
    if (propName === null) continue;
    if (prop.value.type === "Identifier" && prop.value.name === targetName) return [propName];
    if (prop.value.type === "ObjectPattern") {
      const nested = findObjectPatternPath(prop.value, targetName);
      if (nested !== null) return [propName, ...nested];
    }
  }
  return null;
}

function pushedArgMatchesComparedKey(
  pushedArg: Node,
  comparedKey: Node,
  keyPropPath: readonly string[] | null,
  loopBody: Node,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const pushed = unwrapChain(pushedArg);
  const compared = unwrapChain(comparedKey);
  if (!isPureStableKeyExpr(compared, loopBody, sourceCode)) return false;
  const comparedText = sourceCode.getText(compared);
  if (keyPropPath === null || keyPropPath.length === 0) {
    return isPureStableKeyExpr(pushed, loopBody, sourceCode) && sourceCode.getText(pushed) === comparedText;
  }
  const literalPropValue = findObjectLiteralPathValue(pushed, keyPropPath);
  if (literalPropValue !== null && sourceCode.getText(unwrapChain(literalPropValue)) === comparedText) {
    return true;
  }
  const base = peelMemberPath(compared, keyPropPath);
  return base !== null && sourceCode.getText(base) === sourceCode.getText(pushed);
}

// Pure stable key expression: literal or static member chain rooted at an unreassigned, unwritten binding.
function isPureStableKeyExpr(node: Node, loopBody: Node, sourceCode: Readonly<SourceCode>): boolean {
  let current = unwrapChain(node);
  if (current.type === "Literal" || (current.type === "TemplateLiteral" && current.expressions.length === 0)) {
    return true;
  }
  while (current.type === "MemberExpression") {
    if (current.computed && staticString(current.property) === null) return false;
    current = unwrapChain(current.object);
  }
  if (current.type !== "Identifier") return false;
  const variable = findVariable(sourceCode.getScope(current), current.name);
  if (variable === null || !stableValueBinding(variable)) return false;
  return !variable.references.some((ref) => {
    if (!isInside(ref.identifier, loopBody)) return false;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    return parent?.type === "MemberExpression" && parent.object === outer && writtenMember(parent);
  });
}

function findObjectLiteralPathValue(node: Node, path: readonly string[]): Node | null {
  let current = unwrapChain(node);
  for (const segment of path) {
    if (current.type !== "ObjectExpression" || current.properties.some((prop) => prop.type === "SpreadElement")) {
      return null;
    }
    let found: Node | null = null;
    for (const prop of current.properties) {
      if (prop.type !== "SpreadElement" && prop.kind === "init" && getPropertyName(prop) === segment) {
        found = prop.value;
      }
    }
    if (found === null) return null;
    current = unwrapChain(found);
  }
  return current;
}

function peelMemberPath(node: Node, path: readonly string[]): Node | null {
  let current = unwrapChain(node);
  for (let i = path.length - 1; i >= 0; i -= 1) {
    if (current.type !== "MemberExpression" || getPropertyName(current) !== path[i]) return null;
    current = unwrapChain(current.object);
  }
  return current;
}

function isDedupGuardedPush(
  pushCall: ESTree.CallExpression,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  method: string,
  isObjectElement: boolean,
  stopAt: Node,
  ctx: GrowingCapContext,
): boolean {
  for (
    let current: Node = pushCall, parent = parentOf(pushCall);
    parent !== null && current !== stopAt;
    current = parent, parent = parentOf(parent)
  ) {
    if (isFunctionOrLoop(parent)) break;
    if (isParentDedupGuard(current, parent, call, resultVar, method, isObjectElement, ctx)) return true;
  }
  return false;
}

function isParentDedupGuard(
  current: Node,
  parent: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  method: string,
  isObjectElement: boolean,
  ctx: GrowingCapContext,
): boolean {
  if (parent.type === "LogicalExpression" && parent.operator === "&&" && parent.right === current) {
    return splitLogical(parent.left, "&&").some((c) =>
      isAbsenceCheckOf(c, call, resultVar, method, isObjectElement, ctx.sourceCode),
    );
  }
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
    if (parent.consequent === current) {
      return splitLogical(parent.test, "&&").some((c) =>
        isAbsenceCheckOf(c, call, resultVar, method, isObjectElement, ctx.sourceCode),
      );
    }
    if (parent.alternate === current) {
      return splitLogical(parent.test, "||").some((d) =>
        isPresenceCheckOf(d, call, resultVar, method, isObjectElement, ctx.sourceCode),
      );
    }
  }
  if (parent.type === "BlockStatement") {
    return hasPrecedingPresenceExit(parent.body, current, call, resultVar, method, isObjectElement, ctx);
  }
  return false;
}

function hasPrecedingPresenceExit(
  statements: readonly ESTree.Statement[],
  current: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  method: string,
  isObjectElement: boolean,
  ctx: GrowingCapContext,
): boolean {
  const idx = statements.indexOf(current as ESTree.Statement);
  for (let i = 0; i < idx; i += 1) {
    const stmt = statements[i];
    if (
      stmt?.type === "IfStatement" &&
      stmt.alternate === null &&
      alwaysExitsOrContinuesLoop(stmt.consequent, ctx) &&
      splitLogical(stmt.test, "||").some((d) =>
        isPresenceCheckOf(d, call, resultVar, method, isObjectElement, ctx.sourceCode),
      )
    ) {
      return true;
    }
  }
  return false;
}

function alwaysExitsOrContinuesLoop(stmt: Node, ctx: GrowingCapContext): boolean {
  if (stmt.type === "ContinueStatement" || ctx.alwaysExitsLoop(stmt)) return true;
  if (stmt.type === "BlockStatement") return stmt.body.some((child) => alwaysExitsOrContinuesLoop(child, ctx));
  return (
    stmt.type === "IfStatement" &&
    stmt.alternate !== null &&
    alwaysExitsOrContinuesLoop(stmt.consequent, ctx) &&
    alwaysExitsOrContinuesLoop(stmt.alternate, ctx)
  );
}

function isAbsenceCheckOf(
  expr: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  method: string,
  isObjectElement: boolean,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const value = unwrapChain(expr);
  if (method === "every") {
    return matchesLookupExpr(value, call, resultVar, sourceCode) || isBooleanComparison(value, call, resultVar, true, sourceCode);
  }
  if (method === "indexOf" || method === "findIndex") {
    return isIndexComparison(value, call, resultVar, true, sourceCode);
  }
  if (method === "find") {
    return (
      isNullishEquality(value, call, resultVar, "===", "==", sourceCode) ||
      (isObjectElement && value.type === "UnaryExpression" && value.operator === "!" && matchesLookupExpr(value.argument, call, resultVar, sourceCode))
    );
  }
  return (
    (value.type === "UnaryExpression" && value.operator === "!" && matchesLookupExpr(value.argument, call, resultVar, sourceCode)) ||
    isBooleanComparison(value, call, resultVar, false, sourceCode)
  );
}

function isPresenceCheckOf(
  expr: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  method: string,
  isObjectElement: boolean,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const value = unwrapChain(expr);
  if (method === "every") {
    return (
      (value.type === "UnaryExpression" && value.operator === "!" && matchesLookupExpr(value.argument, call, resultVar, sourceCode)) ||
      isBooleanComparison(value, call, resultVar, false, sourceCode)
    );
  }
  if (method === "indexOf" || method === "findIndex") {
    return isIndexComparison(value, call, resultVar, false, sourceCode);
  }
  if (method === "find") {
    return (
      isNullishEquality(value, call, resultVar, "!==", "!=", sourceCode) ||
      (isObjectElement && matchesLookupExpr(value, call, resultVar, sourceCode))
    );
  }
  return matchesLookupExpr(value, call, resultVar, sourceCode) || isBooleanComparison(value, call, resultVar, true, sourceCode);
}

function matchesLookupExpr(
  node: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const value = unwrapChain(node);
  if (value === call) return true;
  if (resultVar === null || value.type !== "Identifier") return false;
  return findVariable(sourceCode.getScope(value), value.name) === resultVar;
}

function isBooleanComparison(
  expr: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  expected: boolean,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (expr.type !== "BinaryExpression" || expr.operator !== "===") return false;
  const checkSide = (a: Node, b: Node): boolean => {
    const rhs = unwrapChain(b);
    return matchesLookupExpr(a, call, resultVar, sourceCode) && rhs.type === "Literal" && rhs.value === expected;
  };
  return checkSide(expr.left, expr.right) || checkSide(expr.right, expr.left);
}

function isNullishEquality(
  expr: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  strictOp: string,
  looseOp: string,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (expr.type !== "BinaryExpression" || (expr.operator !== strictOp && expr.operator !== looseOp)) return false;
  const isUndefinedOrNull = (node: Node): boolean => {
    const v = unwrapChain(node);
    if (v.type === "Literal" && v.value === null) return true;
    if (v.type !== "Identifier" || v.name !== "undefined") return false;
    const variable = findVariable(sourceCode.getScope(v), "undefined");
    return variable === null || variable.defs.length === 0;
  };
  return (
    (matchesLookupExpr(expr.left, call, resultVar, sourceCode) && isUndefinedOrNull(expr.right)) ||
    (matchesLookupExpr(expr.right, call, resultVar, sourceCode) && isUndefinedOrNull(expr.left))
  );
}

function isIndexComparison(
  expr: Node,
  call: ESTree.CallExpression,
  resultVar: TsVariable | null,
  absent: boolean,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (expr.type !== "BinaryExpression") return false;
  const isNegOne = (n: Node): boolean => {
    const v = unwrapChain(n);
    return v.type === "UnaryExpression" && v.operator === "-" && v.argument.type === "Literal" && v.argument.value === 1;
  };
  const isZero = (n: Node): boolean => {
    const v = unwrapChain(n);
    return v.type === "Literal" && v.value === 0;
  };
  const eqOp = absent ? "===" : "!==";
  const looseEqOp = absent ? "==" : "!=";
  if (expr.operator === eqOp || expr.operator === looseEqOp) {
    return (
      (matchesLookupExpr(expr.left, call, resultVar, sourceCode) && isNegOne(expr.right)) ||
      (matchesLookupExpr(expr.right, call, resultVar, sourceCode) && isNegOne(expr.left))
    );
  }
  const leftOp = absent ? "<" : ">=";
  const rightOp = absent ? ">" : "<=";
  return (
    (expr.operator === leftOp && matchesLookupExpr(expr.left, call, resultVar, sourceCode) && isZero(expr.right)) ||
    (expr.operator === rightOp && isZero(expr.left) && matchesLookupExpr(expr.right, call, resultVar, sourceCode))
  );
}

function splitLogical(expr: Node, operator: "&&" | "||"): readonly Node[] {
  const value = unwrapChain(expr);
  return value.type === "LogicalExpression" && value.operator === operator
    ? [...splitLogical(value.left, operator), ...splitLogical(value.right, operator)]
    : [value];
}

function isInside(child: Node, container: Node): boolean {
  return container.range[0] <= child.range[0] && child.range[1] <= container.range[1];
}

export function isFunctionOrLoop(node: Node): boolean {
  return (
    node.type === "ArrowFunctionExpression" ||
    node.type === "FunctionExpression" ||
    node.type === "FunctionDeclaration" ||
    LOOP_TYPES.has(node.type)
  );
}
