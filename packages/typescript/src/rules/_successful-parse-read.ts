/**
 * @fileoverview _successful-parse-read — prove a successful parser result dominates a payload read.
 */

import type { ESTree, Node } from "../types.js";
import { parentOf, unwrapChain } from "../utils/ast.js";
import { getPropertyName } from "../utils/static-string.js";

type ParseOrigin = (node: Node) => ESTree.CallExpression | null;
type PolarityOf = (test: Node) => boolean | null;
type MatchMode = "success" | "refusal" | "false";

/** Only explicit branches and same-function return/throw guards establish success. */
export function successfulParseRead(read: Node, call: ESTree.CallExpression, origin: ParseOrigin): boolean {
  return runsAfter("success", read, (test) => successPolarity(test, call, origin));
}

/** Whether `node` runs only when the parse failed, without crossing unrelated branches or throwing success guards. */
export function followsFailedParse(node: Node, call: ESTree.CallExpression, origin: ParseOrigin): boolean {
  return runsAfter("refusal", node, (test) => successPolarity(test, call, origin));
}

/** Whether `node` runs only when `polarity` evaluates to `false`, across nested branches and guards. */
export function followsFalseCondition(node: Node, polarity: PolarityOf): boolean {
  return runsAfter("false", node, polarity);
}

export function booleanPolarity(node: Node, leaf: (node: Node) => boolean | null): boolean | null {
  node = unwrapChain(node);
  if (node.type === "UnaryExpression" && node.operator === "!") {
    const value = booleanPolarity(node.argument, leaf);
    return value === null ? null : !value;
  }
  const matched = leaf(node);
  if (matched !== null) return matched;
  return node.type === "BinaryExpression" ? comparisonPolarity(node, leaf) : null;
}

function runsAfter(mode: MatchMode, read: Node, polarityOf: PolarityOf): boolean {
  let crossedBranch = false;
  for (let current = read, parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (
      parent.type === "ArrowFunctionExpression" ||
      parent.type === "FunctionExpression" ||
      parent.type === "FunctionDeclaration"
    ) return false;
    if (
      (mode !== "refusal" || !crossedBranch) &&
      (decidingBranch(mode, parent, current, polarityOf) || guardBefore(mode, parent, current, polarityOf))
    ) return true;
    if (parent.type === "IfStatement" || parent.type === "SwitchStatement" || parent.type === "ConditionalExpression") {
      crossedBranch = true;
    }
  }
  return false;
}

function decidingBranch(mode: MatchMode, parent: Node, read: Node, polarityOf: PolarityOf): boolean {
  if (parent.type !== "IfStatement" && parent.type !== "ConditionalExpression") return false;
  const polarity = polarityOf(parent.test);
  if (polarity === null) return false;
  const expected = mode === "success";
  const target = polarity === expected ? parent.consequent : parent.alternate;
  const other = polarity === expected ? parent.alternate : parent.consequent;
  return target === read && (mode !== "refusal" || !endsWithThrow(other) && !blockThrowsAfter(parent));
}

function blockThrowsAfter(statement: Node): boolean {
  const block = parentOf(statement);
  if (block?.type !== "BlockStatement") return false;
  const body = block.body as readonly Node[];
  const index = body.indexOf(statement);
  return index >= 0 && body.slice(index + 1).some(endsWithThrow);
}

function guardBefore(mode: MatchMode, parent: Node, read: Node, polarityOf: PolarityOf): boolean {
  if (parent.type !== "BlockStatement") return false;
  const body = parent.body as readonly Node[];
  const position = body.findIndex((statement) => statement === read);
  if (position < 0) return false;
  const expected = mode === "success";
  return body.slice(0, position).some((statement, index) => {
    if (statement.type !== "IfStatement") return false;
    const polarity = polarityOf(statement.test);
    if (polarity === null) return false;
    const exit = polarity === expected ? statement.alternate : statement.consequent;
    if (mode !== "refusal") return abrupt(exit);
    return returns(exit) && !body.slice(index + 1, position).some((later) => later.type === "IfStatement");
  });
}

function successPolarity(node: Node, call: ESTree.CallExpression, origin: ParseOrigin): boolean | null {
  return booleanPolarity(node, (leaf) =>
    leaf.type === "MemberExpression" && getPropertyName(leaf) === "success" && origin(unwrapChain(leaf.object)) === call
      ? true : null,
  );
}

/** `result.success === true`, `false !== result.success` and the like. */
function comparisonPolarity(
  node: ESTree.BinaryExpression | ESTree.PrivateInExpression,
  leaf: (node: Node) => boolean | null,
): boolean | null {
  if (node.operator !== "===" && node.operator !== "!==") return null;
  const left = unwrapChain(node.left);
  const right = unwrapChain(node.right);
  const literal = right.type === "Literal" ? right : left.type === "Literal" ? left : null;
  if (literal?.value !== true && literal?.value !== false) return null;
  const value = booleanPolarity(literal === right ? left : right, leaf);
  if (value === null) return null;
  const equal = value === literal.value;
  return node.operator === "===" ? equal : !equal;
}

function lastStatement(node: Node | null): Node | null {
  if (node === null) return null;
  if (node.type !== "BlockStatement") return node;
  const last = (node.body as readonly Node[]).at(-1);
  return last === undefined ? null : lastStatement(last);
}

function abrupt(node: Node | null): boolean {
  const last = lastStatement(node);
  return last?.type === "ReturnStatement" || last?.type === "ThrowStatement";
}

function returns(node: Node | null): boolean {
  return lastStatement(node)?.type === "ReturnStatement";
}

function endsWithThrow(node: Node | null): boolean {
  return lastStatement(node)?.type === "ThrowStatement";
}
