/** @fileoverview no-stuck-busy-flag — reset a React busy flag in `finally` when the awaited work can reject. */

import type { Context, ESTree, Node } from "../types.js";
import { defineRule } from "../types.js";
import { forEachOwnAstChild, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { callSettles, contains, isTimerDelay, rethrows } from "./_settling-helper.js";

const NAME = "no-stuck-busy-flag";
const SETTER = /^set[A-Z]/;

function flagWrite(statement: Node, setter: string): boolean | null {
  if (statement.type !== "ExpressionStatement") return null;
  const call = unwrapExpression(statement.expression);
  if (call.type !== "CallExpression" || call.callee.type !== "Identifier" || call.callee.name !== setter || call.arguments.length !== 1) return null;
  const [value] = call.arguments;
  return value?.type === "Literal" && typeof value.value === "boolean" ? value.value : null;
}

function resets(node: Node | null | undefined, setter: string): boolean {
  return node != null && contains(node, (child) => flagWrite(child, setter) === false);
}

/** An `await` that can reject past the statement list, so the reset after it is skipped. */
function rejectingAwait(statement: Node, setter: string, context: Context): boolean {
  if (statement.type === "TryStatement") {
    return (rethrows(statement.handler) && !resets(statement.handler, setter) && !resets(statement.finalizer, setter) &&
      rejectingAwait(statement.block, setter, context));
  }
  if (statement.type === "AwaitExpression" && !settles(statement.argument, context)) return true;
  return forEachOwnAstChild(statement, (child) => !isFunction(child) && rejectingAwait(child, setter, context));
}

function settles(argument: Node, context: Context): boolean {
  const awaited = unwrapExpression(argument);
  if (awaited.type === "NewExpression") return isTimerDelay(awaited);
  if (awaited.type !== "CallExpression") return false;
  const callee = unwrapExpression(awaited.callee);
  if (callee.type === "MemberExpression" && callee.property.type === "Identifier" &&
    (callee.property.name === "catch" || callee.property.name === "allSettled" || (callee.property.name === "then" && awaited.arguments.length === 2))) return true;
  return awaited.arguments.some((value) => isFunction(value)) || settlingFunction(awaited, context) ||
    callSettles(awaited, context.filename, context.sourceCode);
}

/** A same-module function that catches without rethrowing somewhere in its body may settle instead of rejecting. */
function settlingFunction(call: ESTree.CallExpression, context: Context): boolean {
  if (call.callee.type !== "Identifier") return false;
  const binding = findVariable(context.sourceCode.getScope(call), call.callee.name)?.defs[0];
  const definition = binding?.type === "Parameter" ? null : binding?.node;
  const body = definition?.type === "FunctionDeclaration" ? definition.body
    : definition?.type === "VariableDeclarator" ? definition.init : null;
  return body != null &&
    contains(body, (child) => child.type === "TryStatement" && !rethrows(child.handler), "all-functions");
}

/** Whether an enclosing `try` already resets the flag on the rejection path. */
function resetByEnclosingTry(node: Node, setter: string): boolean {
  let child = node;
  for (let current = parentOf(node); current !== null && !isFunction(current); current = parentOf(current)) {
    if (current.type === "TryStatement" && current.block === child &&
      (!rethrows(current.handler) || resets(current.handler, setter) || resets(current.finalizer, setter))) return true;
    child = current;
  }
  return false;
}

function isStateSetter(identifier: ESTree.IdentifierReference, context: Context): boolean {
  const definition = findVariable(context.sourceCode.getScope(identifier), identifier.name)?.defs[0]?.node;
  if (definition?.type !== "VariableDeclarator" || definition.id.type !== "ArrayPattern") return false;
  const second = definition.id.elements[1];
  const init = definition.init === null || definition.init === undefined ? null : unwrapExpression(definition.init);
  if (second?.type !== "Identifier" || second.name !== identifier.name || init?.type !== "CallExpression") return false;
  const callee = unwrapExpression(init.callee);
  return (callee.type === "Identifier" && callee.name === "useState") ||
    (callee.type === "MemberExpression" && callee.property.type === "Identifier" && callee.property.name === "useState");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Reset a React busy flag in `finally` when the awaited work between the set and the reset can reject.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      stuckFlag: "`{{setter}}(false)` runs only when the `await` above it resolves, so a rejection leaves the flag stuck at `true`. Wrap the awaited work in `try { … } finally { {{setter}}(false); }`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      ExpressionStatement(node) {
        const call = unwrapExpression(node.expression);
        if (call.type !== "CallExpression" || call.callee.type !== "Identifier" || !SETTER.test(call.callee.name)) return;
        const setter = call.callee.name;
        if (flagWrite(node, setter) !== true) return;
        const scope = enclosingBlockStatement(node, setter);
        if (scope === null || !isStateSetter(call.callee, context) || resetByEnclosingTry(node, setter) ||
          !hasStuckResetAfter(scope, setter, context)) return;
        context.report({ node, messageId: "stuckFlag", data: { setter } });
      },
    };
  },
});

interface FlagScope {
  readonly block: ESTree.BlockStatement;
  readonly statement: ESTree.Statement;
  readonly prefix: readonly ESTree.Statement[];
}

// Finds the statement list where `setBusy(true)` remains active, lifting out of a falling-through `if` branch.
function enclosingBlockStatement(node: ESTree.ExpressionStatement, setter: string): FlagScope | null {
  const parent = parentOf(node);
  if (parent?.type === "BlockStatement") {
    const trailing = parent.body.slice(parent.body.indexOf(node) + 1);
    const outer = trailing.some((statement) => resets(statement, setter) || alwaysExits(statement))
      ? null
      : outerIfBlock(parent, trailing);
    return outer ?? { block: parent, statement: node, prefix: [] };
  }
  return parent?.type === "IfStatement" && (parent.consequent === node || parent.alternate === node)
    ? outerIfBlock(node, [])
    : null;
}

function outerIfBlock(branch: ESTree.Statement, prefix: readonly ESTree.Statement[]): FlagScope | null {
  let current: ESTree.Statement = branch;
  let parent = parentOf(current);
  while (parent?.type === "IfStatement" && (parent.consequent === current || parent.alternate === current)) {
    current = parent;
    parent = parentOf(current);
  }
  return current !== branch && parent?.type === "BlockStatement" ? { block: parent, statement: current, prefix } : null;
}

function alwaysExits(statement: Node): boolean {
  switch (statement.type) {
    case "ReturnStatement":
    case "ThrowStatement":
    case "BreakStatement":
    case "ContinueStatement":
      return true;
    case "BlockStatement":
      return statement.body.some(alwaysExits);
    case "IfStatement":
      return alwaysExits(statement.consequent) && statement.alternate !== null && alwaysExits(statement.alternate);
    default:
      return false;
  }
}

function hasStuckResetAfter({ block, statement, prefix }: FlagScope, setter: string, context: Context): boolean {
  const statements = block.body;
  const index = statements.indexOf(statement);
  let sawRejectingAwait = prefix.some((entry) => rejectingAwait(entry, setter, context));
  for (let position = index + 1; position < statements.length; position += 1) {
    const entry = statements[position];
    if (entry === undefined) continue;
    if (flagWrite(entry, setter) === false) return sawRejectingAwait;
    if (rejectingAwait(entry, setter, context)) sawRejectingAwait = true;
  }
  return false;
}
