/**
 * @fileoverview no-duplicate-lifecycle-refresh-listeners — tab activation must not refresh the same route twice.
 *
 * Port of the 18.x `no-duplicate-lifecycle-refresh-listeners` rule. Same
 * algorithm; pure checks are reordered so scope lookups run last, and files
 * without a `useRouter` import from `next/navigation` are skipped in `before()`
 * because the original can never report on them (no router hook, so no router,
 * so no refreshing callback).
 */

import { defineRule, type ESTree, type Node, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

type Identifier = Extract<Node, { type: "Identifier" }>;
type LifecycleEvent = "focus" | "visibilitychange";
type Registrations = Partial<Record<LifecycleEvent, ESTree.CallExpression>>;

const NAME = "no-duplicate-lifecycle-refresh-listeners";
const ROUTER_MODULE = "next/navigation";
const GLOBAL_FOCUS_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const RECEIVER_EVENTS: ReadonlyMap<string, LifecycleEvent> = new Map([
  ["window", "focus"],
  ["globalThis", "focus"],
  ["self", "focus"],
  ["document", "visibilitychange"],
]);

/** Whether the original's ImportDeclaration visitor could record any router hook. */
function importsRouterHook(body: readonly Node[]): boolean {
  for (const statement of body) {
    if (statement.type !== "ImportDeclaration" || statement.source.value !== ROUTER_MODULE) continue;
    for (const specifier of statement.specifiers) {
      if (
        specifier.type === "ImportNamespaceSpecifier" ||
        (specifier.type === "ImportSpecifier" && importSpecifierName(specifier) === "useRouter")
      ) {
        return true;
      }
    }
  }
  return false;
}

interface LifecycleListener {
  readonly receiver: Identifier;
  readonly callback: Identifier;
  readonly event: LifecycleEvent;
}

/** `window`/`globalThis`/`self` focus or `document` visibilitychange listener call with an identifier callback. */
function lifecycleListener(node: ESTree.CallExpression, member: ESTree.MemberExpression): LifecycleListener | null {
  const target = globalLifecycleTarget(unwrapExpression(member.object));
  const [eventArgument, callbackArgument] = node.arguments;
  if (target === null || eventArgument === undefined || callbackArgument === undefined) return null;
  const callback = unwrapExpression(callbackArgument);
  if (callback.type !== "Identifier" || staticString(eventArgument) !== target.event) return null;
  return { receiver: target.root, callback, event: target.event };
}

/** Resolve `window`/`globalThis`/`self`, `document`, or `globalThis.document` / `window.document` to its root global and lifecycle event. */
function globalLifecycleTarget(receiver: Node): { readonly root: Identifier; readonly event: LifecycleEvent } | null {
  if (receiver.type === "Identifier") {
    const event = RECEIVER_EVENTS.get(receiver.name);
    return event === undefined ? null : { root: receiver, event };
  }
  if (receiver.type !== "MemberExpression") return null;
  const property = getPropertyName(receiver);
  const root = unwrapExpression(receiver.object);
  if (property === null || root.type !== "Identifier" || !GLOBAL_FOCUS_RECEIVERS.has(root.name)) return null;
  const event = RECEIVER_EVENTS.get(property);
  return event === undefined ? null : { root, event };
}

function isReassigned(variable: TsVariable): boolean {
  return variable.references.some((reference) => reference.isWrite() && !reference.init);
}

function statementContainer(node: ESTree.CallExpression): Node | null {
  const statement = parentOf(outerExpression(node));
  if (statement?.type !== "ExpressionStatement") return null;
  const container = parentOf(statement);
  return container?.type === "Program" || container?.type === "BlockStatement" ? container : null;
}

function destructuredPropertyKey(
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
      description: "Do not register one Next.js route-refresh callback for both focus and visibilitychange.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      duplicateLifecycleRefresh:
        "This Next.js route-refresh callback handles focus and visibilitychange; tab activation can invoke it twice.",
    },
  },
  createOnce(context) {
    const routerHooks = new Set<TsVariable>();
    const routerNamespaces = new Set<TsVariable>();
    const routerHookNames = new Set<string>();
    const routers = new Set<TsVariable>();
    const refreshFns = new Set<TsVariable>();
    const functionCallbacks = new Map<Node, TsVariable>();
    const refreshingCallbacks = new Set<TsVariable>();
    const registrations = new Map<Node, Map<TsVariable, Registrations>>();

    function lookup(node: Identifier): TsVariable | null {
      return findVariable(context.sourceCode.getScope(node), node.name);
    }

    function isUseRouterCallee(callee: Node): boolean {
      if (callee.type === "Identifier" && routerHookNames.has(callee.name)) {
        const hook = lookup(callee);
        return hook !== null && routerHooks.has(hook);
      }
      if (callee.type === "MemberExpression" && getPropertyName(callee) === "useRouter") {
        const object = unwrapExpression(callee.object);
        if (object.type !== "Identifier") return false;
        const namespace = lookup(object);
        return namespace !== null && routerNamespaces.has(namespace);
      }
      return false;
    }

    function recordDestructuredRefresh(pattern: ESTree.ObjectPattern): void {
      for (const prop of pattern.properties) {
        if (prop.type !== "Property" || prop.value.type !== "Identifier" || destructuredPropertyKey(prop) !== "refresh") continue;
        const variable = lookup(prop.value);
        if (variable !== null && !isReassigned(variable)) {
          refreshFns.add(variable);
          refreshingCallbacks.add(variable);
        }
      }
    }

    function recordRegistration(node: ESTree.CallExpression, member: ESTree.MemberExpression, method: "addEventListener" | "removeEventListener"): void {
      const listener = lifecycleListener(node, member);
      if (listener === null) return;
      // isUnshadowedGlobal
      const global = lookup(listener.receiver);
      if (global !== null && global.defs.length !== 0) return;

      const container = statementContainer(node);
      if (container === null) return;
      const variable = lookup(listener.callback);
      if (variable === null) return;
      const events = callbackRegistrations(container, variable);
      if (method === "addEventListener") events[listener.event] ??= node;
      else delete events[listener.event];
    }

    function callbackRegistrations(container: Node, variable: TsVariable): Registrations {
      let callbacks = registrations.get(container);
      if (callbacks === undefined) {
        callbacks = new Map<TsVariable, Registrations>();
        registrations.set(container, callbacks);
      }
      let events = callbacks.get(variable);
      if (events === undefined) {
        events = {};
        callbacks.set(variable, events);
      }
      return events;
    }

    function markEnclosingRefreshing(node: ESTree.CallExpression): void {
      const fn = enclosingFunction(node);
      if (fn === null) return;
      const callback = functionCallbacks.get(fn);
      if (callback !== undefined) refreshingCallbacks.add(callback);
    }

    function recordRefresh(node: ESTree.CallExpression, member: ESTree.MemberExpression): void {
      const receiver = unwrapExpression(member.object);
      if (receiver.type !== "Identifier") return;
      const router = lookup(receiver);
      if (router === null || !routers.has(router)) return;
      markEnclosingRefreshing(node);
    }

    return {
      before() {
        routerHooks.clear();
        routerNamespaces.clear();
        routerHookNames.clear();
        routers.clear();
        refreshFns.clear();
        functionCallbacks.clear();
        refreshingCallbacks.clear();
        registrations.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file)) return false;
        const sourceCode = context.sourceCode;
        if (isGeneratedFile(file, sourceCode.text)) return false;
        return importsRouterHook(sourceCode.ast.body);
      },
      ImportDeclaration(node) {
        if (node.source.value !== ROUTER_MODULE) return;
        for (const specifier of node.specifiers) {
          if (specifier.type === "ImportSpecifier" && importSpecifierName(specifier) === "useRouter") {
            const variable = lookup(specifier.local);
            if (variable !== null) {
              routerHooks.add(variable);
              routerHookNames.add(variable.name);
            }
          } else if (specifier.type === "ImportNamespaceSpecifier") {
            const variable = lookup(specifier.local);
            if (variable !== null) routerNamespaces.add(variable);
          }
        }
      },
      VariableDeclarator(node) {
        if (node.init === null) return;
        const initializer = unwrapExpression(node.init);
        if (node.id.type === "Identifier" && (initializer.type === "ArrowFunctionExpression" || initializer.type === "FunctionExpression")) {
          const variable = lookup(node.id);
          if (variable !== null && !isReassigned(variable)) functionCallbacks.set(initializer, variable);
          return;
        }
        if (initializer.type !== "CallExpression" || !isUseRouterCallee(unwrapExpression(initializer.callee))) return;
        if (node.id.type === "Identifier") {
          const variable = lookup(node.id);
          if (variable !== null && !isReassigned(variable)) routers.add(variable);
        } else if (node.id.type === "ObjectPattern") {
          recordDestructuredRefresh(node.id);
        }
      },
      FunctionDeclaration(node) {
        if (node.id === null) return;
        const variable = lookup(node.id);
        if (variable !== null && !isReassigned(variable)) functionCallbacks.set(node, variable);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier" && refreshFns.size !== 0) {
          const variable = lookup(callee);
          if (variable !== null && refreshFns.has(variable)) markEnclosingRefreshing(node);
          return;
        }
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        if (method === "addEventListener" || method === "removeEventListener") recordRegistration(node, callee, method);
        else if (method === "refresh" && routers.size !== 0) recordRefresh(node, callee);
      },
      "Program:exit"() {
        for (const callbacks of registrations.values()) {
          for (const [callback, events] of callbacks) {
            if (!refreshingCallbacks.has(callback) || events.focus === undefined || events.visibilitychange === undefined) continue;
            const focusStart = events.focus.range[0];
            const visibilityStart = events.visibilitychange.range[0];
            context.report({
              node: focusStart > visibilityStart ? events.focus : events.visibilitychange,
              messageId: "duplicateLifecycleRefresh",
            });
          }
        }
      },
    };
  },
});
