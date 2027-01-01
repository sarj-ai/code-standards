/** @fileoverview _zod-refinement — shared AST helpers for Zod object refinement rules. */

import type { Node, SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { zodFactory } from "./_zod-schema.js";

export function isAbsentLiteral(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") return value.name === "undefined";
  if (value.type === "Literal") return value.value === null && !("regex" in value && value.regex !== undefined);
  return value.type === "UnaryExpression" && value.operator === "void";
}

/** Whether a branch only reports issues through the refinement context (and may return). */
export function onlyAddsIssues(statement: Node, context: string): boolean {
  const statements = statement.type === "BlockStatement" ? statement.body : [statement];
  let reports = false;
  for (const entry of statements) {
    if (entry.type === "ReturnStatement" && entry.argument === null) continue;
    if (entry.type !== "ExpressionStatement" || entry.expression.type !== "CallExpression") return false;
    const callee = unwrapExpression(entry.expression.callee);
    if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "addIssue") return false;
    const object = unwrapExpression(callee.object);
    if (object.type !== "Identifier" || object.name !== context) return false;
    reports = true;
  }
  return reports;
}

/** Whether the chain around `refinement`, or the `const` it initializes, is an option of a `z.discriminatedUnion`. */
export function isDiscriminatedOption(refinement: Node, source: SourceCode): boolean {
  let schema = outerExpression(refinement);
  let parent = parentOf(schema);
  while ((parent?.type === "MemberExpression" && parent.object === schema) || (parent?.type === "CallExpression" && parent.callee === schema)) {
    schema = outerExpression(parent);
    parent = parentOf(schema);
  }
  if (isOptionSlot(schema, source)) return true;
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(parent), parent.id.name);
  return variable?.references.some(({ identifier }) => isOptionSlot(outerExpression(identifier), source)) ?? false;
}

function isOptionSlot(node: Node, source: SourceCode): boolean {
  const options = parentOf(node);
  if (options?.type !== "ArrayExpression") return false;
  const list = outerExpression(options);
  const call = parentOf(list);
  return call?.type === "CallExpression" && call.arguments[1] === list && zodFactory(call.callee, source) === "discriminatedUnion";
}
