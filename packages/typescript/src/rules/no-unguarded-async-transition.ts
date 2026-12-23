/**
 * @fileoverview no-unguarded-async-transition — report async React Transition Actions that await something
 * that can reject and handle no rejection at all.
 *
 * React rethrows a rejection from a `useTransition()` Action while rendering, so the nearest error boundary replaces
 * the page and everything typed on it. A rejection from the standalone `startTransition` only reaches the global
 * error handler, so nothing on the page says that the work failed.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue } from "../utils/react-prop-bindings.js";
import { transitionStarter } from "../utils/react-transition.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-unguarded-async-transition";
// Every starter this rule resolves is spelled `startTransition` or destructured from `useTransition`.
const TRANSITION_TEXT = /\b(?:start|use)Transition\b/u;
// TanStack Query settles these without rejecting unless `throwOnError` is set.
const SETTLED_QUERY_METHODS: ReadonlySet<string> = new Set(["invalidateQueries", "refetch", "refetchQueries", "resetQueries"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Handle a rejected `await` inside an async React Transition Action.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      replacesPage:
        "If this `await` rejects, for example on a dropped connection, React replaces the page with the nearest error boundary and the user's input is lost. Catch it inside the Action and show the failure in place.",
      failsSilently:
        "If this `await` rejects, for example on a dropped connection, React only reports a global error and the page says nothing. Catch it inside the Action and show the failure in place.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return TRANSITION_TEXT.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          importsReactValue(source);
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression" || node.optional) return;
        const [only, extra] = node.arguments;
        const action = only !== undefined && extra === undefined ? asyncFunction(only) : null;
        if (action === null) return;
        const source = context.sourceCode;
        const starter = transitionStarter(source, node.callee);
        if (starter === null) return;
        const unguarded = unguardedAwait(source, action, new Set());
        if (unguarded === null) return;
        context.report({ node: unguarded, messageId: starter === "hook" ? "replacesPage" : "failsSilently" });
      },
    };
  },
});

type AsyncFunction = ESTree.ArrowFunctionExpression | ESTree.Function;

function asyncFunction(node: Node): AsyncFunction | null {
  const value = unwrapExpression(node);
  if (value.type !== "ArrowFunctionExpression" && value.type !== "FunctionExpression" && value.type !== "FunctionDeclaration") {
    return null;
  }
  return value.async && !value.generator ? value : null;
}

function isFunction(node: Node): boolean {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration";
}

/**
 * The first `await` that can reject in an async function without any rejection handling of its own. A function with a
 * `catch` anywhere is trusted: what it awaits outside is usually error reporting or a cache refresh after the write.
 */
function unguardedAwait(source: SourceCode, action: AsyncFunction, visited: Set<Node>): Node | null {
  if (action.body === null || visited.has(action) || handlesRejection(action.body)) return null;
  visited.add(action);
  let found: Node | null = null;
  const visit = (node: Node): boolean => {
    if (isFunction(node)) return false;
    if (node.type === "ForOfStatement" && node.await ||
      node.type === "AwaitExpression" && mayReject(source, node.argument, visited)) {
      found = node;
      return true;
    }
    return forEachOwnAstChild(node, visit);
  };
  visit(action.body);
  return found;
}

function handlesRejection(node: Node): boolean {
  if (isFunction(node)) return false;
  return node.type === "TryStatement" && node.handler !== null || catchesRejection(node) ||
    forEachOwnAstChild(node, handlesRejection);
}

/** A `.catch(handler)` or `.then(onFulfilled, onRejected)` call. */
function catchesRejection(node: Node): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return method === "catch" && node.arguments.length > 0 || method === "then" && node.arguments.length > 1;
}

/** Whether nothing visible in this file keeps the awaited value from rejecting. */
function mayReject(source: SourceCode, awaited: Node, visited: Set<Node>): boolean {
  const value = unwrapExpression(awaited);
  if (value.type !== "CallExpression") return value.type === "Identifier" || value.type === "MemberExpression";
  const callee = unwrapExpression(value.callee);
  if (callee.type === "MemberExpression") return methodMayReject(source, callee, value, visited);
  if (callee.type !== "Identifier") return true;
  const local = stableFunctionDeclaration(source, callee) ?? stableConstInitializer(source, callee)?.value;
  const helper = local === undefined ? null : asyncFunction(local);
  return helper === null || unguardedAwait(source, helper, visited) !== null;
}

function methodMayReject(
  source: SourceCode,
  callee: ESTree.MemberExpression,
  call: ESTree.CallExpression,
  visited: Set<Node>,
): boolean {
  const method = getPropertyName(callee);
  if (method === "then" || method === "finally") return mayReject(source, callee.object, visited);
  if (method === "allSettled") return false;
  return method === null || !SETTLED_QUERY_METHODS.has(method) || source.getText(call).includes("throwOnError");
}
