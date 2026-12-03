/**
 * @fileoverview no-client-server-action-error-inspection — a thrown Server Action error reaches the client as a redacted digest.
 *
 * In a `"use client"` module, a catch around a call to an imported Server Action that
 * reads the caught error's `message` or tests it with `instanceof` reads text and classes
 * the production runtime replaces. The action should return an `{ ok: false }` result.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { hasDirective, importBinding } from "./_import-binding.js";

const NAME = "no-client-server-action-error-inspection";
// The last path segment of the module names actions: `actions`, `user-actions`, `team.actions`, `actions.ts`.
const DEFAULT_ACTION_MODULES = String.raw`(?:^|/)(?:[\w.-]*[-.])?actions?(?:\.[cm]?[jt]sx?)?$`;

type Options = readonly [{ actionModules?: readonly string[] }];
type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

function isFunction(node: Node): node is FunctionNode {
  return node.type === "FunctionDeclaration" || node.type === "FunctionExpression" || node.type === "ArrowFunctionExpression";
}

function compilePatterns(patterns: readonly string[]): readonly RegExp[] {
  return patterns.flatMap((pattern) => {
    try {
      return [new RegExp(pattern, "u")];
    } catch {
      return [];
    }
  });
}

export default defineRule({
  meta: {
    defaultOptions: [{ actionModules: [DEFAULT_ACTION_MODULES] }],
    type: "problem",
    docs: { description: "Do not read a caught Server Action error's message or class in a client module.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        actionModules: {
          description: "Regular expressions matched against import specifiers that export Server Actions.",
          type: "array",
          items: { type: "string", minLength: 1 },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noServerActionErrorInspection: "A thrown Server Action error reaches the client as a generic digest, so `{{read}}` never sees the original. Return an `{ ok: false, ... }` result from the action and branch on it.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let modules: readonly RegExp[] = [];

    function isActionCall(node: Node): boolean {
      if (node.type !== "CallExpression") return false;
      const callee = unwrapExpression(node.callee);
      const root = callee.type === "MemberExpression" ? unwrapExpression(callee.object) : callee;
      if (root.type !== "Identifier") return false;
      const binding = importBinding(sourceCode, root);
      if (binding === null || !modules.some((pattern) => pattern.test(binding.source))) return false;
      return callee.type === "Identifier" ? binding.imported !== "*" : binding.imported === "*";
    }

    function containsActionCall(node: Node): boolean {
      if (isActionCall(node)) return true;
      return forEachOwnAstChild(node, (child) => !isFunction(child) && containsActionCall(child));
    }

    function reportReads(param: Node | null, body: Node): void {
      if (param?.type === "ObjectPattern") {
        const destructured = param.properties.find((property) => property.type === "Property" && getPropertyName(property) === "message" && !property.computed);
        if (destructured !== undefined) context.report({ node: destructured, messageId: "noServerActionErrorInspection", data: { read: "{ message }" } });
        return;
      }
      if (param?.type !== "Identifier") return;
      const variable = findVariable(sourceCode.getScope(body), param.name);
      for (const reference of variable?.references ?? []) {
        const read = errorRead(reference.identifier);
        if (read !== null) context.report({ node: read.node, messageId: "noServerActionErrorInspection", data: { read: read.label } });
      }
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        modules = compilePatterns(options.actionModules ?? [DEFAULT_ACTION_MODULES]);
        const file = { filename: context.filename, cwd: context.cwd };
        return hasDirective(sourceCode.ast, "use client") && !isTestFile(file) && !isGeneratedFile(file, sourceCode.text);
      },
      TryStatement(node: ESTree.TryStatement) {
        if (node.handler === null || !containsActionCall(node.block)) return;
        reportReads(node.handler.param, node.handler.body);
      },
      CallExpression(node: ESTree.CallExpression) {
        // `action(...).catch((error) => error.message)`
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "catch") return;
        const [handler] = node.arguments;
        if (handler === undefined || !isActionPromise(callee.object)) return;
        const callback = unwrapExpression(handler);
        if (callback.type === "ArrowFunctionExpression" || callback.type === "FunctionExpression") {
          if (callback.body !== null) reportReads(callback.params[0] ?? null, callback.body);
        }
      },
    };

    function isActionPromise(node: Node): boolean {
      const value = unwrapExpression(node);
      if (isActionCall(value)) return true;
      if (value.type !== "CallExpression") return false;
      const callee = unwrapExpression(value.callee);
      return callee.type === "MemberExpression" && getPropertyName(callee) === "then" && isActionPromise(callee.object);
    }
  },
});

function errorRead(identifier: Node): { readonly node: Node; readonly label: string } | null {
  const name = identifier.type === "Identifier" ? identifier.name : "error";
  const subject = outerExpression(identifier);
  const parent = parentOf(subject);
  if (parent?.type === "MemberExpression" && parent.object === subject && getPropertyName(parent) === "message") {
    return { node: parent, label: `${name}.message` };
  }
  if (parent?.type === "BinaryExpression" && parent.operator === "instanceof" && parent.left === subject) {
    return { node: parent, label: `${name} instanceof` };
  }
  return null;
}
