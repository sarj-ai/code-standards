/**
 * @fileoverview _analytics-props — find the property object of an analytics call.
 *
 * Shared by the analytics property checks. A call is analytics when its callee name (a plain
 * identifier, or the property of a member call) matches a configurable pattern; its property
 * object is the last object literal among the arguments.
 */

import type { ESTree, Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { getPropertyName } from "../utils/static-string.js";

export const DEFAULT_ANALYTICS_CALLEES = String.raw`^(?:track[A-Z]\w*|track|capture)$`;

export function compileAnalyticsCallees(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_ANALYTICS_CALLEES, "u");
  } catch {
    return new RegExp(DEFAULT_ANALYTICS_CALLEES, "u");
  }
}

/** The object literal carrying the event properties, or null when the call is not an analytics call. */
export function analyticsProps(node: ESTree.CallExpression, callees: RegExp): ESTree.ObjectExpression | null {
  const name = calleeName(node);
  if (name === null || !callees.test(name)) return null;
  for (const argument of [...node.arguments].reverse()) {
    const value: Node = unwrapExpression(argument);
    if (value.type === "ObjectExpression") return value;
  }
  return null;
}

function calleeName(node: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

export interface PropEntry {
  readonly property: ESTree.ObjectProperty;
  readonly key: string;
}

/** The statically named properties of an object literal. */
export function namedProps(object: ESTree.ObjectExpression): PropEntry[] {
  const entries: PropEntry[] = [];
  for (const property of object.properties) {
    if (property.type !== "Property") continue;
    const key = getPropertyName(property);
    if (key !== null) entries.push({ property, key });
  }
  return entries;
}
