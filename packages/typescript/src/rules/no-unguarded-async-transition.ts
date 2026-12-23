/**
 * @fileoverview no-unguarded-async-transition — report async React Transition Actions that await something
 * that can reject and handle no rejection at all.
 *
 * React rethrows a rejection from a `useTransition()` Action while rendering, so the nearest error boundary replaces
 * the page and everything typed on it. A rejection from the standalone `startTransition` only reaches the global
 * error handler, so nothing on the page says that the work failed.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { transitionStarter } from "../utils/react-transition.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-unguarded-async-transition";
// Every starter this rule resolves is spelled `startTransition` or destructured from `useTransition`.
const TRANSITION_TEXT = /\b(?:start|use)Transition\b/u;
// TanStack Query settles these without rejecting unless `throwOnError` is set.
const SETTLED_QUERY_METHODS: ReadonlySet<string> = new Set([
  "cancelQueries", "invalidateQueries", "prefetchInfiniteQuery", "prefetchQuery", "refetch", "refetchQueries", "resetQueries",
]);
const PROMISE_COMBINATORS: ReadonlySet<string> = new Set(["all", "any", "race"]);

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
        const unguarded = unguardedAwait(source, action, new Set([action]));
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
  if (action.body === null || handlesRejection(action.body)) return null;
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
  if (value.type === "MemberExpression") return true;
  if (value.type === "Identifier") {
    const local = localValue(source, value);
    return local === null || firstVisit(visited, local) && mayReject(source, local, visited);
  }
  if (value.type !== "CallExpression" || catchesRejection(value)) return false;
  const callee = unwrapExpression(value.callee);
  const method = methodName(source, callee);
  if (method !== null && SETTLED_QUERY_METHODS.has(method)) return asksToThrow(value);
  if (callee.type !== "MemberExpression") return helperMayReject(source, callee, visited);
  if (method === "then" || method === "finally") return mayReject(source, callee.object, visited);
  if (method === "allSettled") return false;
  const [promises] = value.arguments;
  const combined = method !== null && PROMISE_COMBINATORS.has(method) && promises !== undefined &&
    callee.object.type === "Identifier" && callee.object.name === "Promise";
  return !combined || listMayReject(source, promises, visited);
}

/** Whether a promise in the list given to `Promise.all` can reject. */
function listMayReject(source: SourceCode, list: Node, visited: Set<Node>): boolean {
  const value = unwrapExpression(list);
  if (value.type === "ArrayExpression") {
    // An empty list is filled elsewhere, so nothing is known about its promises.
    return value.elements.length === 0 || value.elements.some((element) => element !== null && (element.type === "SpreadElement"
      ? listMayReject(source, element.argument, visited)
      : mayReject(source, element, visited)));
  }
  if (value.type === "Identifier") {
    const local = localValue(source, value);
    return local === null || firstVisit(visited, local) && listMayReject(source, local, visited);
  }
  if (value.type !== "CallExpression") return value.type === "MemberExpression";
  const [callback] = value.arguments;
  return callback === undefined || methodName(source, unwrapExpression(value.callee)) !== "map" ||
    helperMayReject(source, callback, visited);
}

/** Whether calling a function can reject. A local value that is not visibly a function is trusted. */
function helperMayReject(source: SourceCode, helper: Node, visited: Set<Node>): boolean {
  const value = unwrapExpression(helper);
  if (!firstVisit(visited, value)) return false;
  if (value.type === "MemberExpression") return true;
  if (value.type === "Identifier") {
    const local = localValue(source, value);
    return local === null || helperMayReject(source, local, visited);
  }
  if (value.type === "CallExpression") {
    const [callback] = value.arguments;
    return callback !== undefined && reactHook(source, value.callee, "useCallback") && helperMayReject(source, callback, visited);
  }
  const action = asyncFunction(value);
  if (action !== null) return unguardedAwait(source, action, visited) !== null;
  if (value.type !== "ArrowFunctionExpression" && value.type !== "FunctionExpression" && value.type !== "FunctionDeclaration" ||
    value.body === null || handlesRejection(value.body)) return false;
  if (value.body.type !== "BlockStatement") return mayReject(source, value.body, visited);
  const returnsRejection = (node: Node): boolean => !isFunction(node) &&
    (node.type === "ReturnStatement" && node.argument !== null && mayReject(source, node.argument, visited) ||
      forEachOwnAstChild(node, returnsRejection));
  return returnsRejection(value.body);
}

function firstVisit(visited: Set<Node>, node: Node): boolean {
  if (visited.has(node)) return false;
  visited.add(node);
  return true;
}

/** The function declaration or initializer behind a name that is never reassigned. */
function localValue(source: SourceCode, identifier: Identifier): Node | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  // A parameter's definition node is its function, so the definition kind decides.
  const [definition] = variable.defs;
  if (definition?.type === "FunctionName") return definition.node;
  const declarator = definition?.type === "Variable" ? definition.node : null;
  return declarator?.type === "VariableDeclarator" && declarator.id.type === "Identifier" ? declarator.init : null;
}

/** The called property, also when it was destructured: `const { refetch: reload } = query`. */
function methodName(source: SourceCode, callee: Node): string | null {
  if (callee.type === "MemberExpression") return getPropertyName(callee);
  if (callee.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(callee), callee.name);
  return variable === null || !stableValueBinding(variable) ? null : destructuredKey(variable);
}

function destructuredKey(variable: TsVariable): string | null {
  const [name] = variable.identifiers;
  const property = name === undefined ? null : parentOf(name);
  return property?.type === "Property" && parentOf(property)?.type === "ObjectPattern" ? getPropertyName(property) : null;
}

function asksToThrow(call: ESTree.CallExpression): boolean {
  return call.arguments.some((argument) => argument.type === "ObjectExpression" && argument.properties.some((property) =>
    property.type === "Property" && getPropertyName(property) === "throwOnError" &&
    property.value.type === "Literal" && property.value.value === true));
}
