/** @fileoverview branch-facts — what has to hold for a statement to run, and whether two statements exclude each other. */

import type { Node, SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "./ast.js";

/** A test that is true or false, with both sides when it is a comparison. */
interface Fact {
  readonly text: string;
  readonly holds: boolean;
  readonly sides: readonly Side[];
}

interface Side {
  readonly text: string;
  readonly isLiteral: boolean;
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
  return facts.some((fact) => others.some((other) => fact.text === other.text ? fact.holds !== other.holds
    : fact.holds && other.holds && equalsOtherLiteral(fact.sides, other.sides)));
}

function equalsOtherLiteral(sides: readonly Side[], others: readonly Side[]): boolean {
  return sides.some((side, index) => others.some((other, otherIndex) => side.text === other.text &&
    sides[1 - index]?.isLiteral === true && others[1 - otherIndex]?.isLiteral === true));
}

function factsIn(test: Node, holds: boolean, source: SourceCode): readonly Fact[] {
  const node = unwrapExpression(test);
  if (node.type === "UnaryExpression" && node.operator === "!") return factsIn(node.argument, !holds, source);
  if (node.type === "LogicalExpression" && node.operator === (holds ? "&&" : "||")) {
    return [...factsIn(node.left, holds, source), ...factsIn(node.right, holds, source)];
  }
  if (node.type !== "BinaryExpression" || node.operator !== "===" && node.operator !== "!==") return [{ text: source.getText(node), holds, sides: [] }];
  const sides = [sideOf(node.left, source), sideOf(node.right, source)];
  return [{ text: sides.map(({ text }) => text).sort().join(" === "), holds: holds === (node.operator === "==="), sides }];
}

function sideOf(side: Node, source: SourceCode): Side {
  const node = unwrapExpression(side);
  const isLiteral = node.type === "Literal";
  return { text: isLiteral && typeof node.value === "string" ? JSON.stringify(node.value) : source.getText(node), isLiteral };
}
