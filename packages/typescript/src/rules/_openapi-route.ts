/** @fileoverview _openapi-route — read what a local `createRoute` call declares. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { stableConstInitializer, stableFunctionDeclaration, writtenMember } from "../utils/stable-value-binding.js";
import { staticPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const MODULES: ReadonlySet<string> = new Set(["@hono/zod-openapi"]);
const ROUTE_FACTORY: ReadonlySet<string> = new Set(["createRoute"]);

/** An object literal, written in place or in a local constant whose properties are never assigned. */
export function objectLiteral(node: Node, source: SourceCode): ESTree.ObjectExpression | null {
  const value = unwrapExpression(node);
  if (value.type === "ObjectExpression") return value;
  if (value.type !== "Identifier") return null;
  const initializer = stableConstInitializer(source, value);
  if (initializer === null || initializer.variable.references.some(({ identifier }) => {
    const parent = parentOf(identifier);
    return parent?.type === "MemberExpression" && parent.object === identifier && writtenMember(parent);
  })) return null;
  const literal = unwrapExpression(initializer.value);
  return literal.type === "ObjectExpression" ? literal : null;
}

/** The value of the last property called `name`, or null when a later spread or computed key may replace it. */
export function propertyValue(object: ESTree.ObjectExpression, name: string, source: SourceCode): Node | null {
  for (const property of object.properties.toReversed()) {
    if (property.type !== "Property") return null;
    const key = staticPropertyName(property, source);
    if (key === null) return null;
    if (key === name) return property.value;
  }
  return null;
}

/** The options of a route, given as the `createRoute` call, a constant that holds it, or a member of a local object of routes. */
export function openApiRoute(route: Node, source: SourceCode): ESTree.ObjectExpression | null {
  const value = unwrapExpression(route);
  if (value.type === "Identifier") {
    const initializer = stableConstInitializer(source, value);
    return initializer === null ? null : openApiRoute(initializer.value, source);
  }
  if (value.type === "MemberExpression") {
    const routes = objectLiteral(value.object, source);
    const name = staticPropertyName(value, source);
    const member = routes === null || name === null ? null : propertyValue(routes, name, source);
    return member === null ? null : openApiRoute(member, source);
  }
  if (value.type !== "CallExpression") return null;
  const [argument] = value.arguments;
  if (argument === undefined || argument.type === "SpreadElement" ||
    !isImportedCall(source, value, ROUTE_FACTORY, MODULES) && !forwardsRoute(value.callee, source)) return null;
  return objectLiteral(argument, source);
}

/** The object literal that a property holds. */
export function propertyObject(object: ESTree.ObjectExpression, name: string, source: SourceCode): ESTree.ObjectExpression | null {
  const value = propertyValue(object, name, source);
  return value === null ? null : objectLiteral(value, source);
}

function forwardsRoute(callee: Node, source: SourceCode): boolean {
  // The function returns `createRoute({ ...route })` for its first parameter and leaves the request alone.
  const declaration = callee.type === "Identifier" ? stableFunctionDeclaration(source, callee) : null;
  const parameter = declaration?.params[0];
  const statement = declaration?.body?.body.length === 1 ? declaration.body.body[0] : undefined;
  if (parameter?.type !== "Identifier" || statement?.type !== "ReturnStatement" || statement.argument === null) return false;
  const call = unwrapExpression(statement.argument);
  if (call.type !== "CallExpression" || !isImportedCall(source, call, ROUTE_FACTORY, MODULES)) return false;
  const route = call.arguments[0];
  if (route?.type !== "ObjectExpression") return false;
  for (const property of route.properties.toReversed()) {
    if (property.type === "SpreadElement") return property.argument.type === "Identifier" && property.argument.name === parameter.name;
    const name = staticPropertyName(property, source);
    if (name === null || name === "request") return false;
  }
  return false;
}
