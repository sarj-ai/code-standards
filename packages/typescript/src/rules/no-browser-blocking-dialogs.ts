/**
 * @fileoverview no-browser-blocking-dialogs — disallow window.alert, window.confirm, and window.prompt.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-browser-blocking-dialogs";
const BLOCKING_DIALOGS: ReadonlySet<string> = new Set(["alert", "confirm", "prompt"]);
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);

function isGlobalReceiver(sourceCode: SourceCode, node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") {
    return GLOBAL_RECEIVERS.has(expr.name) && !isBoundLocally(sourceCode, expr, expr.name);
  }
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    return prop !== null && GLOBAL_RECEIVERS.has(prop) && isGlobalReceiver(sourceCode, expr.object);
  }
  return false;
}

function isBoundLocally(sourceCode: SourceCode, node: Node, name: string): boolean {
  const variable = findVariable(sourceCode.getScope(node), name);
  return variable !== null && variable.defs.length > 0;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Disallow blocking browser window.alert, window.confirm, and window.prompt dialogs.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noBrowserBlockingDialogs:
        "Avoid blocking browser dialog '{{call}}()'. It freezes the main thread and breaks accessible focus management; use an accessible AlertDialog or modal primitive instead.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;

    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier") {
          if (BLOCKING_DIALOGS.has(callee.name) && !isBoundLocally(sourceCode, callee, callee.name)) {
            context.report({ node, messageId: "noBrowserBlockingDialogs", data: { call: callee.name } });
          }
          return;
        }
        if (callee.type !== "MemberExpression") return;
        const property = getPropertyName(callee);
        if (property === null || !BLOCKING_DIALOGS.has(property)) return;
        const receiver = unwrapExpression(callee.object);
        if (isGlobalReceiver(sourceCode, receiver)) {
          const receiverLabel = receiver.type === "Identifier" ? receiver.name : "window";
          context.report({
            node,
            messageId: "noBrowserBlockingDialogs",
            data: { call: `${receiverLabel}.${property}` },
          });
        }
      },
    };
  },
});
