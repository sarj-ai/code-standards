/**
 * @fileoverview _analytics-props — find the property object of an analytics call.
 *
 * Shared by the analytics property checks. A call is analytics when its callee name (a plain
 * identifier, or the property of a member call) matches a configurable pattern; its property
 * object is the last object literal among the arguments.
 */

import type { ESTree, Node, ObjectPropertyNode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { getPropertyName } from "../utils/static-string.js";

export const DEFAULT_ANALYTICS_CALLEES = String.raw`^(?:track[A-Z]\w*|track|capture|logEvent)$`;

/** With the default callee pattern a member call also needs an analytics-looking receiver, so `camera.capture()` is not an event. */
const ANALYTICS_RECEIVER = /analytics|posthog|mixpanel|segment|amplitude|telemetry|tracker|tracking|metrics|rudder|heap|events?$|^(?:ph|mp|ga|gtag|logger)$/iu;
/** `trackById` and `trackByIndex` are list-rendering helpers, not events. */
const NOT_AN_EVENT = /^track(?:By[A-Z]|Id$)/u;

export function compileAnalyticsCallees(pattern: string | undefined): RegExp {
  try {
    return new RegExp(pattern ?? DEFAULT_ANALYTICS_CALLEES, "u");
  } catch {
    return new RegExp(DEFAULT_ANALYTICS_CALLEES, "u");
  }
}

/** The object literals carrying the event properties (the last object argument and its nested `properties`), empty when the call is not an analytics call. */
export function analyticsProps(node: ESTree.CallExpression, callees: RegExp): ESTree.ObjectExpression[] {
  const name = calleeName(node);
  const receiverMissing = callees.source === DEFAULT_ANALYTICS_CALLEES && !hasAnalyticsReceiver(node);
  if (name === null || !callees.test(name) || NOT_AN_EVENT.test(name) || receiverMissing) return [];
  for (const argument of [...node.arguments].reverse()) {
    const value: Node = unwrapExpression(argument);
    if (value.type !== "ObjectExpression") continue;
    const nested = namedProps(value).find(({ key }) => key === "properties" || key === "props");
    const inner = nested === undefined ? null : unwrapExpression(nested.property.value);
    return inner?.type === "ObjectExpression" ? [value, inner] : [value];
  }
  return [];
}

function hasAnalyticsReceiver(node: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return true;
  let receiver: Node = unwrapExpression(callee.object);
  while (receiver.type === "CallExpression") receiver = unwrapExpression(receiver.callee);
  const name = receiver.type === "Identifier" ? receiver.name : receiver.type === "MemberExpression" ? getPropertyName(receiver) : null;
  return name === null ? receiver.type === "ThisExpression" : ANALYTICS_RECEIVER.test(name);
}

function calleeName(node: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

export interface PropEntry {
  readonly property: ObjectPropertyNode;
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
