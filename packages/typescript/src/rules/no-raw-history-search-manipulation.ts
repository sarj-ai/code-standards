/**
 * @fileoverview no-raw-history-search-manipulation — update URL query state through the router instead of history.pushState / replaceState.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-raw-history-search-manipulation";
const HISTORY_METHODS: ReadonlySet<string> = new Set(["pushState", "replaceState"]);
const GLOBAL_ROOTS: ReadonlySet<string> = new Set(["window", "globalThis"]);

function isGlobalHistoryReceiver(node: Node, sourceCode: SourceCode): boolean {
  const receiver = unwrapExpression(node);
  if (receiver.type === "Identifier" && receiver.name === "history") {
    return isUnshadowedGlobal(sourceCode, receiver);
  }
  if (
    receiver.type === "MemberExpression" &&
    !receiver.computed &&
    receiver.property.type === "Identifier" &&
    receiver.property.name === "history"
  ) {
    const root = unwrapExpression(receiver.object);
    return root.type === "Identifier" && GLOBAL_ROOTS.has(root.name) && isUnshadowedGlobal(sourceCode, root);
  }
  return false;
}

function isUnshadowedGlobal(sourceCode: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  return variable === null || variable.defs.length === 0;
}

function hasNonEmptyUrlArgument(call: ESTree.CallExpression): boolean {
  const urlArg = call.arguments[2];
  if (urlArg === undefined || urlArg.type === "SpreadElement") return false;
  const unwrapped = unwrapExpression(urlArg);
  if (
    (unwrapped.type === "Identifier" && unwrapped.name === "undefined") ||
    (unwrapped.type === "Literal" && (unwrapped.value === null || unwrapped.value === ""))
  ) {
    return false;
  }
  return true;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Update URL query state through the framework router instead of calling history.pushState or history.replaceState.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noRawHistoryManipulation:
        "Do not mutate the URL directly with `history.{{method}}`. Use the framework router (`useRouter`/`useSearchParams` in Next.js or `useNavigate`/`validateSearch` in TanStack Router) so route state stays synchronized.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          context.filename.endsWith(".astro") ||
          isTestFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          isScriptFile(file)
        ) {
          return false;
        }
        const text = context.sourceCode.text;
        return text.includes("pushState") || text.includes("replaceState");
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (
          callee.type !== "MemberExpression" ||
          callee.computed ||
          callee.property.type !== "Identifier" ||
          !HISTORY_METHODS.has(callee.property.name) ||
          !hasNonEmptyUrlArgument(node) ||
          !isGlobalHistoryReceiver(callee.object, context.sourceCode)
        ) {
          return;
        }
        context.report({
          node,
          messageId: "noRawHistoryManipulation",
          data: { method: callee.property.name },
        });
      },
    };
  },
});
