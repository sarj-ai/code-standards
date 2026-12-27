/** @fileoverview no-stuck-busy-flag — reset a React busy flag in `finally` when the awaited work can reject. */

import type { Context, ESTree, Node } from "../types.js";
import { defineRule } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-stuck-busy-flag";
const SETTER = /^set[A-Z]/;

function isFunction(node: Node): boolean {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration";
}

function flagWrite(statement: Node, setter: string): boolean | null {
  if (statement.type !== "ExpressionStatement") return null;
  const call = unwrapExpression(statement.expression);
  if (call.type !== "CallExpression" || call.callee.type !== "Identifier" || call.callee.name !== setter || call.arguments.length !== 1) return null;
  const [value] = call.arguments;
  return value?.type === "Literal" && typeof value.value === "boolean" ? value.value : null;
}

function contains(node: Node, found: (child: Node) => boolean, scope: "current-function" | "all-functions" = "current-function"): boolean {
  if (found(node)) return true;
  return forEachOwnAstChild(node, (child) => (scope === "all-functions" || !isFunction(child)) && contains(child, found, scope));
}

function resets(node: Node | null | undefined, setter: string): boolean {
  return node != null && contains(node, (child) => flagWrite(child, setter) === false);
}

function rethrows(handler: ESTree.CatchClause | null): boolean {
  return handler === null || contains(handler.body, (child) => child.type === "ThrowStatement");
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
  return awaited.arguments.some((value) => isFunction(value)) || settlingFunction(awaited, context);
}

/** `new Promise((resolve) => setTimeout(resolve, ms))` has no path to a rejection. */
function isTimerDelay(node: ESTree.NewExpression): boolean {
  const [executor] = node.arguments;
  if (node.callee.type !== "Identifier" || node.callee.name !== "Promise" ||
    (executor?.type !== "ArrowFunctionExpression" && executor?.type !== "FunctionExpression")) return false;
  const [resolve, reject] = executor.params;
  const statement = executor.body?.type === "BlockStatement" && executor.body.body.length === 1 ? executor.body.body[0] : executor.body;
  const timer = statement?.type === "ExpressionStatement" ? statement.expression : statement;
  if (resolve?.type !== "Identifier" || reject !== undefined || timer?.type !== "CallExpression") return false;
  const [callback] = timer.arguments;
  return timer.callee.type === "Identifier" && timer.callee.name === "setTimeout" &&
    callback?.type === "Identifier" && callback.name === resolve.name;
}

/** A same-module function that catches without rethrowing somewhere in its body may settle instead of rejecting. */
function settlingFunction(call: ESTree.CallExpression, context: Context): boolean {
  if (call.callee.type !== "Identifier") return false;
  const definition = findVariable(context.sourceCode.getScope(call), call.callee.name)?.defs[0]?.node;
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
        const block = parentOf(node);
        if (flagWrite(node, setter) !== true || block?.type !== "BlockStatement") return;
        const statements = block.body;
        const index = statements.indexOf(node);
        const reset = statements.findIndex((statement, position) => position > index && flagWrite(statement, setter) === false);
        if (reset === -1 || !isStateSetter(call.callee, context) || resetByEnclosingTry(node, setter) ||
          !statements.slice(index + 1, reset).some((statement) => rejectingAwait(statement, setter, context))) return;
        context.report({ node, messageId: "stuckFlag", data: { setter } });
      },
    };
  },
});
