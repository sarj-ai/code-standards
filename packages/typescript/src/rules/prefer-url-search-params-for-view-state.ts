/**
 * @fileoverview prefer-url-search-params-for-view-state — store shareable route tab, filter, sort, and pagination state in URL searchParams.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "prefer-url-search-params-for-view-state";
const ROUTE_OR_VIEW_PATH_RE =
  /(?:^|\/)(?:app|routes|pages)\/|(?:^|\/)[^/]*(?:page|view|table|tabs|list|dashboard|client|wrapper|filters)\.[cm]?[jt]sx?$/iu;
const UI_LIBRARY_RE = /(?:^|\/)components\/(?:ui|design-system)\//u;
const SHAREABLE_VIEW_STATE_NAMES: ReadonlySet<string> = new Set([
  "activeTab",
  "selectedTab",
  "sortBy",
  "sortOrder",
  "sortDirection",
  "page",
  "pageSize",
  "statusFilter",
  "typeFilter",
  "period",
]);

function isUseStateCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name === "useState";
  return callee.type === "MemberExpression" && getPropertyName(callee) === "useState";
}

function isStaticOrEmptyInitializer(call: ESTree.CallExpression): boolean {
  const firstArg = call.arguments[0];
  if (firstArg === undefined) return true;
  if (firstArg.type === "SpreadElement") return false;
  return isStaticExpression(firstArg) || isStaticLazyInitializer(firstArg);
}

function isStaticLazyInitializer(input: Node): boolean {
  const node = unwrapExpression(input);
  if ((node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression") || node.params.length !== 0 || node.async || node.generator || node.body === null) {
    return false;
  }
  if (node.body.type !== "BlockStatement") return isStaticExpression(node.body);
  if (node.body.body.length !== 1) return false;
  const [statement] = node.body.body;
  return statement?.type === "ReturnStatement" && (statement.argument === null || isStaticExpression(statement.argument));
}

function isStaticExpression(input: Node): boolean {
  const node = unwrapExpression(input);
  if (
    node.type === "Literal" ||
    (node.type === "TemplateLiteral" && node.expressions.length === 0) ||
    (node.type === "Identifier" && node.name === "undefined")
  ) {
    return true;
  }
  if (node.type === "UnaryExpression" && (node.operator === "-" || node.operator === "+")) {
    return isStaticExpression(node.argument);
  }
  return false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Store shareable route filter, tab, sort, and pagination state in URL searchParams instead of ephemeral useState.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferUrlSearchParams:
        "View state `{{name}}` is stored in ephemeral `useState`, which resets on reload and cannot be deep-linked. Lift it to URL `searchParams` (`useSearchParams` / `useRouter` in Next.js or `validateSearch` / `useSearch` in TanStack Router).",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) || isStoryFile(file)) return false;
        const normalized = scopedFilename(file);
        if (UI_LIBRARY_RE.test(normalized) || !ROUTE_OR_VIEW_PATH_RE.test(normalized)) return false;
        return context.sourceCode.text.includes("useState");
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.init === null || node.id.type !== "ArrayPattern") return;
        const stateId = node.id.elements[0];
        if (stateId?.type !== "Identifier" || !SHAREABLE_VIEW_STATE_NAMES.has(stateId.name)) return;
        const init = unwrapExpression(node.init);
        if (init.type !== "CallExpression" || !isUseStateCall(init) || !isStaticOrEmptyInitializer(init)) return;
        context.report({
          node: stateId,
          messageId: "preferUrlSearchParams",
          data: { name: stateId.name },
        });
      },
    };
  },
});
