/**
 * @fileoverview no-manual-async-state-triplet — replace manual data/loading/error useState triplets driven by async useEffect.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { calleeName } from "../utils/logging.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-manual-async-state-triplet";
const EFFECT_HOOK_NAMES: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect"]);
const LOADING_NAME_RE = /^(?:is|has)?(?:loading|fetching|pending)(?:[A-Z0-9_].*)?$/iu;
const ERROR_NAME_RE = /^(?:(?:load|fetch|request|query)?error(?:Message)?|err)$/iu;
/** An error slot that starts as `false`. It can also belong to another action, so the effect has to set all three slots. */
const FAILED_NAME_RE = /^(?:(?:is|has|load|fetch|request|query|list)?failed)$/iu;

type FnNode = ESTree.Function | ESTree.ArrowFunctionExpression;

interface StateSlot {
  readonly stateName: string;
  readonly setterName: string;
  readonly call: ESTree.CallExpression;
}

interface TripletCandidate {
  readonly loading: StateSlot[];
  readonly error: StateSlot[];
  readonly failed: StateSlot[];
  readonly data: StateSlot[];
  readonly effects: ESTree.CallExpression[];
  readonly helpers: Map<string, Node>;
}

interface SetterBuckets {
  readonly loading: ReadonlySet<string>;
  readonly error: ReadonlySet<string>;
  readonly data: ReadonlySet<string>;
}

export function inspectFunction(node: FnNode, report: (target: Node) => void): void {
  if (node.body?.type !== "BlockStatement") return;
  const candidate = collectCandidate(node.body);
  const isFlagged = candidate.error.length === 0;
  const errors = isFlagged ? candidate.failed : candidate.error;
  const data = isFlagged ? candidate.data : [...candidate.data, ...candidate.failed];
  if (
    candidate.loading.length === 0 ||
    errors.length === 0 ||
    data.length === 0 ||
    candidate.effects.length === 0
  ) {
    return;
  }

  const buckets: SetterBuckets = {
    loading: new Set(candidate.loading.map((slot) => slot.setterName)),
    error: new Set(errors.map((slot) => slot.setterName)),
    data: new Set(data.map((slot) => slot.setterName)),
  };

  for (const effect of candidate.effects) {
    if (effectDrivesAsyncTriplet(effect, candidate.helpers, buckets, isFlagged)) {
      report(effect);
      return;
    }
  }
}

function effectDrivesAsyncTriplet(
  effect: ESTree.CallExpression,
  helpers: ReadonlyMap<string, Node>,
  buckets: SetterBuckets,
  needsAll: boolean,
): boolean {
  const callback = effect.arguments[0];
  if (callback === undefined) return false;
  const fn = unwrapExpression(callback);
  if ((fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") || fn.body === null) {
    return false;
  }
  const calledInEffect = collectCalledIdentifiers(fn.body);
  const helperBodies = [...calledInEffect].flatMap((name) => {
    const body = helpers.get(name);
    return body === undefined ? [] : [body];
  });
  const expandedBodies: Node[] = [fn.body, ...helperBodies];
  if (!expandedBodies.some(containsAsyncWork)) return false;
  const calledSetters = new Set(calledInEffect);
  for (const helperBody of helperBodies) {
    for (const name of collectCalledIdentifiers(helperBody)) calledSetters.add(name);
  }
  const setsLoading = hasIntersection(calledSetters, buckets.loading);
  const setsError = hasIntersection(calledSetters, buckets.error);
  return hasIntersection(calledSetters, buckets.data) && (needsAll ? setsLoading && setsError : setsLoading || setsError);
}

function collectCandidate(body: ESTree.BlockStatement): TripletCandidate {
  const candidate: TripletCandidate = {
    loading: [],
    error: [],
    failed: [],
    data: [],
    effects: [],
    helpers: new Map(),
  };
  for (const statement of body.body) {
    recordStatement(statement, candidate);
  }
  return candidate;
}

function recordStatement(statement: ESTree.Statement, candidate: TripletCandidate): void {
  if (statement.type === "FunctionDeclaration" && statement.id !== null && statement.body !== null) {
    candidate.helpers.set(statement.id.name, statement.body);
    return;
  }
  if (statement.type === "VariableDeclaration") {
    for (const declarator of statement.declarations) {
      const slot = extractStateSlot(declarator);
      if (slot !== null) {
        if (LOADING_NAME_RE.test(slot.stateName)) candidate.loading.push(slot);
        else if (ERROR_NAME_RE.test(slot.stateName)) candidate.error.push(slot);
        else if (FAILED_NAME_RE.test(slot.stateName) && startsFalse(slot.call)) candidate.failed.push(slot);
        else candidate.data.push(slot);
        continue;
      }
      recordHelperDeclarator(declarator, candidate.helpers);
    }
    return;
  }
  if (statement.type === "ExpressionStatement") {
    const expr = unwrapExpression(statement.expression);
    if (expr.type === "CallExpression" && isEffectCall(expr)) candidate.effects.push(expr);
  }
}

function startsFalse(call: ESTree.CallExpression): boolean {
  const initial = call.arguments[0];
  return initial?.type === "Literal" && initial.value === false;
}

function recordHelperDeclarator(declarator: ESTree.VariableDeclarator, helpers: Map<string, Node>): void {
  if (declarator.id.type !== "Identifier" || declarator.init === null) return;
  let init = unwrapExpression(declarator.init);
  if (init.type === "CallExpression" && calleeName(init.callee) === "useCallback") {
    const firstArg = init.arguments[0];
    if (firstArg === undefined || firstArg.type === "SpreadElement") return;
    init = unwrapExpression(firstArg);
  }
  if ((init.type === "ArrowFunctionExpression" || init.type === "FunctionExpression") && init.body !== null) {
    helpers.set(declarator.id.name, init.body);
  }
}

function extractStateSlot(declarator: ESTree.VariableDeclarator): StateSlot | null {
  if (declarator.init === null || declarator.id.type !== "ArrayPattern" || declarator.id.elements.length < 2) return null;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "CallExpression" || calleeName(init.callee) !== "useState") return null;
  const stateId = declarator.id.elements[0];
  const setterId = declarator.id.elements[1];
  if (stateId?.type !== "Identifier" || setterId?.type !== "Identifier") return null;
  return { stateName: stateId.name, setterName: setterId.name, call: init };
}

function containsAsyncWork(node: Node): boolean {
  const promiseMethod =
    node.type === "CallExpression" && node.callee.type === "MemberExpression"
      ? getPropertyName(node.callee)
      : null;
  const isPromiseMethod = promiseMethod === "then" || promiseMethod === "catch" || promiseMethod === "finally";
  if (node.type === "AwaitExpression" || (node.type === "ForOfStatement" && node.await) || isPromiseMethod) return true;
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
  const name = calleeName(call.callee);
  return name !== null && EFFECT_HOOK_NAMES.has(name);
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
