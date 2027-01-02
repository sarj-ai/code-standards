/** @fileoverview is-percentage — Recognize a fraction that an expression multiplies by 100. */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { isErasedExpression } from "./ast.js";
import { behindConstants } from "./stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal } from "./static-string.js";

const PERCENT = 100;
const ROUNDING_ERROR = 1e-9;
const ROUNDING: ReadonlySet<string> = new Set(["ceil", "floor", "max", "min", "round", "trunc"]);
/** Constants that other files declare. */
const NAMED_HUNDRED = /^(?:(?:ONE_)?HUNDRED(?:_PERCENT)?|PERCENT(?:_(?:SCALE|FACTOR|MULTIPLIER))?)$/u;

/** A product of numbers and unknown values, such as `(done / total) * 100`. */
interface Scaled {
  /** The product of its numbers. */
  readonly factor: number;
  /** `constant`: only numbers. `quotient`: one unknown value divided by another. */
  readonly kind: "constant" | "quotient" | "value";
}

const UNKNOWN: Scaled = { factor: 1, kind: "value" };

/** Whether the value is a fraction times 100, also when it is rounded, limited or formatted afterwards. */
export function isPercentage(value: Node, source: SourceCode): boolean {
  return isHundredfold(scaled(value, source));
}

function isHundredfold({ factor, kind }: Scaled): boolean {
  return kind === "quotient" && Math.abs(factor - PERCENT) < ROUNDING_ERROR;
}

function scaled(value: Node, source: SourceCode): Scaled {
  if (isErasedExpression(value)) return scaled(value.expression, source);
  switch (value.type) {
    case "Literal":
      return typeof value.value === "number" ? { factor: value.value, kind: "constant" } : UNKNOWN;
    case "Identifier":
      return constant(value, source);
    case "BinaryExpression":
      return combined(value, source);
    case "ConditionalExpression":
      return either([value.consequent, value.alternate], source);
    case "LogicalExpression":
      return either([value.left, value.right], source);
    case "CallExpression":
      return called(value, source);
    default:
      return UNKNOWN;
  }
}

function constant(name: Identifier, source: SourceCode): Scaled {
  const value = behindConstants(name, source);
  if (value.type === "Literal" && typeof value.value === "number") return { factor: value.value, kind: "constant" };
  return value === name && NAMED_HUNDRED.test(name.name) ? { factor: PERCENT, kind: "constant" } : UNKNOWN;
}

function combined({ left, operator, right }: ESTree.BinaryExpression | ESTree.PrivateInExpression, source: SourceCode): Scaled {
  if (!["*", "+", "-", "/"].includes(operator)) return UNKNOWN;
  const first = scaled(left, source);
  const second = scaled(right, source);
  if (operator === "*") return { factor: first.factor * second.factor, kind: strongest(first, second) };
  if (operator === "/") {
    if (second.kind === "constant") return { factor: first.factor / second.factor, kind: first.kind };
    // `100 / seconds` is no part of a whole, and `fee / (percent / 100)` is the whole.
    return first.kind === "constant" || second.factor !== 1 ? UNKNOWN : { factor: first.factor, kind: "quotient" };
  }
  // `1 - missed / total` is still a fraction, and `100 - share * 100` a percentage.
  if (first.kind === "constant") return second;
  if (second.kind === "constant") return first;
  // In `price + extra / count` the quotient is a part of an amount.
  return first.kind === second.kind && first.factor === second.factor ? first : UNKNOWN;
}

function strongest(first: Scaled, second: Scaled): Scaled["kind"] {
  if (first.kind === "quotient" || second.kind === "quotient") return "quotient";
  return first.kind === "value" ? "value" : second.kind;
}

// The percentage among the possible results, if there is one: the others are fallbacks such as 0.
function either(results: readonly Node[], source: SourceCode): Scaled {
  const possible = results.map((result) => scaled(result, source));
  return possible.find(isHundredfold) ?? possible.find(({ kind }) => kind === "quotient") ?? UNKNOWN;
}

function called({ arguments: args, callee }: ESTree.CallExpression, source: SourceCode): Scaled {
  const [first] = args;
  if (callee.type === "Identifier") {
    return first !== undefined && ["Number", "parseFloat"].includes(callee.name) && isUnshadowedGlobal(source, callee) ? scaled(first, source) : UNKNOWN;
  }
  if (callee.type !== "MemberExpression") return UNKNOWN;
  const method = getPropertyName(callee) ?? "";
  if (method === "toFixed") return scaled(callee.object, source);
  const isMath = callee.object.type === "Identifier" && callee.object.name === "Math" && isUnshadowedGlobal(source, callee.object);
  return isMath && ROUNDING.has(method) ? either(args, source) : UNKNOWN;
}
