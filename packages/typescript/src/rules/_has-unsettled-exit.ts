/** @fileoverview _has-unsettled-exit — control-flow and null-body guard analysis for bound `fetch()` responses. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { contains, forEachAstChild, isFunction, isNullish, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { behindConstants } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, staticPropertyName, staticValue } from "../utils/static-string.js";

const NO_BODY_STATUSES: ReadonlySet<number> = new Set([101, 204, 205, 304]);
const NO_BODY_NAME = /no.?body|empty.?body/iu;
const F_NONE = 0;
const F_NORM = 1;
const F_RET = 2;
const F_THR = 4;
const F_BRK = 8;
const F_CONT = 16;

export type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export interface ResInfo {
  readonly declScope: Node;
  readonly resVars: Set<TsVariable>;
  readonly bodyVars: Set<TsVariable>;
  readonly statusVars: Set<TsVariable>;
  readonly bodyUsedVars: Set<TsVariable>;
  readonly settling: Set<Node>;
  readonly hasSettle: Set<Node>;
  readonly hasOverwrite: Set<Node>;
  readonly hasBindAncestors: Set<Node>;
}

export function hasUnsettledExit(bindStmt: ESTree.Statement, bindNode: Node, ownerFn: FnNode, info: ResInfo, source: SourceCode): boolean {
  if (info.settling.has(bindNode)) return false;
  if (bindStmt.type === "VariableDeclaration" && bindNode.type === "VariableDeclarator") {
    if (bindStmt.declarations.slice(bindStmt.declarations.indexOf(bindNode) + 1).some((d) => exprAlwaysSettles(d.init, info, source))) return false;
  }
  let flow = F_NORM;
  for (let cur: Node = bindStmt; cur !== ownerFn.body;) {
    if (flow === F_NONE) return false;
    const p = parentOf(cur);
    if (p === null) break;
    const step = stepOutward(p, cur, flow, info, source);
    if (step === "leaked") return true;
    flow = step.flow;
    cur = step.next;
  }
  return (flow & (F_NORM | F_RET | F_THR)) !== 0;
}

function stepOutward(
  p: Node, cur: Node, flow: number, info: ResInfo, source: SourceCode,
): "leaked" | { readonly flow: number; readonly next: Node } {
  if (p.type === "BlockStatement") {
    const next = (flow & F_NORM) !== 0 ? (flow & ~F_NORM) | analyzeList(p.body, p.body.indexOf(cur as ESTree.Statement) + 1, info, source) : flow;
    return { flow: next, next: p };
  }
  if (p.type === "TryStatement") {
    return p.finalizer === cur ? { flow, next: p } : { flow: finishTry(p, flow, p.block === cur, info, source), next: p };
  }
  if (p.type === "SwitchCase") return stepOutwardSwitch(p, cur, flow, info, source);
  if (p.type === "ForStatement" || p.type === "WhileStatement" || p.type === "DoWhileStatement" || p.type === "ForOfStatement" || p.type === "ForInStatement") {
    return stepOutwardLoop(p, flow, info, source);
  }
  return { flow, next: p };
}

function stepOutwardLoop(
  p: ESTree.ForStatement | ESTree.WhileStatement | ESTree.DoWhileStatement | ESTree.ForOfStatement | ESTree.ForInStatement,
  flow: number, info: ResInfo, source: SourceCode,
): "leaked" | { readonly flow: number; readonly next: Node } {
  if (contains(p, info.declScope)) {
    if ((flow & (F_NORM | F_CONT | F_BRK)) !== 0) return "leaked";
    return { flow: flow & (F_RET | F_THR), next: p };
  }
  let reenter = F_NONE;
  if ((flow & (F_NORM | F_CONT)) !== 0) {
    const reentryInfo: ResInfo = { ...info, hasOverwrite: new Set([...info.hasOverwrite, ...info.hasBindAncestors]) };
    reenter = analyzeStmt(p.body, reentryInfo, source);
    if ((reenter & (F_NORM | F_CONT)) !== 0) return "leaked";
  }
  const endless = isEndlessLoop(p);
  const canExitNorm = (flow & F_BRK) !== 0 || (reenter & F_BRK) !== 0 || (!endless && (flow & (F_NORM | F_CONT)) !== 0);
  return { flow: ((flow | reenter) & (F_RET | F_THR)) | (canExitNorm ? F_NORM : F_NONE), next: p };
}

function isEndlessLoop(stmt: ESTree.ForStatement | ESTree.WhileStatement | ESTree.DoWhileStatement | ESTree.ForOfStatement | ESTree.ForInStatement): boolean {
  return (stmt.type === "WhileStatement" && staticValue(stmt.test)?.value === true) ||
    (stmt.type === "DoWhileStatement" && staticValue(stmt.test)?.value === true) ||
    (stmt.type === "ForStatement" && (stmt.test === null || staticValue(stmt.test)?.value === true));
}

function stepOutwardSwitch(p: ESTree.SwitchCase, cur: Node, flow: number, info: ResInfo, source: SourceCode) {
  let next = (flow & F_NORM) !== 0 ? (flow & ~F_NORM) | analyzeList(p.consequent, p.consequent.indexOf(cur as ESTree.Statement) + 1, info, source) : flow;
  const sw = parentOf(p);
  if (sw?.type !== "SwitchStatement") return { flow: next, next: p };
  for (let i = sw.cases.indexOf(p) + 1; i < sw.cases.length && (next & F_NORM) !== 0; i++) {
    next = (next & ~F_NORM) | analyzeList(sw.cases[i]?.consequent ?? [], 0, info, source);
  }
  return { flow: (next & ~F_BRK) | ((next & F_BRK) !== 0 ? F_NORM : F_NONE), next: sw };
}

function analyzeList(stmts: readonly ESTree.Statement[], start: number, info: ResInfo, source: SourceCode): number {
  let flow = F_NORM;
  for (let i = start; i < stmts.length && (flow & F_NORM) !== 0; i++) {
    const s = stmts[i];
    if (s !== undefined) flow = (flow & ~F_NORM) | analyzeStmt(s, info, source);
  }
  return flow;
}

function analyzeStmt(stmt: ESTree.Statement, info: ResInfo, source: SourceCode): number {
  if (info.settling.has(stmt)) return F_NONE;
  switch (stmt.type) {
    case "BlockStatement": return analyzeList(stmt.body, 0, info, source);
    case "ReturnStatement": return exprAlwaysSettles(stmt.argument, info, source) ? F_NONE : F_RET;
    case "ThrowStatement": return exprAlwaysSettles(stmt.argument, info, source) ? F_NONE : F_THR;
    case "BreakStatement": return F_BRK;
    case "ContinueStatement": return F_CONT;
    case "ExpressionStatement": return exprAlwaysSettles(stmt.expression, info, source) ? F_NONE : info.hasOverwrite.has(stmt) ? F_RET : F_NORM;
    case "VariableDeclaration": return stmt.declarations.some((d) => exprAlwaysSettles(d.init, info, source)) ? F_NONE : info.hasOverwrite.has(stmt) ? F_RET : F_NORM;
    case "IfStatement": return analyzeIf(stmt, info, source);
    case "SwitchStatement": return analyzeSwitch(stmt, info, source);
    case "TryStatement": return finishTry(stmt, analyzeList(stmt.block.body, 0, info, source), true, info, source);
    case "ForStatement": case "WhileStatement": case "DoWhileStatement": case "ForOfStatement": case "ForInStatement":
      return analyzeLoop(stmt, info, source);
    case "LabeledStatement": return analyzeStmt(stmt.body, info, source);
    default: return F_NORM;
  }
}

function analyzeIf(stmt: ESTree.IfStatement, info: ResInfo, source: SourceCode): number {
  if (exprAlwaysSettles(stmt.test, info, source)) return F_NONE;
  const cons = isNoBodyGuard(stmt.test, true, info, source) ? F_NONE : analyzeStmt(stmt.consequent, info, source);
  const alt = isNoBodyGuard(stmt.test, false, info, source) ? F_NONE : stmt.alternate === null ? F_NORM : analyzeStmt(stmt.alternate, info, source);
  return cons | alt;
}

function analyzeSwitch(stmt: ESTree.SwitchStatement, info: ResInfo, source: SourceCode): number {
  if (exprAlwaysSettles(stmt.discriminant, info, source)) return F_NONE;
  const onStatus = isResProp(stmt.discriminant, "status", info.statusVars, info, source);
  let hasDefault = false, fall = 0, combined = F_NONE;
  for (const branch of stmt.cases) {
    if (branch.test === null) hasDefault = true;
    if (fall === 0 && onStatus && branch.test !== null && isNoBodyStatus(branch.test, source)) continue;
    const step = analyzeList(branch.consequent, 0, info, source);
    combined |= (step & (F_RET | F_THR | F_CONT)) | ((step & F_BRK) !== 0 ? F_NORM : F_NONE);
    fall = step & F_NORM;
  }
  return combined | fall | (hasDefault ? F_NONE : F_NORM);
}

function finishTry(stmt: ESTree.TryStatement, initial: number, runCatch: boolean, info: ResInfo, source: SourceCode): number {
  let flow = initial;
  if (runCatch && stmt.handler !== null && (flow & F_THR) !== 0) flow = (flow & ~F_THR) | analyzeList(stmt.handler.body.body, 0, info, source);
  if (stmt.finalizer !== null) {
    if (info.hasSettle.has(stmt.finalizer)) return F_NONE;
    if ((flow & F_NORM) !== 0) flow = (flow & ~F_NORM) | analyzeList(stmt.finalizer.body, 0, info, source);
  }
  return flow;
}

function analyzeLoop(
  stmt: ESTree.ForStatement | ESTree.WhileStatement | ESTree.DoWhileStatement | ESTree.ForOfStatement | ESTree.ForInStatement,
  info: ResInfo, source: SourceCode,
): number {
  if (stmt.type === "ForOfStatement" && exprAlwaysSettles(stmt.right, info, source)) return F_NONE;
  const body = analyzeStmt(stmt.body, info, source);
  const endless = isEndlessLoop(stmt);
  const norm = (stmt.type !== "DoWhileStatement" && !endless) || (body & F_BRK) !== 0 || (stmt.type === "DoWhileStatement" && (body & (F_NORM | F_CONT)) !== 0);
  return (body & (F_RET | F_THR)) | (norm ? F_NORM : F_NONE);
}

function exprAlwaysSettles(node: Node | null | undefined, info: ResInfo, source: SourceCode): boolean {
  if (node == null || !info.hasSettle.has(node)) return false;
  if (info.settling.has(node)) return true;
  if (isFunction(node)) return false;
  switch (node.type) {
    case "ChainExpression": case "TSAsExpression": case "TSSatisfiesExpression": case "TSNonNullExpression": case "TSTypeAssertion":
      return exprAlwaysSettles(node.expression, info, source);
    case "AwaitExpression": case "UnaryExpression": case "SpreadElement":
      return exprAlwaysSettles(node.argument, info, source);
    case "ConditionalExpression":
      return exprAlwaysSettles(node.test, info, source) ||
        ((isNoBodyGuard(node.test, true, info, source) || exprAlwaysSettles(node.consequent, info, source)) &&
          (isNoBodyGuard(node.test, false, info, source) || exprAlwaysSettles(node.alternate, info, source)));
    case "LogicalExpression": return logicalSettles(node.operator, node.left, node.right, info, source);
    case "AssignmentExpression": return assignmentSettles(node, info, source);
    case "CallExpression": return exprAlwaysSettles(node.callee, info, source) || (!node.optional && node.arguments.some((a) => exprAlwaysSettles(a, info, source)));
    case "MemberExpression": return exprAlwaysSettles(node.object, info, source) || (node.computed && !node.optional && exprAlwaysSettles(node.property, info, source));
    default: return forEachAstChild(node, source.visitorKeys, (c) => exprAlwaysSettles(c, info, source));
  }
}

const LOGICAL_ASSIGN: Readonly<Record<ESTree.AssignmentOperator, ESTree.LogicalOperator | null>> = {
  "=": null, "+=": null, "-=": null, "*=": null, "/=": null, "%=": null, "**=": null,
  "<<=": null, ">>=": null, ">>>=": null, "|=": null, "^=": null, "&=": null,
  "&&=": "&&", "||=": "||", "??=": "??",
};

function assignmentSettles(node: ESTree.AssignmentExpression, info: ResInfo, source: SourceCode): boolean {
  const logical = LOGICAL_ASSIGN[node.operator];
  if (logical !== null) return logicalSettles(logical, node.left, node.right, info, source);
  return exprAlwaysSettles(node.left, info, source) || exprAlwaysSettles(node.right, info, source);
}

function logicalSettles(op: ESTree.LogicalOperator, left: Node, right: Node, info: ResInfo, source: SourceCode): boolean {
  if (exprAlwaysSettles(left, info, source)) return true;
  switch (op) {
    case "&&": return isNoBodyGuard(left, false, info, source) && exprAlwaysSettles(right, info, source);
    case "||": return isNoBodyGuard(left, true, info, source) && exprAlwaysSettles(right, info, source);
    case "??": return false;
  }
}

function isNoBodyGuard(expr: Node, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  const node = unwrapChain(expr);
  if (node.type === "UnaryExpression" && node.operator === "!") return isNoBodyGuard(node.argument, !whenTrue, info, source);
  if (node.type === "LogicalExpression") return isNoBodyLogical(node, whenTrue, info, source);
  if (isResIdent(node, info.resVars, source) || isResProp(node, "body", info.bodyVars, info, source)) return !whenTrue;
  if (isResProp(node, "bodyUsed", info.bodyUsedVars, info, source)) return whenTrue;
  if (node.type === "CallExpression") return isNoBodyCall(node, whenTrue, info, source);
  if (node.type === "BinaryExpression" && node.left.type !== "PrivateIdentifier") return isNoBodyBinary(node.operator, node.left, node.right, whenTrue, info, source);
  return false;
}

function isNoBodyLogical(node: ESTree.LogicalExpression, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  switch (node.operator) {
    case "&&": return whenTrue ? isNoBodyGuard(node.left, true, info, source) || isNoBodyGuard(node.right, true, info, source) : isNoBodyGuard(node.left, false, info, source) && isNoBodyGuard(node.right, false, info, source);
    case "||": return whenTrue ? isNoBodyGuard(node.left, true, info, source) && isNoBodyGuard(node.right, true, info, source) : isNoBodyGuard(node.left, false, info, source) || isNoBodyGuard(node.right, false, info, source);
    case "??": return false;
  }
}

function isNoBodyCall(node: ESTree.CallExpression, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  const callee = unwrapExpression(node.callee), [arg] = node.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return false;
  if (callee.type === "Identifier" && callee.name === "Boolean" && isUnshadowedGlobal(source, callee)) return isNoBodyGuard(arg, whenTrue, info, source);
  if (!whenTrue || callee.type !== "MemberExpression") return false;
  const method = staticPropertyName(callee, source);
  return (method === "has" || method === "includes") && isResProp(arg, "status", info.statusVars, info, source) && isNoBodyCollection(callee.object, source);
}

function isNoBodyCollection(target: Node, source: SourceCode, seen = new Set<Node>()): boolean {
  const raw = unwrapExpression(target);
  if (raw.type === "Identifier" && NO_BODY_NAME.test(raw.name)) return true;
  const resolved = behindConstants(raw, source);
  if (seen.has(resolved)) return false;
  seen.add(resolved);
  if (resolved.type === "ArrayExpression") return resolved.elements.length > 0 && resolved.elements.every((el) => el !== null && el.type !== "SpreadElement" && isNoBodyStatus(el, source));
  const ctor = resolved.type === "NewExpression" ? unwrapExpression(resolved.callee) : null;
  const firstArg = resolved.type === "NewExpression" && resolved.arguments[0] !== undefined ? unwrapExpression(resolved.arguments[0]) : null;
  return ctor?.type === "Identifier" && ctor.name === "Set" && firstArg !== null && firstArg.type !== "SpreadElement" && isNoBodyCollection(firstArg, source, seen);
}

function isNoBodyBinary(op: ESTree.BinaryOperator, left: Node, right: Node, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  if (op === "===" || op === "==" || op === "!==" || op === "!=") {
    const eq = op === "===" || op === "==" ? whenTrue : !whenTrue;
    return isNoBodyEq(left, right, eq, info, source) || isNoBodyEq(right, left, eq, info, source);
  }
  const leftStatus = isResProp(left, "status", info.statusVars, info, source);
  const rightStatus = !leftStatus && isResProp(right, "status", info.statusVars, info, source);
  if (!leftStatus && !rightStatus) return false;
  const bound = staticValue(behindConstants(leftStatus ? right : left, source))?.value;
  if (typeof bound !== "number") return false;
  const normOp = leftStatus ? op : flipCompare(op);
  return whenTrue ? (normOp === "<" && bound <= 200) || (normOp === "<=" && bound < 200) : (normOp === ">=" && bound <= 200) || (normOp === ">" && bound < 200);
}

function flipCompare(op: ESTree.BinaryOperator): ESTree.BinaryOperator {
  switch (op) {
    case "<": return ">"; case "<=": return ">="; case ">": return "<"; case ">=": return "<="; default: return op;
  }
}

function isNoBodyEq(subject: Node, other: Node, eq: boolean, info: ResInfo, source: SourceCode): boolean {
  const nullOrStatus = eq && (((isResIdent(subject, info.resVars, source) || isResProp(subject, "body", info.bodyVars, info, source)) && isNullish(other)) ||
    (isResProp(subject, "status", info.statusVars, info, source) && isNoBodyStatus(other, source)));
  if (nullOrStatus) return true;
  if (!isResProp(subject, "bodyUsed", info.bodyUsedVars, info, source)) return false;
  const val = staticValue(other)?.value;
  return typeof val === "boolean" && (val ? eq : !eq);
}

function isResIdent(node: Node, vars: ReadonlySet<TsVariable>, source: SourceCode): boolean {
  const u = unwrapChain(node);
  if (u.type !== "Identifier") return false;
  const v = findVariable(source.getScope(u), u.name);
  return v !== null && vars.has(v);
}

function isResProp(node: Node, prop: string, aliasVars: ReadonlySet<TsVariable>, info: ResInfo, source: SourceCode): boolean {
  const u = unwrapChain(node);
  return isResIdent(u, aliasVars, source) || (u.type === "MemberExpression" && staticPropertyName(u, source) === prop && isResIdent(u.object, info.resVars, source));
}

function isNoBodyStatus(node: Node, source: SourceCode): boolean {
  const val = staticValue(behindConstants(node, source))?.value;
  return typeof val === "number" && (NO_BODY_STATUSES.has(val) || (val >= 100 && val < 200));
}
