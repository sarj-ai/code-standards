/** @fileoverview _has-unsettled-exit — control-flow and null-body guard analysis for bound `fetch()` responses. */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { contains, forEachAstChild, isConstAssertion, isFunction, isNullish, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { behindConstants, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, staticPropertyName, staticValue } from "../utils/static-string.js";

const NO_BODY_STATUSES: ReadonlySet<number> = new Set([101, 204, 205, 304]);
const NO_BODY_NAME = /no.?body|empty.?body/iu;
const F_NONE = 0;
const F_NORM = 1;
const F_RET = 2;
const F_THR = 4;
const F_BRK = 8;
const F_CONT = 16;
const F_LBL = 32;

export type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;
export type OwnerNode = FnNode | ESTree.Program;
export type BodyNode = ESTree.BlockStatement | ESTree.Program;
type LoopStmt = ESTree.ForStatement | ESTree.WhileStatement | ESTree.DoWhileStatement | ESTree.ForOfStatement | ESTree.ForInStatement;
type StmtItem = ESTree.Program["body"][number];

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
  readonly noBodyTrue: Map<Node, boolean>;
  readonly noBodyFalse: Map<Node, boolean>;
}

export function hasUnsettledExit(bindStmt: ESTree.Statement, bindNode: Node, ownerBody: BodyNode, info: ResInfo, source: SourceCode): boolean {
  if (info.settling.has(bindNode)) return false;
  if (bindStmt.type === "VariableDeclaration" && bindNode.type === "VariableDeclarator") {
    if (bindStmt.declarations.slice(bindStmt.declarations.indexOf(bindNode) + 1).some((d) => exprAlwaysSettles(d.init, info, source))) return false;
  }
  let flow = F_NORM;
  for (let cur: Node = bindStmt; cur !== ownerBody;) {
    if (flow === F_NONE) return false;
    const p = parentOf(cur);
    if (p === null) break;
    const step = stepOutward(p, cur, flow, info, source);
    if (step === "leaked") return true;
    flow = step.flow;
    cur = step.next;
  }
  return (flow & (F_NORM | F_RET | F_THR | F_LBL)) !== 0;
}

