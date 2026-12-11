/**
 * @fileoverview no-manual-async-state-triplet — replace manual data/loading/error useState triplets driven by async useEffect.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-manual-async-state-triplet";
const EFFECT_HOOK_NAMES: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect"]);
const LOADING_NAME_RE = /^(?:is|has)?(?:loading|fetching|pending)(?:[A-Z0-9_].*)?$/iu;
const ERROR_NAME_RE = /^(?:(?:load|fetch|request|query)?error(?:Message)?|err)$/iu;

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface StateSlot {
  readonly stateName: string;
  readonly setterName: string;
  readonly call: ESTree.CallExpression;
}

interface TripletCandidate {
  readonly loading: StateSlot[];
  readonly error: StateSlot[];
  readonly data: StateSlot[];
  readonly effects: ESTree.CallExpression[];
}

function inspectFunction(node: FnNode, report: (target: Node) => void): void {
  if (node.body?.type !== "BlockStatement") return;
  const candidate = collectCandidate(node.body);
  if (
    candidate.loading.length === 0 ||
    candidate.error.length === 0 ||
    candidate.data.length === 0 ||
    candidate.effects.length === 0
  ) {
    return;
  }

  const loadingSetters = new Set(candidate.loading.map((slot) => slot.setterName));
  const errorSetters = new Set(candidate.error.map((slot) => slot.setterName));
  const dataSetters = new Set(candidate.data.map((slot) => slot.setterName));

  for (const effect of candidate.effects) {
    const callback = effect.arguments[0];
    if (callback === undefined) continue;
    const fn = unwrapExpression(callback);
    if (
      (fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") ||
      fn.body === null ||
      !containsAsyncWork(fn.body)
    ) {
      continue;
    }
    const calledSetters = collectCalledIdentifiers(fn.body);
    const touchesLoading = hasIntersection(calledSetters, loadingSetters);
    const touchesError = hasIntersection(calledSetters, errorSetters);
    const touchesData = hasIntersection(calledSetters, dataSetters);
    if (touchesData && (touchesLoading || touchesError)) {
      report(effect);
      return;
    }
  }
}

function collectCandidate(body: ESTree.BlockStatement): TripletCandidate {
  const candidate: TripletCandidate = { loading: [], error: [], data: [], effects: [] };
  for (const statement of body.body) {
    recordStatement(statement, candidate);
  }
  return candidate;
}

function recordStatement(statement: ESTree.Statement, candidate: TripletCandidate): void {
  if (statement.type === "VariableDeclaration") {
    for (const declarator of statement.declarations) {
      const slot = extractStateSlot(declarator);
      if (slot === null) continue;
      if (LOADING_NAME_RE.test(slot.stateName)) candidate.loading.push(slot);
      else if (ERROR_NAME_RE.test(slot.stateName)) candidate.error.push(slot);
      else candidate.data.push(slot);
    }
    return;
  }
  if (statement.type === "ExpressionStatement") {
    const expr = unwrapExpression(statement.expression);
    if (expr.type === "CallExpression" && isEffectCall(expr)) candidate.effects.push(expr);
  }
}

function extractStateSlot(declarator: ESTree.VariableDeclarator): StateSlot | null {
  if (declarator.init === null || declarator.id.type !== "ArrayPattern" || declarator.id.elements.length < 2) return null;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "CallExpression" || callName(init) !== "useState") return null;
  const stateId = declarator.id.elements[0];
  const setterId = declarator.id.elements[1];
  if (stateId?.type !== "Identifier" || setterId?.type !== "Identifier") return null;
  return { stateName: stateId.name, setterName: setterId.name, call: init };
}

function containsAsyncWork(node: Node): boolean {
  const isPromiseMethod =
    node.type === "CallExpression" &&
    node.callee.type === "MemberExpression" &&
    !node.callee.computed &&
    node.callee.property.type === "Identifier" &&
    (node.callee.property.name === "then" || node.callee.property.name === "catch");
  if (node.type === "AwaitExpression" || isPromiseMethod) return true;
  return forEachOwnAstChild(node, containsAsyncWork, (key) => key !== "tokens" && key !== "comments");
}

function collectCalledIdentifiers(root: Node): Set<string> {
  const called = new Set<string>();
  function visit(node: Node): void {
    if (node.type === "CallExpression") {
      const callee = unwrapExpression(node.callee);
      if (callee.type === "Identifier") called.add(callee.name);
    }
    forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  }
  visit(root);
  return called;
}

function hasIntersection(left: ReadonlySet<string>, right: ReadonlySet<string>): boolean {
  for (const item of left) {
    if (right.has(item)) return true;
  }
  return false;
}

function isEffectCall(call: ESTree.CallExpression): boolean {
  const name = callName(call);
  return name !== null && EFFECT_HOOK_NAMES.has(name);
}

function callName(call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return callee.name;
  if (callee.type === "MemberExpression" && !callee.computed && callee.property.type === "Identifier") {
    return callee.property.name;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Replace manual data, loading, and error useState triplets driven by async useEffect with RSC, use(), or TanStack Query.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      manualAsyncStateTriplet:
        "This component manages data, loading, and error state manually inside an async effect. Prefer React Server Components, React 19 `use()`, `useActionState`, or TanStack Query (`useQuery` / `useMutation`).",
    },
  },
  createOnce(context) {
    function checkFn(node: FnNode): void {
      inspectFunction(node, (effectNode) => {
        context.report({ node: effectNode, messageId: "manualAsyncStateTriplet" });
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        const text = context.sourceCode.text;
        return text.includes("useState") && (text.includes("useEffect") || text.includes("useLayoutEffect"));
      },
      FunctionDeclaration: checkFn,
      FunctionExpression: checkFn,
      ArrowFunctionExpression: checkFn,
    };
  },
});
