/**
 * @fileoverview no-router-refresh-polling — polling should fetch named data instead of refreshing the whole route.
 *
 * Port of the 18.x `no-router-refresh-polling` rule. Untyped.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-router-refresh-polling";

type Identifier = Extract<Node, { type: "Identifier" }>;
type Callback = ESTree.ArrowFunctionExpression | ESTree.Function;

function enclosingIntervalCallback(sourceCode: SourceCode, node: Node): Callback | null {
  for (let ancestor = parentOf(node); ancestor !== null; ancestor = parentOf(ancestor)) {
    if (ancestor.type === "FunctionDeclaration") return null;
    if (ancestor.type !== "ArrowFunctionExpression" && ancestor.type !== "FunctionExpression") continue;
    const parent = directArgumentCall(ancestor);
    return parent !== null && parent.arguments[0] === outerExpression(ancestor) &&
      isIntervalCallee(sourceCode, parent.callee) ? ancestor : null;
  }
  return null;
}

function isIntervalCallee(sourceCode: SourceCode, callee: Node): boolean {
  const node = unwrapExpression(callee);
  return node.type === "Identifier" && node.name === "setInterval" &&
      isUnshadowedGlobal(sourceCode, node) ||
    node.type === "MemberExpression" &&
      node.object.type === "Identifier" &&
      (node.object.name === "window" || node.object.name === "globalThis") &&
      isUnshadowedGlobal(sourceCode, node.object) &&
      getPropertyName(node) === "setInterval";
}

function isUnshadowedGlobal(sourceCode: SourceCode, node: Identifier): boolean {
  const variable = findVariable(sourceCode.getScope(node), node.name);
  return variable === null || variable.defs.length === 0;
}

function isUseRouterCall(
  sourceCode: SourceCode,
  node: Node,
  routerHooks: ReadonlySet<TsVariable>,
  routerNamespaces: ReadonlySet<TsVariable>,
): boolean {
  if (node.type !== "CallExpression") return false;
  const hookCallee = unwrapExpression(node.callee);
  if (hookCallee.type === "Identifier") {
    const hook = findVariable(sourceCode.getScope(hookCallee), hookCallee.name);
    return hook !== null && routerHooks.has(hook);
  }
  if (
    hookCallee.type === "MemberExpression" &&
    getPropertyName(hookCallee) === "useRouter"
  ) {
    const object = unwrapExpression(hookCallee.object);
    if (object.type !== "Identifier") return false;
    const namespace = findVariable(sourceCode.getScope(object), object.name);
    return namespace !== null && routerNamespaces.has(namespace);
  }
  return false;
}

function isRouterRefreshMember(
  sourceCode: SourceCode,
  node: Node,
  routers: ReadonlySet<TsVariable>,
): boolean {
  const expr = unwrapExpression(node);
  if (expr.type !== "MemberExpression" || getPropertyName(expr) !== "refresh") return false;
  const receiver = unwrapExpression(expr.object);
  if (receiver.type !== "Identifier") return false;
  const router = findVariable(sourceCode.getScope(receiver), receiver.name);
  return router !== null && routers.has(router);
}

function isRefreshIdentifier(
  sourceCode: SourceCode,
  node: Node,
  refreshFns: ReadonlySet<TsVariable>,
): boolean {
  const expr = unwrapExpression(node);
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(sourceCode.getScope(expr), expr.name);
  return variable !== null && refreshFns.has(variable);
}

function collectDestructuredRefresh(
  sourceCode: SourceCode,
  pattern: ESTree.ObjectPattern,
  refreshFns: Set<TsVariable>,
): void {
  for (const prop of pattern.properties) {
    if (prop.type !== "Property" || prop.value.type !== "Identifier" || destructuredKeyName(prop) !== "refresh") continue;
    const refreshVar = findVariable(sourceCode.getScope(prop.value), prop.value.name);
    if (refreshVar !== null && stableValueBinding(refreshVar)) refreshFns.add(refreshVar);
  }
}

function destructuredKeyName(
  prop: Extract<ESTree.ObjectPattern["properties"][number], { type: "Property" }>,
): string | null {
  if (!prop.computed && prop.key.type === "Identifier") return prop.key.name;
  if (prop.key.type === "Literal" && typeof prop.key.value === "string") return prop.key.value;
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Do not poll by calling a Next.js router's refresh method from a timer.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: { routerRefreshPolling: "Poll the named fetch or server action instead of calling router.refresh() from a timer." },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let routerHooks = new Set<TsVariable>();
    let routerNamespaces = new Set<TsVariable>();
    let routers = new Set<TsVariable>();
    let refreshFns = new Set<TsVariable>();
    let reportedCallbacks = new WeakSet<Node>();

    return {
      before() {
        sourceCode = context.sourceCode;
        routerHooks = new Set();
        routerNamespaces = new Set();
        routers = new Set();
        refreshFns = new Set();
        reportedCallbacks = new WeakSet();
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      ImportDeclaration(node) {
        if (node.source.value !== "next/navigation") return;
        for (const specifier of node.specifiers) {
          if (specifier.type === "ImportSpecifier" && importSpecifierName(specifier) === "useRouter") {
            const variable = findVariable(sourceCode.getScope(specifier.local), specifier.local.name);
            if (variable !== null) routerHooks.add(variable);
          } else if (specifier.type === "ImportNamespaceSpecifier") {
            const variable = findVariable(sourceCode.getScope(specifier.local), specifier.local.name);
            if (variable !== null) routerNamespaces.add(variable);
          }
        }
      },
      VariableDeclarator(node) {
        if (routerHooks.size === 0 && routerNamespaces.size === 0) return;
        const initializer = node.init === null ? null : unwrapExpression(node.init);
        if (initializer === null || !isUseRouterCall(sourceCode, initializer, routerHooks, routerNamespaces)) return;
        if (node.id.type === "Identifier") {
          const router = findVariable(sourceCode.getScope(node.id), node.id.name);
          if (router !== null && stableValueBinding(router)) routers.add(router);
        } else if (node.id.type === "ObjectPattern") {
          collectDestructuredRefresh(sourceCode, node.id, refreshFns);
        }
      },
      CallExpression(node) {
        if (routers.size === 0 && refreshFns.size === 0) return;
        if (isIntervalCallee(sourceCode, node.callee)) {
          const firstArg = node.arguments[0];
          if (
            firstArg !== undefined &&
            (isRouterRefreshMember(sourceCode, firstArg, routers) ||
              isRefreshIdentifier(sourceCode, firstArg, refreshFns)) &&
            !reportedCallbacks.has(firstArg)
          ) {
            reportedCallbacks.add(firstArg);
            context.report({ node: firstArg, messageId: "routerRefreshPolling" });
          }
          return;
        }
        if (
          !isRouterRefreshMember(sourceCode, node.callee, routers) &&
          !isRefreshIdentifier(sourceCode, node.callee, refreshFns)
        ) {
          return;
        }
        const callback = enclosingIntervalCallback(sourceCode, node);
        if (callback !== null && !reportedCallbacks.has(callback)) {
          reportedCallbacks.add(callback);
          context.report({ node: callback, messageId: "routerRefreshPolling" });
        }
      },
    };
  },
});
