/** @fileoverview is-seconds-value — Recognize milliseconds that an expression turns into seconds. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { isErasedExpression } from "./ast.js";
import { isUnshadowedGlobal, staticPropertyName } from "./static-string.js";

const MS_PER_SECOND = 1000;
const ROUNDING: ReadonlySet<string> = new Set(["ceil", "floor", "round", "trunc"]);
/** Not `totalVMs` or `costPerMs`. */
const NAMED_MILLISECONDS = /(?:^ms|[a-z\d]Ms|_ms|_MS|millis|milliseconds)$/u;
const RATE = /per_?m(?:illi)?s(?:econds)?$/iu;
const CONSTANT = /^[A-Z][A-Z\d_]*$/u;
/** Global functions that count milliseconds. */
const CLOCKS: ReadonlySet<string> = new Set(["Date.now", "Date.parse", "performance.now"]);

/** Whether the value is a number of seconds: milliseconds that the expression divides down. */
export function isSecondsValue(value: Node, source: SourceCode): boolean {
  if (isErasedExpression(value)) {
    const isPlain = !("typeAnnotation" in value) || value.typeAnnotation.type === "TSNumberKeyword";
    return isPlain && isSecondsValue(value.expression, source);
  }
  if (value.type === "CallExpression") {
    const [rounded] = value.arguments;
    return rounded !== undefined && isRounding(value, source) && isSecondsValue(rounded, source);
  }
  if (value.type !== "BinaryExpression") return false;
  if (isSum(value.operator)) return isOffset(value.right) && isSecondsValue(value.left, source);
  return value.operator === "/" && isThousand(value.right) && isMilliseconds(value.left, source);
}

function isMilliseconds(value: Node, source: SourceCode): boolean {
  if (isErasedExpression(value)) return isMilliseconds(value.expression, source);
  if (value.type === "Identifier") return namesMilliseconds(value.name);
  if (value.type === "MemberExpression") return namesMilliseconds(staticPropertyName(value, source) ?? "");
  if (value.type === "BinaryExpression") return isSum(value.operator) && (isMilliseconds(value.left, source) || isMilliseconds(value.right, source));
  return value.type === "CallExpression" && readsClock(value, source);
}

function readsClock({ callee }: ESTree.CallExpression, source: SourceCode): boolean {
  if (callee.type !== "MemberExpression") return false;
  const method = staticPropertyName(callee, source) ?? "";
  return method === "getTime" || callee.object.type === "Identifier" && CLOCKS.has(`${callee.object.name}.${method}`) &&
    isUnshadowedGlobal(source, callee.object);
}

function isRounding({ callee }: ESTree.CallExpression, source: SourceCode): boolean {
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Math" &&
    isUnshadowedGlobal(source, callee.object) && ROUNDING.has(staticPropertyName(callee, source) ?? "");
}

function isSum(operator: ESTree.BinaryExpression["operator"]): boolean {
  return operator === "+" || operator === "-";
}

// What people add to a number of seconds: `+ 3600`, `+ 60 * 60` or `+ LIFETIME`. Anything else could be a text or a count.
function isOffset(value: Node): boolean {
  if (value.type === "Identifier") return CONSTANT.test(value.name) && !namesMilliseconds(value.name);
  if (value.type === "BinaryExpression") return value.operator === "*" && isOffset(value.right) && isOffset(value.left);
  return value.type === "Literal" && typeof value.value === "number";
}

function isThousand(value: Node): boolean {
  return value.type === "Literal" && value.value === MS_PER_SECOND ||
    value.type === "Identifier" && /^(?:ms|millis|milliseconds)_?per_?second$/iu.test(value.name);
}

function namesMilliseconds(name: string): boolean {
  return NAMED_MILLISECONDS.test(name) && !RATE.test(name);
}
