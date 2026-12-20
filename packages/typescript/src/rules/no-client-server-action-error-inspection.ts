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
// Server Action modules by path convention: a last segment named `actions`, `*-actions` or `*.actions`, or any
// `actions` folder below an `app` folder (`@/app/actions/user`). Redux-style `store/actions` modules are not actions.
const NOT_STATE_MODULE = String.raw`^(?!.*(?:^|/)(?:stores?|redux|reducers?|slices?|state)/)`;
const DEFAULT_ACTION_MODULES = [
  String.raw`${NOT_STATE_MODULE}(?:.*/)?(?:[\w.-]*[-.])?actions?(?:\.[cm]?[jt]sx?)?$`,
  String.raw`${NOT_STATE_MODULE}(?:^|.*/)app/(?:[^/]+/)*actions?/`,
] as const;

type Options = readonly [{ actionModules?: readonly string[] }];

function isFunction(node: Node): boolean {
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
    defaultOptions: [{ actionModules: [...DEFAULT_ACTION_MODULES] }],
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

    /** Every call, `new` and `throw` in the block outside nested functions: what could throw besides the action. */
    function collectThrowers(node: Node, found: Node[] = []): Node[] {
      if (node.type === "CallExpression" || node.type === "NewExpression" || node.type === "ThrowStatement" || node.type === "ImportExpression") found.push(node);
      forEachOwnAstChild(node, (child) => {
        if (!isFunction(child)) collectThrowers(child, found);
      });
      return found;
    }

    /** Calls that report to the user or set local state; they do not throw the errors a catch inspects. */
    function isQuietCall(node: Node): boolean {
      if (node.type !== "CallExpression") return false;
      const callee = unwrapExpression(node.callee);
      if (callee.type === "Identifier") return /^set[A-Z]/u.test(callee.name);
      if (callee.type !== "MemberExpression") return false;
      const receiver = unwrapExpression(callee.object);
      return receiver.type === "Identifier" && (receiver.name === "console" || receiver.name === "toast" || receiver.name === "router");
    }

    /** The action call is the only thing in the block that can throw, so the caught error can only be the action's. */
    function onlyActionThrows(block: Node): boolean {
      const throwers = collectThrowers(block).filter((thrower) => !isQuietCall(thrower));
      return throwers.length === 1 && throwers.every(isActionCall);
    }

    function reportReads(param: Node | null, body: Node): void {
      if (param?.type === "ObjectPattern") {
        const destructured = param.properties.find((property) => property.type === "Property" && getPropertyName(property) === "message");
        if (destructured !== undefined) context.report({ node: destructured, messageId: "noServerActionErrorInspection", data: { read: "{ message }" } });
        return;
      }
      if (param?.type !== "Identifier") return;
      const variable = findVariable(sourceCode.getScope(body), param.name);
      const reads = (variable?.references ?? []).flatMap((reference) => errorRead(reference.identifier) ?? []);
      const [first] = reads.toSorted((a, b) => a.node.range[0] - b.node.range[0]);
      // One report per catch: the first read stands for the rest.
      if (first !== undefined) context.report({ node: first.node, messageId: "noServerActionErrorInspection", data: { read: first.label } });
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        modules = compilePatterns(options.actionModules ?? DEFAULT_ACTION_MODULES);
        const file = { filename: context.filename, cwd: context.cwd };
        return hasDirective(sourceCode.ast, "use client") && !isTestFile(file) && !isGeneratedFile(file, sourceCode.text);
      },
      TryStatement(node: ESTree.TryStatement) {
        if (node.handler === null || !onlyActionThrows(node.block)) return;
        reportReads(node.handler.param, node.handler.body);
      },
      CallExpression(node: ESTree.CallExpression) {
        // `action(...).catch((error) => error.message)` or `action(...).then(onOk, (error) => error.message)`
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        const handler = method === "catch" ? node.arguments[0] : method === "then" ? node.arguments[1] : undefined;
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
      const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
      return (method === "then" || method === "finally") && isActionPromise((callee as ESTree.MemberExpression).object);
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
  if (parent?.type === "VariableDeclarator" && parent.init === subject && parent.id.type === "ObjectPattern") {
    const destructured = parent.id.properties.find(
      (property) => property.type === "Property" && getPropertyName(property) === "message",
    );
    if (destructured !== undefined) return { node: destructured, label: "{ message }" };
  }
  return null;
}
