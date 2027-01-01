/** @fileoverview _goes-on-after-failure — decide whether code goes on after a failed Zod `safeParse`, or may only throw. */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { isErasedExpression, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { calleeName, createLogMatcher } from "../utils/logging.js";
import { isConstDeclaration, localValue } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, shortCircuits, staticValue } from "../utils/static-string.js";
import { contains } from "./_settling-helper.js";

/** `exits` leaves without a throw, `passes` goes on with the next statement. */
type Outcome = "throws" | "exits" | "passes";
/** What an expression is after a failed parse: the result itself, a flag, or the missing data. */
type Failure = "result" | boolean | undefined;

const PROPERTIES: ReadonlyMap<string | null, Failure> = new Map([["success", false], ["data", undefined], ["error", true]]);
const THROWING_NAME = /^(?:abort|exit|fail|panic|reject|(?:assert|raise|throw)(?:[A-Z_]\w*)?)$/u;
/** As methods, as in `c.redirect("/")`, these build a response. */
const THROWING_FUNCTION = /^(?:notFound|redirect)$/u;
const LOGS = createLogMatcher();

/** Whether a failed `parse` has a visible path that doesn't throw. A later check that throws may be about the failure. */
export function goesOnAfterFailure(parse: ESTree.CallExpression, source: SourceCode): boolean {
  const outcome = outcomeOf(parse, "result", source, new Set());
  return outcome === "exits" || (outcome === "passes" && !throwsLater(parse, source));
}

function outcomeOf(start: Node, initial: Failure, source: SourceCode, followed: Set<Node>): Outcome | null {
  let value = initial;
  for (let node = start, parent = parentOf(node); parent !== null; node = parent, parent = parentOf(parent)) {
    if (isErasedExpression(parent) || parent.type === "ChainExpression" || parent.type === "AwaitExpression") continue;
    if (parent.type === "VariableDeclarator") return followConstant(parent, value, source, followed);
    const next = step(node, parent, value, source);
    if (next === null || typeof next === "string") return next;
    ({ value } = next);
  }
  return null;
}

function step(node: Node, parent: Node, value: Failure, source: SourceCode): { readonly value: Failure } | Outcome | null {
  if (parent.type === "MemberExpression") return parent.object === node ? property(node, parent, value) : null;
  if (parent.type === "LogicalExpression") return logical(node, parent, value, source);
  if (parent.type === "ConditionalExpression" && parent.test !== node) return { value };
  if (value === "result") return isAsserted(node, parent) ? "throws" : null;
  if (parent.type === "UnaryExpression") return parent.operator === "!" ? { value: !value } : null;
  return parent.type === "BinaryExpression" ? comparison(node, parent, value) : decision(node, parent, value, source);
}

function property(node: Node, member: ESTree.MemberExpression, value: Failure): { readonly value: Failure } | Outcome | null {
  if (value === undefined) return member.optional ? "passes" : null;
  const name = getPropertyName(member);
  // `Row.safeParse(input).success` only asks which shape the input has.
  const isProbe = name === "success" && node.type !== "Identifier";
  return value === "result" && PROPERTIES.has(name) && !isProbe ? { value: PROPERTIES.get(name) } : null;
}

function logical(node: Node, parent: ESTree.LogicalExpression, value: Failure, source: SourceCode): { readonly value: Failure } | Outcome | null {
  if (parent.right === node) return { value };
  if (value === "result") return null;
  const runsRight = !shortCircuits(parent.operator, value);
  if (runsRight && throws(parent.right, source)) return "throws";
  return runsRight && value === undefined ? "passes" : { value };
}

function comparison(node: Node, parent: ESTree.BinaryExpression | ESTree.PrivateInExpression, value: Failure): { readonly value: boolean } | null {
  const other = unwrapChain(parent.left === node ? parent.right : parent.left);
  const constant = other.type === "Identifier" && other.name === "undefined" ? { value: undefined } : staticValue(other);
  if (constant === null || !/^[!=]==?$/u.test(parent.operator)) return null;
  // Only `==` and `!=` take `null` for a missing value.
  const compared = parent.operator.length === 2 ? constant.value ?? undefined : constant.value;
  return { value: (compared === value) === parent.operator.startsWith("=") };
}

function decision(node: Node, parent: Node, value: boolean | undefined, source: SourceCode): Outcome | null {
  if (parent.type === "ConditionalExpression") return throws(value ? parent.consequent : parent.alternate, source) ? "throws" : "passes";
  if (parent.type === "IfStatement") return completion(value ? parent.consequent : parent.alternate, source);
  if (parent.type === "SwitchStatement") return contains(parent, (child) => child.type === "ThrowStatement") ? "throws" : "exits";
  if (parent.type === "ExpressionStatement") return "passes";
  if (parent.type === "ReturnStatement" || parent.type === "ArrowFunctionExpression") return value === undefined ? null : "exits";
  return value === false && isAsserted(node, parent) ? "throws" : null;
}

