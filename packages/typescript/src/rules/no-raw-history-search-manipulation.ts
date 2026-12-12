/**
 * @fileoverview no-raw-history-search-manipulation — update the URL through a router that does not observe native history instead of history.pushState / replaceState.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-raw-history-search-manipulation";
const HISTORY_METHODS: ReadonlySet<string> = new Set(["pushState", "replaceState"]);
const GLOBAL_ROOTS: ReadonlySet<string> = new Set(["window", "globalThis"]);
const UNOBSERVING_ROUTERS: ReadonlySet<string> = new Set(["@tanstack/react-router", "react-router", "react-router-dom"]);

function importsPagesRouter(program: ESTree.Program): boolean {
  return program.body.some(statement => statement.type === "ImportDeclaration" && statement.source.value === "next/router");
}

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
      description: "Update the URL through TanStack Router, React Router or the Next.js pages router instead of calling history.pushState or history.replaceState.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noRawHistoryManipulation:
        "Do not mutate the URL directly with `history.{{method}}`: this module's router does not observe native history writes. Navigate through the router (`useNavigate` in TanStack Router or React Router, `useRouter` from `next/router`) so route state stays synchronized.",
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
        return (text.includes("pushState") || text.includes("replaceState")) &&
          (importsPagesRouter(context.sourceCode.ast) || declaresPackage(context.filename, UNOBSERVING_ROUTERS));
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