function stepOutward(
  p: Node, cur: Node, flow: number, info: ResInfo, source: SourceCode,
): "leaked" | { readonly flow: number; readonly next: Node } {
  if (p.type === "BlockStatement" || p.type === "Program") {
    const list: readonly StmtItem[] = p.body;
    const next = (flow & F_NORM) !== 0 ? (flow & ~F_NORM) | analyzeList(list, list.indexOf(cur as StmtItem) + 1, info, source) : flow;
    return { flow: next, next: p };
  }
  if (p.type === "LabeledStatement") {
    return { flow: (flow & ~F_LBL) | ((flow & F_LBL) !== 0 ? F_NORM : F_NONE), next: p };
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
  p: LoopStmt,
  flow: number, info: ResInfo, source: SourceCode,
): "leaked" | { readonly flow: number; readonly next: Node } {
  if (contains(p, info.declScope)) {
    if ((flow & (F_NORM | F_CONT | F_BRK)) !== 0) return "leaked";
    return { flow: flow & (F_RET | F_THR | F_LBL), next: p };
  }
  let reenter = F_NONE;
  if ((flow & (F_NORM | F_CONT)) !== 0) {
    const reentryInfo: ResInfo = { ...info, hasOverwrite: new Set([...info.hasOverwrite, ...info.hasBindAncestors]) };
    reenter = analyzeStmt(p.body, reentryInfo, source);
    if ((reenter & (F_NORM | F_CONT)) !== 0) return "leaked";
  }
  const endless = isEndlessLoop(p);
  const canExitNorm = (flow & F_BRK) !== 0 || (reenter & F_BRK) !== 0 || (!endless && (flow & (F_NORM | F_CONT)) !== 0);
  return { flow: ((flow | reenter) & (F_RET | F_THR | F_LBL)) | (canExitNorm ? F_NORM : F_NONE), next: p };
}

function isEndlessLoop(stmt: LoopStmt): boolean {
  if (stmt.type === "ForStatement") return stmt.test === null || Boolean(staticValue(stmt.test)?.value);
  return (stmt.type === "WhileStatement" || stmt.type === "DoWhileStatement") && Boolean(staticValue(stmt.test)?.value);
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

function analyzeList(stmts: readonly StmtItem[], start: number, info: ResInfo, source: SourceCode): number {
  let flow = F_NORM;
  for (let i = start; i < stmts.length && (flow & F_NORM) !== 0; i++) {
    const s = stmts[i];
    if (s !== undefined) flow = (flow & ~F_NORM) | analyzeStmt(s, info, source);
  }
  return flow;
}

function analyzeStmt(stmt: StmtItem, info: ResInfo, source: SourceCode): number {
  if (info.settling.has(stmt)) return F_NONE;
  switch (stmt.type) {
    case "BlockStatement": return analyzeList(stmt.body, 0, info, source);
    case "ReturnStatement": return exprAlwaysSettles(stmt.argument, info, source) ? F_NONE : F_RET;
    case "ThrowStatement": return exprAlwaysSettles(stmt.argument, info, source) ? F_NONE : F_THR;
    case "BreakStatement": return analyzeJump(stmt, F_BRK, info);
    case "ContinueStatement": return analyzeJump(stmt, F_CONT, info);
    case "ExpressionStatement": return settleOrFlow(exprAlwaysSettles(stmt.expression, info, source), stmt, info);
    case "VariableDeclaration": return settleOrFlow(stmt.declarations.some((d) => exprAlwaysSettles(d.init, info, source)), stmt, info);
    case "IfStatement": return analyzeIf(stmt, info, source);
    case "SwitchStatement": return analyzeSwitch(stmt, info, source);
    case "TryStatement": return finishTry(stmt, analyzeList(stmt.block.body, 0, info, source), true, info, source);
    case "ForStatement": case "WhileStatement": case "DoWhileStatement": case "ForOfStatement": case "ForInStatement":
      return analyzeLoop(stmt, info, source);
    case "LabeledStatement": return resolveLabelFlow(analyzeStmt(stmt.body, info, source));
    case "ExportNamedDeclaration": return analyzeExportNamed(stmt, info, source);
    case "ExportDefaultDeclaration": return exprAlwaysSettles(stmt.declaration, info, source) ? F_NONE : F_NORM;
    default: return F_NORM;
  }
}

function settleOrFlow(settled: boolean, stmt: Node, info: ResInfo): number {
  if (settled) return F_NONE;
  return info.hasOverwrite.has(stmt) ? F_RET : F_NORM;
}

function resolveLabelFlow(flow: number): number {
  return (flow & ~F_LBL) | ((flow & F_LBL) !== 0 ? F_NORM : F_NONE);
}

function analyzeExportNamed(stmt: ESTree.ExportNamedDeclaration, info: ResInfo, source: SourceCode): number {
  if (stmt.declaration !== null) return analyzeStmt(stmt.declaration, info, source);
  return info.hasSettle.has(stmt) ? F_NONE : F_NORM;
}

function analyzeJump(stmt: ESTree.BreakStatement | ESTree.ContinueStatement, unlabeled: number, info: ResInfo): number {
  if (stmt.label === null) return unlabeled;
  const target = labeledTarget(stmt);
  if (target === null || contains(target, info.declScope)) return F_RET;
  return stmt.type === "BreakStatement" ? F_LBL : F_CONT;
}

function labeledTarget(stmt: ESTree.BreakStatement | ESTree.ContinueStatement): ESTree.LabeledStatement | null {
  if (stmt.label === null) return null;
  const name = stmt.label.name;
  for (let cur = parentOf(stmt); cur !== null && !isFunction(cur); cur = parentOf(cur)) {
    if (cur.type === "LabeledStatement" && cur.label.name === name) return cur;
  }
  return null;
}

function analyzeIf(stmt: ESTree.IfStatement, info: ResInfo, source: SourceCode): number {
  let combined = F_NONE;
  let cur: ESTree.Statement | null = stmt;
  while (cur !== null && cur.type === "IfStatement") {
    if (exprAlwaysSettles(cur.test, info, source)) return combined;
    if (!isNoBodyGuard(cur.test, true, info, source)) combined |= analyzeStmt(cur.consequent, info, source);
    if (isNoBodyGuard(cur.test, false, info, source)) return combined;
    cur = cur.alternate;
  }
  return combined | (cur === null ? F_NORM : analyzeStmt(cur, info, source));
}

function analyzeSwitch(stmt: ESTree.SwitchStatement, info: ResInfo, source: SourceCode): number {
  if (exprAlwaysSettles(stmt.discriminant, info, source)) return F_NONE;
  const onStatus = isResProp(stmt.discriminant, "status", info.statusVars, info, source);
  let hasDefault = false, fall = 0, combined = F_NONE;
  for (const branch of stmt.cases) {
    if (branch.test === null) hasDefault = true;
    if (fall === 0 && onStatus && branch.test !== null && isNoBodyStatus(branch.test, source)) continue;
    const step = analyzeList(branch.consequent, 0, info, source);
    combined |= (step & (F_RET | F_THR | F_CONT | F_LBL)) | ((step & F_BRK) !== 0 ? F_NORM : F_NONE);
    fall = step & F_NORM;
  }
  return combined | fall | (hasDefault ? F_NONE : F_NORM);
}

function finishTry(stmt: ESTree.TryStatement, initial: number, runCatch: boolean, info: ResInfo, source: SourceCode): number {
  let flow = initial;
  if (runCatch && stmt.handler !== null && (flow & F_THR) !== 0) flow = (flow & ~F_THR) | analyzeList(stmt.handler.body.body, 0, info, source);
  if (stmt.finalizer !== null && flow !== F_NONE) {
    const fin = analyzeList(stmt.finalizer.body, 0, info, source);
    if ((fin & F_NORM) === 0) return fin;
    flow = (flow & F_NORM) !== 0 ? (flow & ~F_NORM) | fin : flow | (fin & ~F_NORM);
  }
  return flow;
}

function analyzeLoop(stmt: LoopStmt, info: ResInfo, source: SourceCode): number {
  if (loopHeaderAlwaysSettles(stmt, info, source)) return F_NONE;
  const body = analyzeStmt(stmt.body, info, source);
  const doWhileSettled = stmt.type === "DoWhileStatement" && exprAlwaysSettles(stmt.test, info, source);
  const endless = isEndlessLoop(stmt);
  const norm = (stmt.type !== "DoWhileStatement" && !endless) || (body & F_BRK) !== 0 ||
    (stmt.type === "DoWhileStatement" && !doWhileSettled && (body & (F_NORM | F_CONT)) !== 0);
  return (body & (F_RET | F_THR | F_LBL)) | (norm ? F_NORM : F_NONE);
}

function loopHeaderAlwaysSettles(stmt: LoopStmt, info: ResInfo, source: SourceCode): boolean {
  switch (stmt.type) {
    case "ForOfStatement":
    case "ForInStatement":
      return exprAlwaysSettles(stmt.right, info, source);
    case "WhileStatement":
      return exprAlwaysSettles(stmt.test, info, source);
    case "DoWhileStatement":
      return false;
    case "ForStatement": {
      const initSettles = stmt.init !== null && (stmt.init.type === "VariableDeclaration"
        ? stmt.init.declarations.some((d) => exprAlwaysSettles(d.init, info, source))
        : exprAlwaysSettles(stmt.init, info, source));
      return initSettles || exprAlwaysSettles(stmt.test, info, source);
    }
  }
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
    case "AssignmentPattern":
      return exprAlwaysSettles(node.left, info, source);
    case "ClassExpression": case "ClassDeclaration": case "StaticBlock":
      return false;
    case "ConditionalExpression":
      return exprAlwaysSettles(node.test, info, source) ||
        ((isNoBodyGuard(node.test, true, info, source) || exprAlwaysSettles(node.consequent, info, source)) &&
          (isNoBodyGuard(node.test, false, info, source) || exprAlwaysSettles(node.alternate, info, source)));
    case "LogicalExpression": return logicalSettles(node.operator, node.left, node.right, info, source);
    case "AssignmentExpression": return assignmentSettles(node, info, source);
    case "CallExpression": return callAlwaysSettles(node, info, source);
    case "MemberExpression":
      return exprAlwaysSettles(node.object, info, source) ||
        (node.computed && !node.optional && !hasOptionalInCallee(node.object) && exprAlwaysSettles(node.property, info, source));
    default: return forEachAstChild(node, source.visitorKeys, (c) => exprAlwaysSettles(c, info, source));
  }
}

function callAlwaysSettles(node: ESTree.CallExpression, info: ResInfo, source: SourceCode): boolean {
  if (exprAlwaysSettles(node.callee, info, source)) return true;
  if (hasOptionalInCallee(node)) return false;
  if (node.arguments.some((a) => exprAlwaysSettles(a, info, source))) return true;
  const fn = unwrapExpression(node.callee);
  return isFunction(fn) && iifeAlwaysSettles(fn, info, source);
}

function hasOptionalInCallee(node: Node): boolean {
  let cur = unwrapExpression(node);
  while (cur.type === "MemberExpression" || cur.type === "CallExpression") {
    if (cur.optional) return true;
    cur = unwrapExpression(cur.type === "MemberExpression" ? cur.object : cur.callee);
  }
  return false;
}

function iifeAlwaysSettles(fn: FnNode, info: ResInfo, source: SourceCode): boolean {
  if (!info.hasSettle.has(fn) || fn.body == null) return false;
  return fn.body.type === "BlockStatement"
    ? (analyzeList(fn.body.body, 0, info, source) & (F_NORM | F_RET | F_THR | F_LBL)) === 0
    : exprAlwaysSettles(fn.body, info, source);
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
  const parts: Node[] = [right];
  let cur = unwrapChain(left);
  while (cur.type === "LogicalExpression" && cur.operator === op) {
    parts.push(cur.right);
    cur = unwrapChain(cur.left);
  }
  parts.push(cur);
  for (let i = parts.length - 1; i >= 0; i--) {
    const part = parts[i];
    if (part === undefined) continue;
    if (exprAlwaysSettles(part, info, source)) return true;
    if (op === "??" || !isNoBodyGuard(part, op === "||", info, source)) return false;
  }
  return false;
}

function isNoBodyGuard(expr: Node, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  const node = unwrapChain(expr);
  const cache = whenTrue ? info.noBodyTrue : info.noBodyFalse;
  const cached = cache.get(node);
  if (cached !== undefined) return cached;
  cache.set(node, false);
  const result = computeNoBodyGuard(node, whenTrue, info, source);
  cache.set(node, result);
  return result;
}

function computeNoBodyGuard(node: Node, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  if (node.type === "UnaryExpression" && node.operator === "!") return isNoBodyGuard(node.argument, !whenTrue, info, source);
  if (node.type === "LogicalExpression") return isNoBodyLogical(node, whenTrue, info, source);
  if (isResIdent(node, info.resVars, source) || isResProp(node, "body", info.bodyVars, info, source)) return !whenTrue;
  if (isResProp(node, "bodyUsed", info.bodyUsedVars, info, source) || isBodyLocked(node, info, source)) return whenTrue;
  if (node.type === "CallExpression") return isNoBodyCall(node, whenTrue, info, source);
  if (node.type === "BinaryExpression" && node.left.type !== "PrivateIdentifier") return isNoBodyBinary(node.operator, node.left, node.right, whenTrue, info, source);
  if (node.type !== "Identifier") return false;
  if (isSettledFlag(node, whenTrue, info, source)) return true;
  const init = stableConstInitializer(source, node);
  return init !== null && isNoBodyGuard(init.value, whenTrue, info, source);
}

function isSettledFlag(id: Identifier, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  if (info.hasOverwrite.size > 0) return false;
  const v = findVariable(source.getScope(id), id.name);
  if (v === null || v.defs.length !== 1) return false;
  const def = v.defs[0]?.node;
  if (def?.type !== "VariableDeclarator" || def.id.type !== "Identifier" || !contains(info.declScope, def)) return false;
  const initVal = def.init === null ? false : staticValue(def.init)?.value;
  if (typeof initVal !== "boolean" || initVal === whenTrue) return false;
  let hasTransition = false;
  for (const ref of v.references) {
    if (!ref.isWrite() || ref.init === true) continue;
    const assign = parentOf(ref.identifier);
    if (assign?.type !== "AssignmentExpression" || assign.left !== ref.identifier || assign.operator !== "=") return false;
    if (staticValue(assign.right)?.value === initVal) continue;
    if (!writeFollowsSettle(assign, info, source)) return false;
    hasTransition = true;
  }
  return hasTransition;
}

function writeFollowsSettle(assign: ESTree.AssignmentExpression, info: ResInfo, source: SourceCode): boolean {
  if (exprAlwaysSettles(assign.right, info, source)) return true;
  const stmt = parentOf(assign);
  if (stmt?.type !== "ExpressionStatement") return false;
  const block = parentOf(stmt);
  if (block?.type !== "BlockStatement") return false;
  for (let i = block.body.indexOf(stmt) - 1; i >= 0; i--) {
    const prev = block.body[i];
    if (prev !== undefined && analyzeStmt(prev, info, source) === F_NONE) return true;
  }
  return false;
}

function isNoBodyLogical(node: ESTree.LogicalExpression, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  if (node.operator === "??") return false;
  const op = node.operator;
  const parts: Node[] = [node.right];
  let cur = unwrapChain(node.left);
  while (cur.type === "LogicalExpression" && cur.operator === op) {
    parts.push(cur.right);
    cur = unwrapChain(cur.left);
  }
  parts.push(cur);
  const requireAll = (op === "&&" && !whenTrue) || (op === "||" && whenTrue);
  return requireAll ? parts.every((p) => isNoBodyGuard(p, whenTrue, info, source)) : parts.some((p) => isNoBodyGuard(p, whenTrue, info, source));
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
  const resolved = behindConstants(raw, source);
  if (seen.has(resolved)) return false;
  seen.add(resolved);
  if (resolved.type === "ArrayExpression") return resolved.elements.length > 0 && resolved.elements.every((el) => el !== null && el.type !== "SpreadElement" && isNoBodyStatus(el, source));
  const ctor = resolved.type === "NewExpression" ? unwrapExpression(resolved.callee) : null;
  const firstArg = resolved.type === "NewExpression" && resolved.arguments[0] !== undefined ? unwrapExpression(resolved.arguments[0]) : null;
  if (ctor?.type === "Identifier" && ctor.name === "Set" && firstArg !== null && firstArg.type !== "SpreadElement") {
    return isNoBodyCollection(firstArg, source, seen);
  }
  if (resolved !== raw || raw.type !== "Identifier") return false;
  const hasLocalInit = findVariable(source.getScope(raw), raw.name)?.defs.some(
    (d) => d.type === "Variable" && d.node.type === "VariableDeclarator" && d.node.init !== null,
  ) === true;
  return !hasLocalInit && NO_BODY_NAME.test(raw.name);
}

function isNoBodyBinary(op: ESTree.BinaryOperator, left: Node, right: Node, whenTrue: boolean, info: ResInfo, source: SourceCode): boolean {
  if (op === "===" || op === "==" || op === "!==" || op === "!=") {
    const eq = op === "===" || op === "==" ? whenTrue : !whenTrue;
    return isNoBodyEq(left, right, eq, info, source) || isNoBodyEq(right, left, eq, info, source);
  }
  const leftStatus = isResProp(left, "status", info.statusVars, info, source);
  const rightStatus = !leftStatus && isResProp(right, "status", info.statusVars, info, source);
  if (!leftStatus && !rightStatus) return false;
  const bound = staticValue(resolveConstValue(leftStatus ? right : left, source))?.value;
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
  if (!isResProp(subject, "bodyUsed", info.bodyUsedVars, info, source) && !isBodyLocked(subject, info, source)) return false;
  const val = staticValue(other)?.value;
  return typeof val === "boolean" && (val ? eq : !eq);
}

function isBodyLocked(node: Node, info: ResInfo, source: SourceCode): boolean {
  const u = unwrapChain(node);
  return u.type === "MemberExpression" && staticPropertyName(u, source) === "locked" && isResProp(u.object, "body", info.bodyVars, info, source);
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

function resolveConstValue(node: Node, source: SourceCode): Node {
  const resolved = behindConstants(node, source);
  if (resolved.type !== "MemberExpression") return resolved;
  const prop = staticPropertyName(resolved, source);
  const objId = unwrapChain(resolved.object);
  if (prop === null || objId.type !== "Identifier") return resolved;
  const init = stableConstInitializer(source, objId)?.value;
  if (init === undefined || !isConstAssertion(init)) return resolved;
  const obj = unwrapExpression(init);
  if (obj.type !== "ObjectExpression") return resolved;
  for (const p of obj.properties) {
    if (p.type !== "SpreadElement" && staticPropertyName(p, source) === prop) return p.value;
  }
  return resolved;
}

function isNoBodyStatus(node: Node, source: SourceCode): boolean {
  const val = staticValue(resolveConstValue(node, source))?.value;
  return typeof val === "number" && (NO_BODY_STATUSES.has(val) || (val >= 100 && val < 200));
}
