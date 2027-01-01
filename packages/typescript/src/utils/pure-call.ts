/** @fileoverview pure-call — calls of built-in functions that change nothing and give the same answer every time. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { forEachAstChild, isFunction, unwrapExpression } from "./ast.js";
import { localValue } from "./stable-value-binding.js";
import { getPropertyName, isUnshadowedGlobal } from "./static-string.js";

const CALLBACK_METHODS: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flatMap", "map", "reduce", "reduceRight", "some", "toSorted",
]);
const READ_METHODS: ReadonlySet<string> = new Set([
  "at", "charAt", "charCodeAt", "codePointAt", "concat", "endsWith", "flat", "getDate", "getDay",
  "getFullYear", "getHours", "getMinutes", "getMonth", "getTime", "getUTCDate", "getUTCDay", "getUTCFullYear", "getUTCHours",
  "getUTCMonth", "has", "includes", "indexOf", "join", "lastIndexOf", "localeCompare", "normalize", "padEnd",
  "padStart", "repeat", "slice", "split", "startsWith", "substring", "toFixed", "toISOString", "toLocaleDateString",
  "toLocaleLowerCase", "toLocaleString", "toLocaleTimeString", "toLocaleUpperCase", "toLowerCase", "toReversed", "toString",
  "toUpperCase", "trim", "trimEnd", "trimStart",
]);
const GLOBAL_FUNCTIONS: ReadonlySet<string> = new Set([
  "BigInt", "Boolean", "Number", "String", "decodeURIComponent", "encodeURIComponent", "isFinite", "isNaN", "parseFloat", "parseInt",
]);
const GLOBAL_METHODS: Readonly<Partial<Record<string, ReadonlySet<string>>>> = {
  Array: new Set(["isArray"]),
  Date: new Set(["UTC", "parse"]),
  Math: new Set(["abs", "ceil", "floor", "hypot", "log", "log10", "log2", "max", "min", "pow", "round", "sign", "sqrt", "trunc"]),
  Number: new Set(["isFinite", "isInteger", "isNaN", "isSafeInteger", "parseFloat", "parseInt"]),
  Object: new Set(["entries", "fromEntries", "hasOwn", "is", "keys", "values"]),
};
const VALUES: ReadonlySet<string> = new Set(["Infinity", "NaN", "undefined"]);
const CONSTRUCTORS: ReadonlySet<string> = new Set(["Date", "Map", "Set"]);
const EFFECTS: ReadonlySet<string> = new Set([
  "AssignmentExpression", "AwaitExpression", "ImportExpression", "TaggedTemplateExpression", "UpdateExpression", "YieldExpression",
]);

/** Whether `name` is a global that a pure expression can read. */
export function isReadableGlobal(name: string): boolean {
  return GLOBAL_FUNCTIONS.has(name) || CONSTRUCTORS.has(name) || VALUES.has(name) || Object.hasOwn(GLOBAL_METHODS, name);
}

/** Whether evaluating `node` only reads, with built-in calls and inline callbacks, and gives the same answer while what it reads stays the same. */
export function isPure(node: Node, source: SourceCode): boolean {
  const hasEffect = EFFECTS.has(node.type) || node.type === "UnaryExpression" && node.operator === "delete" ||
    isFunction(node) && (node.async || node.generator) ||
    (node.type === "CallExpression" || node.type === "NewExpression") && !isBuiltInRead(node, source);
  return !hasEffect && !forEachAstChild(node, source.visitorKeys, (child) => !isPure(child, source));
}

/** Whether the call itself is a built-in one that only reads. Its arguments and receiver are not judged. */
export function isBuiltInRead(node: ESTree.CallExpression | ESTree.NewExpression, source: SourceCode): boolean {
  const callee = unwrapExpression(node.callee);
  if (node.type === "NewExpression") {
    return callee.type === "Identifier" && CONSTRUCTORS.has(callee.name) && isUnshadowedGlobal(source, callee) &&
      (callee.name !== "Date" || node.arguments.length > 0);
  }
  if (callee.type === "Identifier") return GLOBAL_FUNCTIONS.has(callee.name) && isUnshadowedGlobal(source, callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee) ?? "";
  const object = unwrapExpression(callee.object);
  if (object.type === "Identifier" && isUnshadowedGlobal(source, object) && Object.hasOwn(GLOBAL_METHODS, object.name)) {
    return GLOBAL_METHODS[object.name]?.has(method) === true;
  }
  if (object.type === "ThisExpression" || object.type === "Super") return false;
  if (method === "test") return isStatelessPattern(object, source);
  return READ_METHODS.has(method) || CALLBACK_METHODS.has(method) && node.arguments.slice(0, 1).every((callback) => isInlineOrGlobal(callback, source));
}

/** A `g` or `y` pattern remembers where it stopped. */
function isStatelessPattern(node: Node, source: SourceCode): boolean {
  const pattern = node.type === "Identifier" ? localValue(source, node) : node;
  return pattern?.type === "Literal" && "regex" in pattern && !/[gy]/u.test(pattern.regex.flags);
}

function isInlineOrGlobal(callback: Node, source: SourceCode): boolean {
  return isFunction(callback) || callback.type === "Identifier" && GLOBAL_FUNCTIONS.has(callback.name) && isUnshadowedGlobal(source, callback);
}
