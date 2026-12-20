/**
 * @fileoverview no-mirroring-query-data-in-state — do not mirror TanStack Query cache data into local useState inside an effect.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-mirroring-query-data-in-state";
const QUERY_HOOK_NAMES: ReadonlySet<string> = new Set([
  "useQuery",
  "useSuspenseQuery",
  "useInfiniteQuery",
  "useSuspenseInfiniteQuery",
  "useQueries",
  "useSuspenseQueries",
]);
const CACHE_READ_NAMES: ReadonlySet<string> = new Set(["getQueryData", "takeQueryData"]);
const EFFECT_HOOK_NAMES: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect"]);
const STATE_HOOK_NAMES: ReadonlySet<string> = new Set(["useState", "useReducer"]);

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface ScopeTracking {
  readonly setters: Set<string>;
  readonly queryDataVars: Set<string>;
  readonly queryObjects: Set<string>;
  readonly effects: ESTree.CallExpression[];
}

function inspectComponentBody(
  body: ESTree.BlockStatement,
  report: (node: ESTree.CallExpression) => void,
): void {
  const tracking: ScopeTracking = {
    setters: new Set(),
    queryDataVars: new Set(),
    queryObjects: new Set(),
    effects: [],
  };
  collectComponentHooks(body, tracking);
  if (tracking.setters.size === 0 || tracking.effects.length === 0) return;

  for (const effectCall of tracking.effects) {
    const callback = effectCall.arguments[0];
    if (callback === undefined) continue;
    const unwrapped = unwrapExpression(callback);
    if ((unwrapped.type !== "ArrowFunctionExpression" && unwrapped.type !== "FunctionExpression") || unwrapped.body === null) continue;
    inspectEffectCallback(unwrapped.body, tracking, report);
  }
}

function collectComponentHooks(body: ESTree.BlockStatement, tracking: ScopeTracking): void {
  for (const statement of body.body) {
    if (statement.type === "VariableDeclaration") {
      for (const declarator of statement.declarations) {
        recordHookDeclarator(declarator, tracking);
      }
      continue;
    }
    if (statement.type === "ExpressionStatement") {
      const expr = unwrapExpression(statement.expression);
      if (expr.type === "CallExpression" && isEffectHookCall(expr)) {
        tracking.effects.push(expr);
      }
    }
  }
}

function recordHookDeclarator(declarator: ESTree.VariableDeclarator, tracking: ScopeTracking): void {
  if (declarator.init === null) return;
  const init = unwrapExpression(declarator.init);
  if (init.type === "CallExpression") {
    if (isStateHookCall(init)) {
      const setter = extractStateSetterName(declarator.id);
      if (setter !== null) tracking.setters.add(setter);
      return;
    }

    if (isQueryHookCall(init)) {
      recordQueryBinding(declarator.id, tracking);
      return;
    }

    if (isCacheReadCall(init)) {
      collectBoundNames(declarator.id, tracking.queryDataVars);
      return;
    }
  }

  if (expressionReadsQueryData(init, tracking.queryDataVars, tracking.queryObjects)) {
    collectBoundNames(declarator.id, tracking.queryDataVars);
  }
}

function inspectEffectCallback(
  body: Node,
  tracking: ScopeTracking,
  report: (node: ESTree.CallExpression) => void,
): void {
  const localCacheVars = new Set(tracking.queryDataVars);
  collectLocalCacheReads(body, localCacheVars, tracking.queryObjects);
  visitEffectNode(body, tracking, localCacheVars, report);
}

function collectLocalCacheReads(
  node: Node,
  out: Set<string>,
  queryObjects: ReadonlySet<string>,
): void {
  if (node.type === "VariableDeclarator" && node.init !== null) {
    const init = unwrapExpression(node.init);
    if (
      (init.type === "CallExpression" && isCacheReadCall(init)) ||
      expressionReadsQueryData(init, out, queryObjects)
    ) {
      collectBoundNames(node.id, out);
    }
  }
  forEachOwnAstChild(
    node,
    (child) => {
      collectLocalCacheReads(child, out, queryObjects);
    },
    (key) => key !== "tokens" && key !== "comments",
  );
}

function visitEffectNode(
  node: Node,
  tracking: ScopeTracking,
  localCacheVars: ReadonlySet<string>,
  report: (node: ESTree.CallExpression) => void,
): void {
  if (node.type === "CallExpression" && isSetterMirrorCall(node, tracking, localCacheVars)) {
    report(node);
    return;
  }
  forEachOwnAstChild(
    node,
    (child) => {
      visitEffectNode(child, tracking, localCacheVars, report);
    },
    (key) => key !== "tokens" && key !== "comments",
  );
}

function isSetterMirrorCall(
  call: ESTree.CallExpression,
  tracking: ScopeTracking,
  localCacheVars: ReadonlySet<string>,
): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "Identifier" || !tracking.setters.has(callee.name)) return false;
  const firstArg = call.arguments[0];
  if (firstArg === undefined || firstArg.type === "SpreadElement") return false;
  return expressionReadsQueryData(firstArg, localCacheVars, tracking.queryObjects);
}

function expressionReadsQueryData(
  node: Node,
  queryDataVars: ReadonlySet<string>,
  queryObjects: ReadonlySet<string>,
): boolean {
  if (node.type.startsWith("TS")) return false;
  if (node.type === "CallExpression" && isCacheReadCall(node)) return true;
  if (node.type === "Identifier") {
    const parent = parentOf(node);
    if (
      (parent?.type === "MemberExpression" && !parent.computed && parent.property === node) ||
      (parent?.type === "Property" && !parent.computed && parent.key === node)
    ) {
      return false;
    }
    return queryDataVars.has(node.name);
  }
  if (
    node.type === "MemberExpression" &&
    !node.computed &&
    node.property.type === "Identifier" &&
    node.property.name === "data"
  ) {
    const obj = unwrapExpression(node.object);
    if (obj.type === "Identifier" && queryObjects.has(obj.name)) return true;
  }
  return forEachOwnAstChild(
    node,
    (child) => expressionReadsQueryData(child, queryDataVars, queryObjects),
    (key) => key !== "tokens" && key !== "comments",
  );
}

function recordQueryBinding(id: ESTree.BindingPattern, tracking: ScopeTracking): void {
  if (id.type === "Identifier") {
    tracking.queryObjects.add(id.name);
    return;
  }
  if (id.type !== "ObjectPattern") return;
  for (const property of id.properties) {
    if (property.type !== "Property" || property.computed) continue;
    if (property.key.type === "Identifier" && property.key.name === "data") {
      collectBoundNames(property.value, tracking.queryDataVars);
    }
  }
}

function extractStateSetterName(pattern: ESTree.BindingPattern): string | null {
  if (pattern.type !== "ArrayPattern" || pattern.elements.length < 2) return null;
  const setter = pattern.elements[1];
  return setter?.type === "Identifier" ? setter.name : null;
}

function collectBoundNames(pattern: Node, out: Set<string>): void {
  if (pattern.type === "Identifier") {
    out.add(pattern.name);
    return;
  }
  if (pattern.type === "AssignmentPattern") {
    collectBoundNames(pattern.left, out);
    return;
  }
  if (pattern.type === "ObjectPattern") {
    for (const property of pattern.properties) {
      if (property.type === "Property") collectBoundNames(property.value, out);
      else if (property.type === "RestElement") collectBoundNames(property.argument, out);
    }
    return;
  }
  if (pattern.type === "ArrayPattern") {
    for (const element of pattern.elements) {
      if (element === null) continue;
      collectBoundNames(element.type === "RestElement" ? element.argument : element, out);
    }
  }
}

function isQueryHookCall(call: ESTree.CallExpression): boolean {
  const name = callIdentifierName(call);
  return name !== null && QUERY_HOOK_NAMES.has(name);
}

function isCacheReadCall(call: ESTree.CallExpression): boolean {
  const name = callIdentifierName(call);
  return name !== null && CACHE_READ_NAMES.has(name);
}

function isEffectHookCall(call: ESTree.CallExpression): boolean {
  const name = callIdentifierName(call);
  return name !== null && EFFECT_HOOK_NAMES.has(name);
}

function isStateHookCall(call: ESTree.CallExpression): boolean {
  const name = callIdentifierName(call);
  return name !== null && STATE_HOOK_NAMES.has(name);
}

function callIdentifierName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  if (callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier") {
    return callee.property.name;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not mirror TanStack Query data into local useState inside an effect.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noMirroringQueryData:
        "Do not copy TanStack Query cache data into local useState inside an effect. Read directly from the query result (or derive with useMemo) so the query cache remains the single source of truth.",
    },
  },
  createOnce(context) {
    function checkFn(node: FnNode): void {
      if (node.body?.type !== "BlockStatement") return;
      inspectComponentBody(node.body, (setterCall) => {
        context.report({ node: setterCall, messageId: "noMirroringQueryData" });
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        const text = context.sourceCode.text;
        return (
          (text.includes("useState") || text.includes("useReducer")) &&
          (text.includes("useEffect") || text.includes("useLayoutEffect"))
        );
      },
      FunctionDeclaration: checkFn,
      FunctionExpression: checkFn,
      ArrowFunctionExpression: checkFn,
    };
  },
});
