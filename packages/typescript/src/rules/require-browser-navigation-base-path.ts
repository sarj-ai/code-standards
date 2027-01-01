/** @fileoverview require-browser-navigation-base-path — Preserve the deployment path at native browser navigation boundaries. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";

const NAME = "require-browser-navigation-base-path";
const GLOBAL_ROOTS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const HISTORY_METHODS: ReadonlySet<string> = new Set(["pushState", "replaceState"]);
const LOCATION_METHODS: ReadonlySet<string> = new Set(["assign", "replace"]);

interface RouteBuilder {
  readonly module: string;
  readonly export: string;
}

function isRouteBuilder(callee: Node, builder: RouteBuilder, source: SourceCode): boolean {
  const target = unwrapExpression(callee);
  if (target.type === "MemberExpression") {
    const binding = importBinding(source, target.object);
    return binding?.source === builder.module && binding.imported === "*" &&
      getPropertyName(target) === builder.export;
  }
  const binding = importBinding(source, target);
  return binding?.source === builder.module && binding.imported === builder.export;
}

function isBrowserReceiver(node: Node, name: "history" | "location", source: SourceCode): boolean {
  const receiver = unwrapExpression(node);
  if (receiver.type === "Identifier") {
    return receiver.name === name && isUnshadowedGlobal(source, receiver);
  }
  if (receiver.type !== "MemberExpression" || getPropertyName(receiver) !== name) return false;
  const root = unwrapExpression(receiver.object);
  return root.type === "Identifier" && GLOBAL_ROOTS.has(root.name) && isUnshadowedGlobal(source, root);
}

function callDestination(call: ESTree.CallExpression, source: SourceCode): Node | undefined {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return undefined;
  const method = getPropertyName(callee);
  if (method === null) return undefined;
  if (LOCATION_METHODS.has(method) && isBrowserReceiver(callee.object, "location", source)) {
    return call.arguments[0];
  }
  if (HISTORY_METHODS.has(method) && isBrowserReceiver(callee.object, "history", source) &&
    !call.arguments.slice(0, 2).some(argument => argument.type === "SpreadElement")) {
    return call.arguments[2];
  }
  return undefined;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Preserve the deployment base path when passing app routes to native browser navigation.",
      url: docsUrl(NAME),
    },
    schema: [{
      type: "object",
      properties: {
        module: { type: "string", minLength: 1 },
        export: { type: "string", minLength: 1 },
      },
      required: ["module", "export"],
      additionalProperties: false,
    }],
    messages: {
      missingBasePath: "Apply the deployment base path to this route before passing it to native browser navigation.",
    },
  },
  createOnce(context) {
    let builder: RouteBuilder | undefined;
    function check(destination: Node | undefined): void {
      if (builder === undefined || destination === undefined) return;
      const expression = unwrapExpression(destination);
      if (expression.type === "CallExpression" && isRouteBuilder(expression.callee, builder, context.sourceCode)) {
        context.report({ node: expression, messageId: "missingBasePath" });
      }
    }
    return {
      before() {
        const configured = context.options[0] as RouteBuilder | undefined;
        builder = configured;
        if (configured === undefined || !context.sourceCode.ast.body.some(statement =>
          statement.type === "ImportDeclaration" && statement.source.value === configured.module)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text));
      },
      CallExpression(node) {
        check(callDestination(node, context.sourceCode));
      },
      AssignmentExpression(node) {
        if (node.operator !== "=") return;
        const target = unwrapExpression(node.left);
        const source = context.sourceCode;
        if (
          isBrowserReceiver(target, "location", source) ||
          (target.type === "MemberExpression" && getPropertyName(target) === "href" &&
            isBrowserReceiver(target.object, "location", source))
        ) check(node.right);
      },
    };
  },
});
