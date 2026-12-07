/** @fileoverview _type-shapes-closed-string — Find literal dispatch of explicitly open string bindings. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

interface Comparison {
  readonly binding: TsVariable;
  readonly literal: string;
}

function openString(node: Node, source: SourceCode): TsVariable | null {
  const value = unwrapExpression(node);
  if (value.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(value), value.name);
  const definition = binding?.defs[0];
  const owner = enclosingFunction(value);
  if (binding?.defs.length !== 1 ||
    (definition?.type !== "Variable" && definition?.type !== "Parameter") ||
    definition.name.type !== "Identifier" || definition.name.typeAnnotation?.typeAnnotation.type !== "TSStringKeyword" ||
    definition.name.optional || owner === null || enclosingFunction(definition.name) !== owner) return null;
  return stableValueBinding(binding) ? binding : null;
}

function terminal(statement: ESTree.Statement | undefined): ESTree.Statement | undefined {
  let current = statement;
  while (current?.type === "BlockStatement" && current.body.length === 1) current = current.body[0];
  return current;
}

export function closedStringGuards(node: ESTree.BlockStatement, source: SourceCode): readonly [TsVariable, Node][] {
  const found: [TsVariable, Node][] = [];
  const literals = new Set<string>();
  let binding: TsVariable | null = null;
  for (const statement of node.body) {
    const comparison = terminalComparison(statement, source);
    if (comparison === null) {
      if (binding !== null && literals.size >= 2 && closedFallback(statement)) found.push([binding, statement]);
      binding = null;
      literals.clear();
      continue;
    }
    if (comparison.binding !== binding) literals.clear();
    binding = comparison.binding;
    literals.add(comparison.literal);
  }
  return found;
}

function terminalComparison(node: ESTree.Statement, source: SourceCode): Comparison | null {
  if (node.type !== "IfStatement" || node.alternate !== null || !terminalBranch(node.consequent)) return null;
  return equality(node.test, source);
}

function terminalBranch(statement: ESTree.Statement): boolean {
  const ending = terminal(statement);
  return ending?.type === "ReturnStatement" || ending?.type === "ThrowStatement";
}

function equality(test: Node, source: SourceCode): Comparison | null {
  const value = unwrapExpression(test);
  if (value.type !== "BinaryExpression" || value.operator !== "===") return null;
  const right = staticString(value.right);
  const literal = right ?? staticString(value.left);
  const binding = openString(right === null ? value.right : value.left, source);
  return binding === null || literal === null ? null : { binding, literal };
}

function closedFallback(statement: ESTree.Statement | undefined): boolean {
  return terminal(statement)?.type === "ThrowStatement";
}

export function closedStringSwitch(node: ESTree.SwitchStatement, source: SourceCode): TsVariable | null {
  const binding = openString(node.discriminant, source);
  if (binding === null) return null;
  const literals = new Set<string>();
  let fallback = false;
  for (const branch of node.cases) {
    if (branch.test === null) {
      fallback = branch.consequent.length === 1 && closedFallback(branch.consequent[0]);
      continue;
    }
    const literal = staticString(branch.test);
    if (literal === null) return null;
    literals.add(literal);
  }
  return literals.size >= 2 && fallback ? binding : null;
}




export function closedStringMembership(node: ESTree.IfStatement, source: SourceCode): TsVariable | null {
  if (!closedFallback(node.consequent)) return null;
  const condition = unwrapExpression(node.test);
  if (condition.type !== "UnaryExpression" || condition.operator !== "!") return null;
  const call = unwrapExpression(condition.argument);
  if (call.type !== "CallExpression" || call.optional || call.arguments.length !== 1) return null;
  const parameter = call.arguments[0];
  const callee = unwrapExpression(call.callee);
  if (parameter === undefined || callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "includes")
    return null;
  const options = unwrapExpression(callee.object);
  if (options.type !== "ArrayExpression") return null;
  const values = new Set(options.elements.map(staticString));
  return values.size >= 2 && !values.has(null) ? openString(parameter, source) : null;
}
