/**
 * @fileoverview _inherited-table — shared helpers for detecting null-prototype tables, prototype mutation, and `globalThis` references.
 */

import type { Node, SourceCode, TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { localValue } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";

export const NULL_PROTO_WRAPPER = /^(?:assign|defineProperties|defineProperty|freeze|preventExtensions|seal)$/u;
export const PRESERVING_KEY_METHOD = /^(?:filter|reverse|slice|sort|toReversed|toSorted)$/u;

/** Whether `node` refers to the unshadowed `globalThis` identifier. */
export function isGlobalThis(node: Node, source: SourceCode): boolean {
  return node.type === "Identifier" && node.name === "globalThis" && isUnshadowedGlobal(source, node);
}

/** Whether `node` refers to an unshadowed global identifier `name` or `globalThis.<name>`. */
export function isUnshadowedGlobalMember(node: Node, name: string, source: SourceCode): boolean {
  const value = unwrapChain(node);
  if (value.type === "Identifier") return value.name === name && isUnshadowedGlobal(source, value);
  return value.type === "MemberExpression" && getPropertyName(value) === name &&
    isGlobalThis(unwrapChain(value.object), source);
}

/** Whether `variable` is passed to `Object.setPrototypeOf` or `Reflect.setPrototypeOf` with a non-null prototype. */
export function hasPrototypeMutation(variable: TsVariable, source: SourceCode): boolean {
  return variable.references.some(({ identifier }) => {
    const arg = outerExpression(identifier);
    const call = parentOf(arg);
    if (call?.type !== "CallExpression" || call.arguments[0] !== arg) return false;
    const callee = unwrapChain(call.callee);
    if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "setPrototypeOf") return false;
    const isProtoSetter = isUnshadowedGlobalMember(callee.object, "Object", source) ||
      isUnshadowedGlobalMember(callee.object, "Reflect", source);
    if (!isProtoSetter) return false;
    const proto = call.arguments[1];
    return proto === undefined || proto.type === "SpreadElement" || !isNullLiteral(proto, source, new Set());
  });
}

/** Whether `node` provably evaluates to a null-prototype object (`Object.create(null)` or `{ __proto__: null }`). */
export function isNullPrototypeTable(node: Node, source: SourceCode): boolean {
  return checkNullPrototype(node, source, new Set());
}

function checkNullPrototype(node: Node, source: SourceCode, seen: Set<Node>): boolean {
  const value = unwrapChain(node);
  if (seen.has(value)) return false;
  seen.add(value);
  if (value.type === "Identifier") {
    const variable = findVariable(source.getScope(value), value.name);
    if (variable !== null && hasPrototypeMutation(variable, source)) return false;
    const initial = localValue(source, value);
    return initial !== null && checkNullPrototype(initial, source, seen);
  }
  if (value.type === "ObjectExpression") {
    // Only non-computed, non-shorthand `__proto__: null` sets a null prototype; `["__proto__"]: null` and `{ __proto__ }` define an own property.
    return value.properties.some((property) =>
      property.type === "Property" && !property.computed && property.kind === "init" && !property.shorthand &&
      ((property.key.type === "Identifier" && property.key.name === "__proto__") ||
        (property.key.type === "Literal" && property.key.value === "__proto__")) &&
      isNullLiteral(property.value, source, new Set()),
    );
  }
  if (value.type !== "CallExpression" || value.arguments.length === 0) return false;
  const callee = unwrapChain(value.callee);
  if (callee.type !== "MemberExpression" || !isUnshadowedGlobalMember(callee.object, "Object", source)) return false;
  const method = getPropertyName(callee);
  const first = value.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return false;
  if (method === "create") return isNullLiteral(first, source, new Set());
  return method !== null && NULL_PROTO_WRAPPER.test(method) && checkNullPrototype(first, source, seen);
}

function isNullLiteral(node: Node, source: SourceCode, seen: Set<Node>): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Literal") return value.raw === "null";
  if (value.type !== "Identifier" || seen.has(value)) return false;
  seen.add(value);
  const initial = localValue(source, value);
  return initial !== null && isNullLiteral(initial, source, seen);
}