function isAsserted(node: Node, call: Node): boolean {
  if (call.type !== "CallExpression" || call.callee === node || LOGS.isLoggingCall(call)) return false;
  const parent = parentOf(call);
  return (parent?.type === "AwaitExpression" ? parentOf(parent) : parent)?.type === "ExpressionStatement";
}

function followConstant(declarator: ESTree.VariableDeclarator, value: Failure, source: SourceCode, followed: Set<Node>): Outcome | null {
  const { id } = declarator;
  if (!isConstDeclaration(parentOf(declarator)) || followed.has(declarator)) return null;
  followed.add(declarator);
  const reads: { readonly read: Node; readonly value: Failure }[] = [];
  const add = (name: Identifier, known: Failure): void => {
    const references = findVariable(source.getScope(name), name.name)?.references ?? [];
    for (const reference of references) if (reference.init !== true) reads.push({ read: reference.identifier, value: known });
  };
  let passes = false;
  if (id.type === "Identifier") add(id, value);
  for (const property of id.type === "ObjectPattern" && value === "result" ? id.properties : []) {
    const name = getPropertyName(property);
    if (property.type !== "Property" || !PROPERTIES.has(name)) continue;
    if (property.value.type === "Identifier") add(property.value, PROPERTIES.get(name));
    else if (property.value.type === "AssignmentPattern") passes = true;
  }
  for (const { read, value: known } of reads.sort((a, b) => a.read.range[0] - b.read.range[0])) {
    const outcome = outcomeOf(read, known, source, followed);
    if (outcome === "exits" || outcome === "throws") return outcome;
    passes ||= outcome === "passes";
  }
  return passes ? "passes" : null;
}

function completion(node: Node | null | undefined, source: SourceCode): Outcome {
  if (node?.type === "BlockStatement") return completion(node.body.at(-1), source);
  if (node?.type === "IfStatement") {
    const ends = [completion(node.consequent, source), completion(node.alternate, source)];
    return ends.includes("exits") ? "exits" : ends.includes("passes") ? "passes" : "throws";
  }
  if (node?.type === "ThrowStatement") return "throws";
  if (node?.type === "ContinueStatement" || node?.type === "BreakStatement") return "exits";
  if (node?.type === "ReturnStatement") return node.argument !== null && throws(node.argument, source) ? "throws" : "exits";
  return node?.type === "ExpressionStatement" && throws(node.expression, source) ? "throws" : "passes";
}

function throwsLater(parse: Node, source: SourceCode): boolean {
  let { statement, body } = place(parse);
  if (body.slice(body.indexOf(statement)).some((next) =>
    completion(next.type === "IfStatement" ? next.consequent : next, source) === "throws")) return true;
  for (let owner = enclosingIf(statement); owner !== null; owner = enclosingIf(statement)) {
    ({ statement, body } = place(owner));
    const next = body[body.indexOf(statement) + 1];
    if (next !== undefined) return completion(next, source) === "throws";
  }
  return false;
}

function place(node: Node): { readonly statement: Node; readonly body: readonly Node[] } {
  let statement = node;
  let block = parentOf(statement);
  while (block !== null && block.type !== "BlockStatement" && block.type !== "Program") [statement, block] = [block, parentOf(block)];
  return { statement, body: block?.body ?? [] };
}

function enclosingIf(statement: Node): Node | null {
  const block = parentOf(statement);
  const owner = block === null ? null : parentOf(block);
  return owner?.type === "IfStatement" ? owner : null;
}

function throws(expression: Node, source: SourceCode): boolean {
  const value = unwrapChain(expression);
  const call = value.type === "AwaitExpression" ? unwrapChain(value.argument) : value;
  if (call.type !== "CallExpression") return false;
  const callee = unwrapChain(call.callee);
  const local = callee.type === "Identifier" ? localValue(source, callee) : callee;
  if (local !== null && isFunction(local)) {
    return local.returnType?.typeAnnotation.type === "TSNeverKeyword" ||
      (local.body?.type === "BlockStatement" && local.body.body.at(-1)?.type === "ThrowStatement");
  }
  const name = calleeName(callee) ?? "";
  // SvelteKit returns `fail(status, data)` to the form.
  if (name === "fail" && typeof staticValue(call.arguments[0])?.value === "number") return false;
  return THROWING_NAME.test(name) || (callee.type === "Identifier" && THROWING_FUNCTION.test(name));
}
