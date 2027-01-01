/** @fileoverview branch-facts — what has to hold for a statement to run, and whether two statements exclude each other. */

import type { Node, SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "./ast.js";

/** A test that is true or false, or a value that is or isn't equal to a literal. */
interface Fact {
  readonly text: string;
  readonly holds: boolean;
  readonly literal?: Literal;
}

interface Literal {
  readonly value: unknown;
  readonly isStrict: boolean;
}

/** What the `if` statements from `node` up to and including `outer` say. */
export function factsOf(node: Node, outer: Node, source: SourceCode): readonly Fact[] {
  const facts: Fact[] = [];
  for (let child = node, parent = parentOf(node); child !== outer && parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent.type === "IfStatement" && child !== parent.test) facts.push(...factsIn(parent.test, child === parent.consequent, source));
  }
  return facts;
}

/** Whether `x` and `!x`, `a === b` and `a !== b`, or `a === 1` and `a === 2` are among the facts. */
export function excludeEachOther(facts: readonly Fact[], others: readonly Fact[]): boolean {
  return facts.some((fact) => others.some((other) => fact.text === other.text && contradicts(fact, other)));
}

function contradicts(one: Fact, other: Fact): boolean {
  if (one.literal === undefined || other.literal === undefined) return one.literal === other.literal && one.holds !== other.holds;
  if (one.holds && one.literal.isStrict) return equals(one.literal.value, other.literal) !== other.holds;
  if (other.holds && other.literal.isStrict) return equals(other.literal.value, one.literal) !== one.holds;
  if (one.literal.isStrict || other.literal.isStrict) return false;
  return one.holds === other.holds ? one.holds && isNeverLooselyBoth(one.literal.value, other.literal.value)
    : one.literal.value === other.literal.value || isNullish(one.literal.value) && isNullish(other.literal.value);
}

function equals(value: unknown, literal: Literal): boolean {
  if (value === literal.value || literal.isStrict) return value === literal.value;
  if (isNullish(value) || isNullish(literal.value)) return isNullish(value) && isNullish(literal.value);
  return typeof value !== typeof literal.value && Number(value) === Number(literal.value);
}

function isNeverLooselyBoth(one: unknown, other: unknown): boolean {
  return isNullish(one) !== isNullish(other) || typeof one === typeof other && Number(one) !== Number(other);
}

function isNullish(value: unknown): boolean {
  return value == null;
}

function factsIn(test: Node, holds: boolean, source: SourceCode): readonly Fact[] {
  const node = unwrapExpression(test);
  if (node.type === "UnaryExpression" && node.operator === "!") return factsIn(node.argument, !holds, source);
  if (node.type === "LogicalExpression" && node.operator === (holds ? "&&" : "||")) {
    return [...factsIn(node.left, holds, source), ...factsIn(node.right, holds, source)];
  }
  const [comparison] = node.type === "BinaryExpression" ? /^[!=]==?$/u.exec(node.operator) ?? [] : [];
  if (node.type !== "BinaryExpression" || comparison === undefined) return [{ text: source.getText(node), holds }];
  const isStrict = comparison.length === 3;
  const isEqual = holds === comparison.startsWith("=");
  const left = unwrapExpression(node.left);
  const right = unwrapExpression(node.right);
  for (const [side, literal] of [[left, literalOf(right)], [right, literalOf(left)]] as const) {
    if (literal !== null) return [{ text: source.getText(side), holds: isEqual, literal: { value: literal.value, isStrict } }];
  }
  return [{ text: [left, right].map((side) => source.getText(side)).sort().join(isStrict ? " === " : " == "), holds: isEqual }];
}

function literalOf(node: Node): Pick<Literal, "value"> | null {
  if (node.type === "Identifier" && node.name === "undefined") return { value: undefined };
  if (node.type === "Literal") return "regex" in node ? null : { value: node.value };
  if (node.type !== "UnaryExpression" || node.operator !== "-" && node.operator !== "+") return null;
  const number = unwrapExpression(node.argument);
  return number.type === "Literal" && typeof number.value === "number" ? { value: node.operator === "-" ? -number.value : number.value } : null;
}
