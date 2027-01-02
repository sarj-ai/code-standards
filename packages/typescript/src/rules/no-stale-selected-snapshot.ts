/**
 * @fileoverview no-stale-selected-snapshot — do not store a snapshot item from a live-refreshed collection in state and render its fields without syncing on refresh.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, isNullish, outerExpression, parentOf, rootIdentifier, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { calledName, type FunctionNode, isProductCode } from "./_server-reads.js";

const NAME = "no-stale-selected-snapshot";
const MAX_PROPAGATION_PASSES = 8;
const MIN_RENDERED_DETAIL_PROPS = 2;

const LIVE_REFRESH_TEXT = /\b(?:setInterval|setTimeout|useInterval|usePoll(?:ing)?|refetchInterval|refreshInterval|EventSource|WebSocket)\b/u;
const POLL_HOOK_NAME = /^usePoll(?:ing)?$/u;
const QUERY_HOOK_NAMES: ReadonlySet<string> = new Set([
  "useQuery",
  "useSuspenseQuery",
  "useInfiniteQuery",
  "useSuspenseInfiniteQuery",
]);
const SWR_HOOK_NAMES: ReadonlySet<string> = new Set(["useSWR", "useSWRInfinite"]);
const GLOBAL_TIMER_OWNERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const COLLECTION_TRANSFORM_METHODS: ReadonlySet<string> = new Set([
  "filter",
  "map",
  "flatMap",
  "slice",
  "reverse",
  "toReversed",
  "sort",
  "toSorted",
  "concat",
  "flat",
  "values",
  "entries",
]);
const ITERATION_METHODS: ReadonlySet<string> = new Set(["map", "forEach", "flatMap"]);
const ITEM_LOOKUP_METHODS: ReadonlySet<string> = new Set(["find", "at", "get"]);
const NON_DATA_HOOK_PROPS: ReadonlySet<string> = new Set([
  "loading",
  "isLoading",
  "error",
  "reload",
  "refetch",
  "mutate",
  "refresh",
  "isValidating",
  "isFetching",
  "isPending",
  "isError",
  "isSuccess",
  "status",
  "lastUpdated",
  "updatedAt",
  "fetching",
  "pause",
  "resume",
]);
const SCALAR_COLLECTION_PROPS: ReadonlySet<string> = new Set([
  "length",
  "size",
  "total",
  "count",
  "limit",
  "offset",
  "page",
  "matched",
  "available",
  "booked",
  "stats",
  "error",
  "loading",
]);
const NON_DATA_STREAM_EVENTS: ReadonlySet<string> = new Set(["open", "close", "error"]);
const NON_DETAIL_JSX_PROPS: ReadonlySet<string> = new Set([
  "key",
  "ref",
  "open",
  "isOpen",
  "visible",
  "show",
  "className",
  "style",
  "id",
]);
const NON_COLLECTION_JSX_PROPS: ReadonlySet<string> = new Set([
  "key",
  "ref",
  "open",
  "isOpen",
  "visible",
  "show",
  "className",
  "style",
  "id",
  "loading",
  "isLoading",
  "disabled",
  "title",
  "label",
  "placeholder",
  "variant",
  "size",
  "lang",
  "dir",
  "emptyText",
  "emptyState",
  "columns",
  "sortBy",
  "sortDir",
  "sortOrder",
  "sort",
  "filter",
  "filters",
  "search",
  "query",
  "page",
  "pageSize",
  "limit",
  "offset",
  "total",
  "selected",
  "selectedId",
  "activeId",
  "header",
  "footer",
]);
const STANDARD_COLLECTION_PROPS: ReadonlySet<string> = new Set(["rows", "items", "data", "records", "list", "entries"]);
const GENERIC_SELECTION_VERBS: ReadonlySet<string> = new Set([
  "select",
  "click",
  "open",
  "inspect",
  "view",
  "pick",
  "focus",
  "highlight",
  "row",
  "item",
  "rowclick",
  "itemclick",
  "selectrow",
  "selectitem",
]);
const PRIMITIVE_TS_NODES: ReadonlySet<string> = new Set([
  "TSStringKeyword",
  "TSNumberKeyword",
  "TSBooleanKeyword",
  "TSBigIntKeyword",
  "TSSymbolKeyword",
  "TSNullKeyword",
  "TSUndefinedKeyword",
  "TSVoidKeyword",
  "TSLiteralType",
  "TSTemplateLiteralType",
]);
const CONTAINER_TYPE_NAMES: ReadonlySet<string> = new Set(["Array", "ReadonlyArray", "Set", "ReadonlySet", "Map", "ReadonlyMap"]);

const EDIT_STATE_NAME = /^(?:edit(?:ing)?|resum(?:e|ing)|draft|renam(?:e|ing))(?:[A-Z_\d]|$)|(?:ToEdit|ForEdit|Draft)$/u;
const CONFIRM_STATE_NAME = /^(?:delet(?:e|ing)|confirm(?:ing)?|stop(?:ping)?|pendingDelete|remov(?:e|ing)|archiv(?:e|ing)|activat(?:e|ing)|deactivat(?:e|ing)|cancel(?:l?ing)|revok(?:e|ing)|disabl(?:e|ing))(?:[A-Z_\d]|$)|(?:ToDelete|ToRemove|ToCancel|ToStop|ToConfirm|ToArchive)$/u;
const SEED_PROP_NAME = /^(?:initial|default|seed)(?:[A-Z_]|$)/u;
const SELECTION_CALLBACK_PROP = /^on(?:Select|Row|Item|Click|Open|Inspect|View|Pick|Focus|Highlight)/u;
const CONTROLLED_SELECTION_CALLBACK = /^on(?:Select|Row|Item|Click|Open(?!Change)|Inspect|View|Pick|Focus|Highlight|Change|ValueChange)/u;
const SELECTION_CALLBACK_PREFIX = /^on(?:Select|Open|Inspect|View|Pick|Focus|Highlight|Click)/u;
const EVENT_HANDLER_PROP = /^on[A-Z]/u;
const STYLE_OR_META_JSX_PROP = /^(?:className|class|style|key|aria-[a-z-]+|data-[a-z-]+)$/u;
const RETRY_COUNTER_NAME = /^(?:attempt|attempts|retry|retries|retryCount|tries|tryCount)$/iu;
const ERROR_STATUS_PROP = /^(?:ok|status|statusCode)$/u;
const CONFIRM_ELEMENT_NAME = /(?:Confirm|AlertDialog|DeleteDialog|DeleteModal|RemoveDialog|RemoveModal)/u;
const EDIT_ELEMENT_NAME = /(?:Form|Wizard|Editor|Composer|Builder|Creator)$|^Edit[A-Z]/u;
const ID_LIKE_PROP = /^(?:id|key|uuid|code|slug|number)$|(?:_id|Id|_number|Number|_key|Key)$/u;

interface StateTuple {
  readonly declarator: ESTree.VariableDeclarator;
  readonly call: ESTree.CallExpression;
  readonly stateVar: TsVariable;
  readonly setterVar: TsVariable;
}

interface LiveSource {
  readonly variable: TsVariable;
  readonly name: string;
  readonly mechanism: string;
  readonly refreshFunctions: Set<FunctionNode>;
}

interface ComponentData {
  readonly owner: FunctionNode;
  readonly nodes: readonly Node[];
  readonly states: readonly StateTuple[];
  readonly setterMap: ReadonlyMap<TsVariable, StateTuple>;
  readonly localFns: ReadonlyMap<TsVariable, FunctionNode>;
}

// Collect all useState tuples grouped by their directly enclosing function.
function groupStatesByOwner(source: SourceCode): ReadonlyMap<FunctionNode, StateTuple[]> {
  const byOwner = new Map<FunctionNode, StateTuple[]>();
  const visit = (node: Node): void => {
    if (node.type === "VariableDeclarator") {
      const tuple = extractStateTuple(source, node);
      if (tuple !== null) {
        const owner = enclosingFunction(node);
        if (owner !== null) {
          const list = byOwner.get(owner) ?? [];
          list.push(tuple);
          byOwner.set(owner, list);
        }
      }
    }
    forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(source.ast);
  return byOwner;
}

function extractStateTuple(source: SourceCode, declarator: ESTree.VariableDeclarator): StateTuple | null {
  if (declarator.id.type !== "ArrayPattern" || declarator.init === null) return null;
  const [stateId, setterId] = declarator.id.elements;
  const call = unwrapExpression(declarator.init);
  if (stateId?.type !== "Identifier" || setterId?.type !== "Identifier" || call.type !== "CallExpression" || !reactHook(source, call.callee, "useState")) {
    return null;
  }
  const declared = source.getDeclaredVariables(declarator) as TsVariable[];
  const stateVar = declared.find((v) => v.identifiers.includes(stateId));
  const setterVar = declared.find((v) => v.identifiers.includes(setterId));
  if (stateVar === undefined || setterVar === undefined || !stableValueBinding(setterVar)) return null;
  return { declarator, call, stateVar, setterVar };
}

function buildComponentData(source: SourceCode, owner: FunctionNode, states: readonly StateTuple[]): ComponentData {
  const nodes: Node[] = [];
  if (owner.body !== null) {
    const collect = (node: Node): void => {
      if (node.type.startsWith("TS") && node.type !== "TSAsExpression" && node.type !== "TSNonNullExpression" && node.type !== "TSSatisfiesExpression" && node.type !== "TSTypeAssertion") return;
      nodes.push(node);
      forEachOwnAstChild(node, collect, (key) => key !== "tokens" && key !== "comments");
    };
    collect(owner.body);
  }
  const setterMap = new Map(states.map((tuple) => [tuple.setterVar, tuple]));
  const localFns = collectLocalFunctions(source, nodes);
  return { owner, nodes, states, setterMap, localFns };
}

function collectLocalFunctions(source: SourceCode, nodes: readonly Node[]): ReadonlyMap<TsVariable, FunctionNode> {
  const map = new Map<TsVariable, FunctionNode>();
  for (const node of nodes) {
    if (node.type === "FunctionDeclaration" && node.id !== null) {
      const fnVar = (source.getDeclaredVariables(node) as TsVariable[])[0];
      if (fnVar !== undefined) map.set(fnVar, node);
    } else if (node.type === "VariableDeclarator" && node.id.type === "Identifier" && node.init !== null) {
      const fn = unwrapCallbackFunction(source, node.init);
      const fnVar = fn === null ? undefined : (source.getDeclaredVariables(node) as TsVariable[])[0];
      if (fn !== null && fnVar !== undefined) map.set(fnVar, fn);
    }
  }
  return map;
}

function unwrapCallbackFunction(source: SourceCode, node: Node): FunctionNode | null {
  const value = unwrapExpression(node);
  if (isFunction(value)) return value;
  if (value.type === "CallExpression" && (reactHook(source, value.callee, "useCallback") || reactHook(source, value.callee, "useEffectEvent"))) {
    const arg = value.arguments[0];
    return arg === undefined ? null : unwrapCallbackFunction(source, arg);
  }
  return null;
}

function resolveVariable(source: SourceCode, node: Node): TsVariable | null {
  return node.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
}

function resolveLocalFunction(source: SourceCode, comp: ComponentData, node: Node): FunctionNode | null {
  const unwrapped = unwrapCallbackFunction(source, node);
  if (unwrapped !== null) return unwrapped;
  const value = unwrapExpression(node);
  if (value.type !== "Identifier") return null;
  const binding = resolveVariable(source, value);
  return binding === null ? null : comp.localFns.get(binding) ?? null;
}

// Compute all local functions reachable from the entry functions inside the component.
function reachableFunctions(source: SourceCode, comp: ComponentData, entries: readonly FunctionNode[]): Set<FunctionNode> {
  const visited = new Set<FunctionNode>();
  const queue: FunctionNode[] = [...entries];
  while (queue.length > 0) {
    const fn = queue.pop();
    if (fn === undefined || visited.has(fn) || fn.body === null) continue;
    visited.add(fn);
    walkFunctionCalls(fn.body, (call) => {
      const callee = unwrapChain(call.callee);
      const direct = resolveLocalFunction(source, comp, callee);
      if (direct !== null && !visited.has(direct)) queue.push(direct);
      if (callee.type === "MemberExpression" && getPropertyName(callee) === "then" && call.arguments[0] !== undefined) {
        const thenFn = resolveLocalFunction(source, comp, call.arguments[0]);
        if (thenFn !== null && !visited.has(thenFn)) queue.push(thenFn);
      }
    });
  }
  return visited;
}

function walkFunctionCalls(root: Node, onCall: (call: ESTree.CallExpression) => void): void {
  const visit = (node: Node): void => {
    if (node.type === "CallExpression") onCall(node);
    forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(root);
}

// Find all React state tuples updated inside the reachable functions.
function settersUpdatedIn(source: SourceCode, comp: ComponentData, fns: ReadonlySet<FunctionNode>): readonly StateTuple[] {
  const updated = new Set<StateTuple>();
  for (const fn of fns) {
    if (fn.body === null) continue;
    walkFunctionCalls(fn.body, (call) => {
      const callee = unwrapChain(call.callee);
      const directVar = resolveVariable(source, callee);
      const directTuple = directVar === null ? undefined : comp.setterMap.get(directVar);
      if (directTuple !== undefined) updated.add(directTuple);
      if (callee.type === "MemberExpression" && getPropertyName(callee) === "then") {
        const arg = call.arguments[0];
        const argVar = arg === undefined ? null : resolveVariable(source, unwrapExpression(arg));
        const argTuple = argVar === null ? undefined : comp.setterMap.get(argVar);
        if (argTuple !== undefined) updated.add(argTuple);
      }
    });
  }
  return [...updated];
}

function findLiveSources(source: SourceCode, comp: ComponentData): Map<TsVariable, LiveSource> {
  const sources = new Map<TsVariable, LiveSource>();
  addHookLiveSources(source, comp, sources);
  addIntervalLiveSources(source, comp, sources);
  addRecursiveTimeoutLiveSources(source, comp, sources);
  addStreamLiveSources(source, comp, sources);
  propagateEffectLiveSources(source, comp, sources);
  return sources;
}

function registerLiveSource(
  sources: Map<TsVariable, LiveSource>,
  variable: TsVariable,
  mechanism: string,
  refreshFunctions: ReadonlySet<FunctionNode>,
): void {
  const existing = sources.get(variable);
  if (existing !== undefined) {
    for (const fn of refreshFunctions) existing.refreshFunctions.add(fn);
    return;
  }
  sources.set(variable, {
    variable,
    name: variable.name,
    mechanism,
    refreshFunctions: new Set(refreshFunctions),
  });
}

function addHookLiveSources(source: SourceCode, comp: ComponentData, sources: Map<TsVariable, LiveSource>): void {
  for (const node of comp.nodes) {
    if (node.type !== "VariableDeclarator" || node.init === null || enclosingFunction(node) !== comp.owner) continue;
    const call = unwrapChain(node.init);
    if (call.type !== "CallExpression") continue;
    const info = classifyLiveHookCall(call);
    if (info === null) continue;
    const callbacks = collectOptionCallbacks(source, comp, call);
    const vars = extractHookDataVariables(source, node, info.onlyDataProp);
    for (const variable of vars) {
      registerLiveSource(sources, variable, info.mechanism, callbacks);
    }
  }
}

function classifyLiveHookCall(call: ESTree.CallExpression): { readonly mechanism: string; readonly onlyDataProp: boolean } | null {
  const name = calledName(unwrapChain(call.callee));
  if (name === null) return null;
  if (POLL_HOOK_NAME.test(name)) return { mechanism: `\`${name}\``, onlyDataProp: false };
  if (QUERY_HOOK_NAMES.has(name) && hasLiveIntervalOption(call, "refetchInterval")) {
    return { mechanism: `\`${name}\` (\`refetchInterval\`)`, onlyDataProp: true };
  }
  if (SWR_HOOK_NAMES.has(name) && hasLiveIntervalOption(call, "refreshInterval")) {
    return { mechanism: `\`${name}\` (\`refreshInterval\`)`, onlyDataProp: true };
  }
  return null;
}

function hasLiveIntervalOption(call: ESTree.CallExpression, optionName: string): boolean {
  for (const arg of call.arguments) {
    const expr = unwrapExpression(arg);
    if (expr.type !== "ObjectExpression") continue;
    let intervalValue: Node | undefined;
    let disabledByEnabled = false;
    for (const prop of expr.properties) {
      if (prop.type !== "Property") continue;
      const key = getPropertyName(prop);
      if (key === "enabled" && isStaticFalse(prop.value)) disabledByEnabled = true;
      else if (key === optionName) intervalValue = prop.value;
    }
    if (intervalValue !== undefined) return !disabledByEnabled && !isStaticallyDisabledInterval(intervalValue);
  }
  return false;
}

function isStaticFalse(node: Node): boolean {
  const value = unwrapExpression(node);
  return value.type === "Literal" && value.value === false;
}

function isStaticallyDisabledInterval(node: Node | undefined): boolean {
  if (node === undefined) return false;
  const value = unwrapExpression(node);
  if (isNullish(value)) return true;
  if (value.type === "Literal") return value.value === false || value.value === 0 || value.value === "";
  if (isFunction(value) && value.body !== null) {
    if (value.body.type !== "BlockStatement") return isStaticallyDisabledInterval(value.body);
    const [only] = value.body.body;
    if (value.body.body.length === 1 && only?.type === "ReturnStatement") {
      return isStaticallyDisabledInterval(only.argument ?? undefined);
    }
  }
  return false;
}

function collectOptionCallbacks(source: SourceCode, comp: ComponentData, call: ESTree.CallExpression): Set<FunctionNode> {
  const entries: FunctionNode[] = [];
  for (const arg of call.arguments) {
    const expr = unwrapExpression(arg);
    if (expr.type !== "ObjectExpression") continue;
    for (const prop of expr.properties) {
      if (prop.type !== "Property") continue;
      const fn = resolveLocalFunction(source, comp, prop.value);
      if (fn !== null) entries.push(fn);
    }
  }
  return reachableFunctions(source, comp, entries);
}

function extractHookDataVariables(source: SourceCode, declarator: ESTree.VariableDeclarator, onlyDataProp: boolean): readonly TsVariable[] {
  const declared = source.getDeclaredVariables(declarator) as TsVariable[];
  switch (declarator.id.type) {
    case "Identifier":
      return declared;
    case "ArrayPattern": {
      const first = declarator.id.elements[0];
      return first?.type === "Identifier" ? declared.filter((v) => v.identifiers.includes(first)) : [];
    }
    case "ObjectPattern": {
      const dataIds = new Set<Node>();
      for (const prop of declarator.id.properties) {
        if (prop.type !== "Property") continue;
        const key = getPropertyName(prop);
        if (key === null || (onlyDataProp ? key !== "data" : NON_DATA_HOOK_PROPS.has(key))) continue;
        collectPatternIdentifiers(prop.value, dataIds);
      }
      return declared.filter((v) => v.identifiers.some((id) => dataIds.has(id)));
    }
    case "AssignmentPattern":
      return [];
  }
}

function collectPatternIdentifiers(pattern: Node, out: Set<Node>): void {
  if (pattern.type === "Identifier") {
    out.add(pattern);
  } else if (pattern.type === "AssignmentPattern") {
    collectPatternIdentifiers(pattern.left, out);
  } else if (pattern.type === "ObjectPattern") {
    for (const prop of pattern.properties) {
      if (prop.type === "Property") collectPatternIdentifiers(prop.value, out);
      else if (prop.type === "RestElement") collectPatternIdentifiers(prop.argument, out);
    }
  } else if (pattern.type === "ArrayPattern") {
    for (const elem of pattern.elements) {
      if (elem !== null) collectPatternIdentifiers(elem.type === "RestElement" ? elem.argument : elem, out);
    }
  }
}

function addIntervalLiveSources(source: SourceCode, comp: ComponentData, sources: Map<TsVariable, LiveSource>): void {
  for (const node of comp.nodes) {
    if (node.type !== "CallExpression") continue;
    const mechanism = intervalMechanism(node);
    const firstArg = node.arguments[0];
    if (mechanism === null || firstArg === undefined) continue;
    const callback = resolveLocalFunction(source, comp, firstArg);
    if (callback === null) continue;
    const reached = reachableFunctions(source, comp, [callback]);
    for (const tuple of settersUpdatedIn(source, comp, reached)) {
      registerLiveSource(sources, tuple.stateVar, mechanism, reached);
    }
  }
}

function intervalMechanism(call: ESTree.CallExpression): string | null {
  const callee = unwrapChain(call.callee);
  if (isGlobalTimerCallee(callee, "setInterval")) return "`setInterval`";
  if (calledName(callee) === "useInterval" && !isStaticallyDisabledInterval(call.arguments[1])) {
    return "`useInterval`";
  }
  return null;
}

// Detect self-rescheduling setTimeout polling loops without flagging one-shot or catch-only retry timers.
function addRecursiveTimeoutLiveSources(source: SourceCode, comp: ComponentData, sources: Map<TsVariable, LiveSource>): void {
  for (const node of comp.nodes) {
    if (node.type !== "CallExpression" || !isGlobalTimerCallee(unwrapChain(node.callee), "setTimeout")) continue;
    const firstArg = node.arguments[0];
    if (firstArg === undefined) continue;
    const callback = resolveLocalFunction(source, comp, firstArg);
    if (callback === null) continue;
    const reached = reachableFunctions(source, comp, [callback]);
    const rescheduler = [...reached].find((fn) => contains(fn, node));
    if (rescheduler === undefined || isInsideErrorRetryHandler(node, rescheduler)) continue;
    for (const tuple of settersUpdatedIn(source, comp, reached)) {
      registerLiveSource(sources, tuple.stateVar, "`setTimeout`", reached);
    }
  }
}

function isInsideErrorRetryHandler(node: Node, stopAt: FunctionNode): boolean {
  let current = parentOf(node);
  while (current !== null && current !== stopAt) {
    if (
      current.type === "CatchClause" ||
      (current.type === "CallExpression" && getPropertyName(unwrapChain(current.callee)) === "catch") ||
      (current.type === "IfStatement" && contains(current.consequent, node) && isErrorOrRetryGuard(current.test))
    ) {
      return true;
    }
    current = parentOf(current);
  }
  return false;
}

function isErrorOrRetryGuard(test: Node): boolean {
  const expr = unwrapChain(test);
  if (expr.type === "LogicalExpression") {
    return isErrorOrRetryGuard(expr.left) || isErrorOrRetryGuard(expr.right);
  }
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const inner = unwrapChain(expr.argument);
    return inner.type === "MemberExpression" && getPropertyName(inner) === "ok";
  }
  if (expr.type === "BinaryExpression" && expr.left.type !== "PrivateIdentifier") {
    return isBoundedRetryComparison(expr) || isErrorStatusComparison(expr);
  }
  return false;
}

function isBoundedRetryComparison(expr: Extract<Node, { type: "BinaryExpression" }>): boolean {
  if (expr.operator !== "<" && expr.operator !== "<=") return false;
  const left = unwrapExpression(expr.left);
  return left.type === "Identifier" && RETRY_COUNTER_NAME.test(left.name);
}

function isErrorStatusComparison(expr: Extract<Node, { type: "BinaryExpression" }>): boolean {
  const left = unwrapChain(expr.left);
  if (left.type !== "MemberExpression") return false;
  const prop = getPropertyName(left);
  if (prop === null || !ERROR_STATUS_PROP.test(prop)) return false;
  if (prop === "ok") return (expr.operator === "===" || expr.operator === "==") && isStaticFalse(expr.right);
  const right = unwrapExpression(expr.right);
  return (
    right.type === "Literal" &&
    typeof right.value === "number" &&
    (expr.operator === ">=" || expr.operator === ">" || expr.operator === "!==" || expr.operator === "!=")
  );
}

function isGlobalTimerCallee(callee: Node, timerName: string): boolean {
  if (callee.type === "Identifier" && callee.name === timerName) return true;
  if (callee.type === "MemberExpression" && getPropertyName(callee) === timerName) {
    const obj = unwrapExpression(callee.object);
    return obj.type === "Identifier" && GLOBAL_TIMER_OWNERS.has(obj.name);
  }
  return false;
}

function addStreamLiveSources(source: SourceCode, comp: ComponentData, sources: Map<TsVariable, LiveSource>): void {
  for (const node of comp.nodes) {
    if (node.type !== "NewExpression") continue;
    const streamKind = streamKindOf(node);
    if (streamKind === null) continue;
    const handlers = findStreamHandlers(source, comp, node);
    if (handlers.length === 0) continue;
    const reached = reachableFunctions(source, comp, handlers);
    for (const tuple of settersUpdatedIn(source, comp, reached)) {
      registerLiveSource(sources, tuple.stateVar, `\`${streamKind}\``, reached);
    }
  }
}

function streamKindOf(expr: ESTree.NewExpression): string | null {
  const callee = unwrapChain(expr.callee);
  const name = calledName(callee);
  return name === "EventSource" || name === "WebSocket" ? name : null;
}

function findStreamHandlers(source: SourceCode, comp: ComponentData, newExpr: ESTree.NewExpression): readonly FunctionNode[] {
  const outer = outerExpression(newExpr);
  const parent = parentOf(outer);
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") {
    const streamVar = (source.getDeclaredVariables(parent) as TsVariable[])[0];
    return streamVar === undefined ? [] : collectVarStreamHandlers(source, comp, streamVar);
  }
  if (parent?.type === "AssignmentExpression" && parent.right === outer) {
    return collectAssignedStreamHandlers(source, comp, parent.left);
  }
  const direct = handlerAttachedTo(source, comp, outer);
  return direct === null ? [] : [direct];
}

function collectVarStreamHandlers(source: SourceCode, comp: ComponentData, streamVar: TsVariable): readonly FunctionNode[] {
  const handlers: FunctionNode[] = [];
  for (const ref of streamVar.references) {
    if (!ref.isRead()) continue;
    const handler = handlerAttachedTo(source, comp, ref.identifier);
    if (handler !== null) handlers.push(handler);
  }
  return handlers;
}

function collectAssignedStreamHandlers(source: SourceCode, comp: ComponentData, lhs: Node): readonly FunctionNode[] {
  const target = unwrapExpression(lhs);
  if (target.type === "Identifier") {
    const streamVar = resolveVariable(source, target);
    return streamVar === null ? [] : collectVarStreamHandlers(source, comp, streamVar);
  }
  if (target.type !== "MemberExpression" || getPropertyName(target) !== "current") return [];
  const refVar = resolveVariable(source, unwrapExpression(target.object));
  if (refVar === null) return [];
  const handlers: FunctionNode[] = [];
  for (const ref of refVar.references) {
    if (!ref.isRead()) continue;
    const member = parentOf(outerExpression(ref.identifier));
    if (member?.type !== "MemberExpression" || getPropertyName(member) !== "current") continue;
    const handler = handlerAttachedTo(source, comp, outerExpression(member));
    if (handler !== null) handlers.push(handler);
  }
  return handlers;
}

function handlerAttachedTo(source: SourceCode, comp: ComponentData, receiver: Node): FunctionNode | null {
  const base = parentOf(receiver)?.type === "ChainExpression" ? (parentOf(receiver) as Node) : receiver;
  const member = parentOf(base);
  if (member?.type !== "MemberExpression" || unwrapChain(member.object) !== unwrapChain(base)) return null;
  const prop = getPropertyName(member);
  const memberParent = parentOf(member);
  if (prop === "onmessage" && memberParent?.type === "AssignmentExpression" && memberParent.left === member) {
    return resolveLocalFunction(source, comp, memberParent.right);
  }
  if (prop === "addEventListener" && memberParent?.type === "CallExpression" && memberParent.callee === member) {
    const eventName = staticString(memberParent.arguments[0]);
    const listener = memberParent.arguments[1];
    if ((eventName !== null && NON_DATA_STREAM_EVENTS.has(eventName)) || listener === undefined) return null;
    return resolveLocalFunction(source, comp, listener);
  }
  return null;
}

// Propagate live refresh when a timer-updated trigger state drives an async effect.
function propagateEffectLiveSources(source: SourceCode, comp: ComponentData, sources: Map<TsVariable, LiveSource>): void {
  for (const node of comp.nodes) {
    if (node.type !== "CallExpression" || (!reactHook(source, node.callee, "useEffect") && !reactHook(source, node.callee, "useLayoutEffect"))) continue;
    const depsArg = node.arguments[1];
    if (depsArg?.type !== "ArrayExpression") continue;
    const triggerSource = depsArg.elements
      .map((el) => (el !== null ? sources.get(resolveVariable(source, unwrapExpression(el)) as TsVariable) : undefined))
      .find((src) => src !== undefined);
    const effectArg = node.arguments[0];
    if (triggerSource === undefined || effectArg === undefined) continue;
    const effectFn = resolveLocalFunction(source, comp, effectArg);
    if (effectFn === null) continue;
    const reached = reachableFunctions(source, comp, [effectFn]);
    if (!containsAsyncRead(reached)) continue;
    for (const tuple of settersUpdatedIn(source, comp, reached)) {
      if (tuple.stateVar !== triggerSource.variable) {
        registerLiveSource(sources, tuple.stateVar, triggerSource.mechanism, reached);
      }
    }
  }
}

function containsAsyncRead(fns: ReadonlySet<FunctionNode>): boolean {
  for (const fn of fns) {
    if (fn.body === null) continue;
    let found = false;
    const visit = (node: Node): boolean => {
      if (node.type === "AwaitExpression") return (found = true);
      if (node.type === "CallExpression") {
        const callee = unwrapChain(node.callee);
        if (callee.type === "MemberExpression" && getPropertyName(callee) === "then") return (found = true);
      }
      return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
    };
    visit(fn.body);
    if (found) return true;
  }
  return false;
}

// Trace derived collections and item variables from live sources via fixed-point passes.
function traceCollectionsAndItems(
  source: SourceCode,
  comp: ComponentData,
  liveSources: ReadonlyMap<TsVariable, LiveSource>,
): { readonly derived: Map<TsVariable, LiveSource>; readonly itemVars: Map<TsVariable, LiveSource> } {
  const derived = new Map<TsVariable, LiveSource>(liveSources);
  const itemVars = new Map<TsVariable, LiveSource>();
  for (let pass = 0; pass < MAX_PROPAGATION_PASSES; pass += 1) {
    const before = derived.size + itemVars.size;
    propagateDerivedDeclarations(source, comp, derived, itemVars);
    propagateHelperParams(source, comp, derived, itemVars);
    propagateIterationItems(source, comp, derived, itemVars);
    propagateMutatedContainers(source, comp, derived, itemVars);
    if (derived.size + itemVars.size === before) break;
  }
  return { derived, itemVars };
}

function propagateDerivedDeclarations(
  source: SourceCode,
  comp: ComponentData,
  derived: Map<TsVariable, LiveSource>,
  itemVars: Map<TsVariable, LiveSource>,
): void {
  for (const node of comp.nodes) {
    if (node.type !== "VariableDeclarator" || node.init === null) continue;
    const colSrc = collectionSourceOf(source, comp, node.init, derived);
    if (colSrc !== null) {
      bindCollectionPattern(source, node, colSrc, derived);
      continue;
    }
    const itemSrc = itemSourceOf(source, comp, node.init, derived, itemVars);
    if (itemSrc !== null && node.id.type === "Identifier") {
      const bound = (source.getDeclaredVariables(node) as TsVariable[])[0];
      if (bound !== undefined) itemVars.set(bound, itemSrc);
    }
  }
}

function bindCollectionPattern(
  source: SourceCode,
  declarator: ESTree.VariableDeclarator,
  liveSource: LiveSource,
  derived: Map<TsVariable, LiveSource>,
): void {
  const declared = source.getDeclaredVariables(declarator) as TsVariable[];
  if (declarator.id.type === "Identifier") {
    for (const v of declared) derived.set(v, liveSource);
    return;
  }
  if (declarator.id.type !== "ObjectPattern") return;
  const ids = new Set<Node>();
  for (const prop of declarator.id.properties) {
    if (prop.type !== "Property") continue;
    const key = getPropertyName(prop);
    if (key === null || SCALAR_COLLECTION_PROPS.has(key)) continue;
    collectPatternIdentifiers(prop.value, ids);
  }
  for (const v of declared) {
    if (v.identifiers.some((id) => ids.has(id))) derived.set(v, liveSource);
  }
}

function propagateHelperParams(
  source: SourceCode,
  comp: ComponentData,
  derived: Map<TsVariable, LiveSource>,
  itemVars: Map<TsVariable, LiveSource>,
): void {
  for (const node of comp.nodes) {
    if (node.type !== "CallExpression") continue;
    const fn = resolveLocalFunction(source, comp, unwrapChain(node.callee));
    if (fn === null) continue;
    const declared = source.getDeclaredVariables(fn) as TsVariable[];
    for (let index = 0; index < node.arguments.length; index += 1) {
      const arg = node.arguments[index];
      const param = fn.params[index];
      if (arg === undefined || param?.type !== "Identifier") continue;
      const paramVar = declared.find((v) => v.identifiers.includes(param));
      if (paramVar === undefined) continue;
      const colSrc = collectionSourceOf(source, comp, arg, derived);
      if (colSrc !== null) derived.set(paramVar, colSrc);
      const itemSrc = itemSourceOf(source, comp, arg, derived, itemVars);
      if (itemSrc !== null) itemVars.set(paramVar, itemSrc);
    }
  }
}

function propagateIterationItems(
  source: SourceCode,
  comp: ComponentData,
  derived: Map<TsVariable, LiveSource>,
  itemVars: Map<TsVariable, LiveSource>,
): void {
  for (const node of comp.nodes) {
    if (node.type === "CallExpression") {
      recordIterationCallbackItem(source, comp, node, derived, itemVars);
    } else if (node.type === "ForOfStatement") {
      recordForOfItem(source, comp, node, derived, itemVars);
    }
  }
}

function recordIterationCallbackItem(
  source: SourceCode,
  comp: ComponentData,
  call: ESTree.CallExpression,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: Map<TsVariable, LiveSource>,
): void {
  const callee = unwrapChain(call.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  const cbArg = call.arguments[0];
  if (callee.type !== "MemberExpression" || method === null || !ITERATION_METHODS.has(method) || cbArg === undefined) return;
  const src = collectionSourceOf(source, comp, callee.object, derived);
  const cb = src === null ? null : resolveLocalFunction(source, comp, cbArg);
  const firstParam = cb?.params[0];
  if (src === null || cb === null || firstParam?.type !== "Identifier") return;
  const paramVar = (source.getDeclaredVariables(cb) as TsVariable[]).find((v) => v.identifiers.includes(firstParam));
  if (paramVar !== undefined) itemVars.set(paramVar, src);
}

function recordForOfItem(
  source: SourceCode,
  comp: ComponentData,
  stmt: ESTree.ForOfStatement,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: Map<TsVariable, LiveSource>,
): void {
  if (stmt.left.type !== "VariableDeclaration") return;
  const firstDecl = stmt.left.declarations[0];
  const src = firstDecl?.id.type === "Identifier" ? collectionSourceOf(source, comp, stmt.right, derived) : null;
  if (src === null || firstDecl === undefined) return;
  const loopVar = (source.getDeclaredVariables(firstDecl) as TsVariable[])[0];
  if (loopVar !== undefined) itemVars.set(loopVar, src);
}

function propagateMutatedContainers(
  source: SourceCode,
  comp: ComponentData,
  derived: Map<TsVariable, LiveSource>,
  itemVars: Map<TsVariable, LiveSource>,
): void {
  for (const node of comp.nodes) {
    if (node.type !== "CallExpression") continue;
    const callee = unwrapChain(node.callee);
    if (callee.type !== "MemberExpression") continue;
    const method = getPropertyName(callee);
    if (method !== "push" && method !== "set") continue;
    const valueArg = method === "push" ? node.arguments[0] : node.arguments[1];
    const itemSrc = valueArg === undefined ? null : itemSourceOf(source, comp, valueArg, derived, itemVars);
    if (itemSrc === null) continue;
    const root = rootIdentifier(callee.object);
    const containerVar = root === null ? null : resolveVariable(source, root);
    if (containerVar !== null) derived.set(containerVar, itemSrc);
  }
}

function collectionSourceOf(
  source: SourceCode,
  comp: ComponentData,
  node: Node,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited = new Set<FunctionNode>(),
): LiveSource | null {
  const expr = unwrapChain(node);
  switch (expr.type) {
    case "Identifier": {
      const binding = resolveVariable(source, expr);
      return binding === null ? null : derived.get(binding) ?? null;
    }
    case "MemberExpression": {
      const prop = getPropertyName(expr);
      return prop !== null && SCALAR_COLLECTION_PROPS.has(prop)
        ? null
        : collectionSourceOf(source, comp, expr.object, derived, visited);
    }
    case "LogicalExpression":
      return expr.operator === "&&"
        ? collectionSourceOf(source, comp, expr.right, derived, visited)
        : collectionSourceOf(source, comp, expr.left, derived, visited) ?? collectionSourceOf(source, comp, expr.right, derived, visited);
    case "ConditionalExpression":
      return collectionSourceOf(source, comp, expr.consequent, derived, visited) ?? collectionSourceOf(source, comp, expr.alternate, derived, visited);
    case "ArrayExpression":
      return spreadArrayCollectionSource(source, comp, expr, derived, visited);
    case "NewExpression": {
      const ctor = calledName(unwrapChain(expr.callee));
      const firstArg = expr.arguments[0];
      return (ctor === "Map" || ctor === "Set") && firstArg !== undefined
        ? collectionSourceOf(source, comp, firstArg, derived, visited)
        : null;
    }
    case "CallExpression":
      return callCollectionSourceOf(source, comp, expr, derived, visited);
    default:
      return null;
  }
}

function spreadArrayCollectionSource(
  source: SourceCode,
  comp: ComponentData,
  expr: ESTree.ArrayExpression,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited: Set<FunctionNode>,
): LiveSource | null {
  for (const el of expr.elements) {
    if (el?.type !== "SpreadElement") continue;
    const src = collectionSourceOf(source, comp, el.argument, derived, visited);
    if (src !== null) return src;
  }
  return null;
}

function callCollectionSourceOf(
  source: SourceCode,
  comp: ComponentData,
  call: ESTree.CallExpression,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited: Set<FunctionNode>,
): LiveSource | null {
  const firstArg = call.arguments[0];
  if (reactHook(source, call.callee, "useMemo") && firstArg !== undefined) {
    const cb = resolveLocalFunction(source, comp, firstArg);
    return cb === null ? null : returnCollectionSourceOf(source, comp, cb, derived, visited);
  }
  if (reactHook(source, call.callee, "useDeferredValue") && firstArg !== undefined) {
    return collectionSourceOf(source, comp, firstArg, derived, visited);
  }
  const callee = unwrapChain(call.callee);
  if (callee.type === "MemberExpression") {
    return memberCollectionSourceOf(source, comp, callee, firstArg, derived, visited);
  }
  const localFn = resolveLocalFunction(source, comp, callee);
  return localFn === null ? null : returnCollectionSourceOf(source, comp, localFn, derived, visited);
}

function memberCollectionSourceOf(
  source: SourceCode,
  comp: ComponentData,
  callee: ESTree.MemberExpression,
  firstArg: Node | undefined,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited: Set<FunctionNode>,
): LiveSource | null {
  const method = getPropertyName(callee);
  if (method !== null && COLLECTION_TRANSFORM_METHODS.has(method)) {
    return collectionSourceOf(source, comp, callee.object, derived, visited);
  }
  const obj = unwrapExpression(callee.object);
  if (obj.type === "Identifier" && (obj.name === "Object" || obj.name === "Array") && (method === "values" || method === "from") && firstArg !== undefined) {
    return collectionSourceOf(source, comp, firstArg, derived, visited);
  }
  return null;
}

function returnCollectionSourceOf(
  source: SourceCode,
  comp: ComponentData,
  fn: FunctionNode,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited: Set<FunctionNode>,
): LiveSource | null {
  if (fn.body === null || visited.has(fn)) return null;
  visited.add(fn);
  if (fn.body.type !== "BlockStatement") return collectionSourceOf(source, comp, fn.body, derived, visited);
  let found: LiveSource | null = null;
  const visit = (node: Node): boolean => {
    if (node !== fn.body && isFunction(node)) return false;
    if (node.type === "ReturnStatement" && node.argument !== null) {
      found = collectionSourceOf(source, comp, node.argument, derived, visited);
      return found !== null;
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(fn.body);
  return found;
}

function itemSourceOf(
  source: SourceCode,
  comp: ComponentData,
  node: Node,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") {
    const binding = resolveVariable(source, expr);
    return binding === null ? null : itemVars.get(binding) ?? null;
  }
  if (expr.type === "LogicalExpression") {
    return expr.operator === "&&"
      ? itemSourceOf(source, comp, expr.right, derived, itemVars)
      : itemSourceOf(source, comp, expr.left, derived, itemVars) ?? itemSourceOf(source, comp, expr.right, derived, itemVars);
  }
  if (expr.type === "ConditionalExpression") {
    return itemSourceOf(source, comp, expr.consequent, derived, itemVars) ?? itemSourceOf(source, comp, expr.alternate, derived, itemVars);
  }
  if (expr.type === "ObjectExpression") {
    return spreadObjectItemSource(source, comp, expr, derived, itemVars);
  }
  if (expr.type === "MemberExpression" && expr.computed && staticString(expr.property) === null) {
    return collectionSourceOf(source, comp, expr.object, derived);
  }
  if (expr.type === "CallExpression") {
    return callItemSourceOf(source, comp, expr, derived, itemVars);
  }
  return null;
}

function spreadObjectItemSource(
  source: SourceCode,
  comp: ComponentData,
  expr: ESTree.ObjectExpression,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  for (const prop of expr.properties) {
    if (prop.type !== "SpreadElement") continue;
    const src = itemSourceOf(source, comp, prop.argument, derived, itemVars);
    if (src !== null) return src;
  }
  return null;
}

function callItemSourceOf(
  source: SourceCode,
  comp: ComponentData,
  call: ESTree.CallExpression,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier" && callee.name === "structuredClone") {
    const arg = call.arguments[0];
    return arg === undefined ? null : itemSourceOf(source, comp, arg, derived, itemVars);
  }
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  if (method !== null && ITEM_LOOKUP_METHODS.has(method)) {
    return collectionSourceOf(source, comp, callee.object, derived);
  }
  const obj = unwrapExpression(callee.object);
  if (obj.type === "Identifier" && obj.name === "Object" && method === "assign") {
    for (const arg of call.arguments.slice(1)) {
      const src = itemSourceOf(source, comp, arg, derived, itemVars);
      if (src !== null) return src;
    }
  }
  return null;
}

function isCandidateSelectionState(source: SourceCode, tuple: StateTuple): boolean {
  const { call, stateVar } = tuple;
  const firstArg = call.arguments[0];
  if ((firstArg !== undefined && !isNullish(firstArg)) || EDIT_STATE_NAME.test(stateVar.name) || CONFIRM_STATE_NAME.test(stateVar.name)) {
    return false;
  }
  const typeArg = call.typeArguments?.params[0];
  return typeArg === undefined || !isNonSnapshotType(source, typeArg);
}

function isNonSnapshotType(source: SourceCode, typeNode: Node, seenTypes = new Set<string>()): boolean {
  if (PRIMITIVE_TS_NODES.has(typeNode.type) || typeNode.type === "TSArrayType" || typeNode.type === "TSTupleType") return true;
  if (typeNode.type === "TSTypeOperator" && typeNode.operator === "readonly") {
    return typeNode.typeAnnotation !== undefined && isNonSnapshotType(source, typeNode.typeAnnotation, seenTypes);
  }
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    return isNonSnapshotTypeReference(source, typeNode.typeName.name, seenTypes);
  }
  if (typeNode.type === "TSUnionType") {
    return typeNode.types.every((member) => isNonSnapshotType(source, member, seenTypes));
  }
  if (typeNode.type === "TSIntersectionType") {
    return typeNode.types.some((member) => PRIMITIVE_TS_NODES.has(member.type));
  }
  return false;
}

function isNonSnapshotTypeReference(source: SourceCode, typeName: string, seenTypes: Set<string>): boolean {
  if (CONTAINER_TYPE_NAMES.has(typeName)) return true;
  if (seenTypes.has(typeName)) return false;
  seenTypes.add(typeName);
  const alias = findLocalTypeAlias(source, typeName);
  return alias !== null && isNonSnapshotType(source, alias.typeAnnotation, seenTypes);
}

function findLocalTypeAlias(source: SourceCode, name: string): ESTree.TSTypeAliasDeclaration | null {
  for (const stmt of source.ast.body) {
    if (stmt.type === "TSTypeAliasDeclaration" && stmt.id.name === name) return stmt;
    if (stmt.type === "ExportNamedDeclaration" && stmt.declaration?.type === "TSTypeAliasDeclaration" && stmt.declaration.id.name === name) {
      return stmt.declaration;
    }
  }
  return null;
}

// Find the LiveSource whose items populate `tuple.setterVar`.
function findSelectedItemSource(
  source: SourceCode,
  comp: ComponentData,
  tuple: StateTuple,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  for (const ref of tuple.setterVar.references) {
    if (!ref.isRead() || !contains(comp.owner, ref.identifier)) continue;
    const found = sourceFromSetterReference(source, comp, ref.identifier, derived, itemVars);
    if (found !== null) return found;
  }
  return null;
}

function sourceFromSetterReference(
  source: SourceCode,
  comp: ComponentData,
  id: Node,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  const outer = outerExpression(id);
  const parent = parentOf(outer);
  if (parent?.type === "CallExpression" && unwrapChain(parent.callee) === outer) {
    const arg = parent.arguments[0];
    if (arg === undefined || isNullish(arg)) return null;
    return (
      itemSourceOf(source, comp, arg, derived, itemVars) ??
      sourceFromCallbackParam(source, comp, arg, derived, itemVars) ??
      sourceFromUpdaterFn(source, comp, arg, derived, itemVars)
    );
  }
  if (parent?.type === "JSXExpressionContainer") {
    return sourceFromJsxSelectionProp(source, comp, parent, derived, itemVars);
  }
  return null;
}

// Inspect returned expressions of a functional setter like `setSelected((prev) => prev?.id === row.id ? null : row)`.
function sourceFromUpdaterFn(
  source: SourceCode,
  comp: ComponentData,
  arg: Node,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  const fn = unwrapExpression(arg);
  if (!isFunction(fn) || fn.body === null) return null;
  const checkReturn = (expr: Node): LiveSource | null =>
    itemSourceOf(source, comp, expr, derived, itemVars) ?? sourceFromCallbackParam(source, comp, expr, derived, itemVars);
  if (fn.body.type !== "BlockStatement") return checkReturn(fn.body);
  let found: LiveSource | null = null;
  const visit = (node: Node): boolean => {
    if (node !== fn.body && isFunction(node)) return false;
    if (node.type === "ReturnStatement" && node.argument !== null) {
      found = checkReturn(node.argument);
      return found !== null;
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(fn.body);
  return found;
}

// Handle `onSelect={(r) => setSelected(r)}` or `const handleSelect = (r) => setSelected(r)`.
function sourceFromCallbackParam(
  source: SourceCode,
  comp: ComponentData,
  arg: Node,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  const unwrapped = unwrapExpression(arg);
  if (unwrapped.type !== "Identifier") return null;
  const paramVar = resolveVariable(source, unwrapped);
  const def = paramVar?.defs[0];
  if (paramVar === null || def?.type !== "Parameter") return null;
  const fn = def.node as FunctionNode;
  const fnParent = parentOf(outerExpression(fn));
  if (fnParent?.type === "JSXExpressionContainer") {
    return sourceFromJsxSelectionProp(source, comp, fnParent, derived, itemVars);
  }
  for (const [fnVar, localFn] of comp.localFns) {
    if (localFn !== fn) continue;
    for (const fnRef of fnVar.references) {
      if (!fnRef.isRead()) continue;
      const refParent = parentOf(outerExpression(fnRef.identifier));
      if (refParent?.type === "JSXExpressionContainer") {
        const jsxSrc = sourceFromJsxSelectionProp(source, comp, refParent, derived, itemVars);
        if (jsxSrc !== null) return jsxSrc;
      }
    }
  }
  return null;
}

// Check `<Table rows={derived} onSelect={setSelected} />`, avoiding unrelated sibling live props.
function sourceFromJsxSelectionProp(
  source: SourceCode,
  comp: ComponentData,
  container: ESTree.JSXExpressionContainer,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): LiveSource | null {
  const attr = parentOf(container);
  if (attr?.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier" || !SELECTION_CALLBACK_PROP.test(attr.name.name)) return null;
  const opening = parentOf(attr);
  if (opening?.type !== "JSXOpeningElement") return null;
  const candidates = collectSiblingDataProps(source, comp, opening, attr, derived, itemVars);
  const liveCandidates = candidates.filter((c) => c.liveSource !== null);
  const [firstLive] = liveCandidates;
  if (firstLive === undefined) return null;
  const noun = callbackTargetNoun(attr.name.name);
  if (noun !== null) {
    const named = liveCandidates.find(
      (c) => c.propName.toLowerCase().includes(noun) || (candidates.length === 1 && STANDARD_COLLECTION_PROPS.has(c.propName)),
    );
    return named === undefined ? null : named.liveSource;
  }
  if (candidates.length === 1 || (liveCandidates.length === 1 && STANDARD_COLLECTION_PROPS.has(firstLive.propName))) {
    return firstLive.liveSource;
  }
  return null;
}

function collectSiblingDataProps(
  source: SourceCode,
  comp: ComponentData,
  opening: ESTree.JSXOpeningElement,
  callbackAttr: ESTree.JSXAttribute,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): readonly { readonly propName: string; readonly liveSource: LiveSource | null }[] {
  const out: { readonly propName: string; readonly liveSource: LiveSource | null }[] = [];
  for (const sibling of opening.attributes) {
    if (sibling.type !== "JSXAttribute" || sibling === callbackAttr || sibling.name.type !== "JSXIdentifier") continue;
    const propName = sibling.name.name;
    if (
      NON_COLLECTION_JSX_PROPS.has(propName) ||
      EVENT_HANDLER_PROP.test(propName) ||
      sibling.value?.type !== "JSXExpressionContainer" ||
      sibling.value.expression.type === "JSXEmptyExpression"
    ) {
      continue;
    }
    const expr = unwrapChain(sibling.value.expression);
    if (expr.type === "Literal" || isFunction(expr)) continue;
    const liveSource = collectionSourceOf(source, comp, expr, derived) ?? itemSourceOf(source, comp, expr, derived, itemVars);
    out.push({ propName, liveSource });
  }
  return out;
}

function callbackTargetNoun(callbackPropName: string): string | null {
  const afterOn = callbackPropName.replace(/^on/u, "").toLowerCase();
  if (afterOn.length === 0 || GENERIC_SELECTION_VERBS.has(afterOn)) return null;
  const stripped = callbackPropName.replace(SELECTION_CALLBACK_PREFIX, "").toLowerCase();
  if (stripped.length === 0 || GENERIC_SELECTION_VERBS.has(stripped)) return null;
  return stripped;
}

// Verify the snapshot state is rendered as detail UI rather than an edit seed, confirm dialog, or ID-only check.
function isRenderedAsStaleDetail(
  source: SourceCode,
  comp: ComponentData,
  tuple: StateTuple,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): boolean {
  const varsToCheck = collectStateAliases(source, comp, tuple.stateVar);
  const renderedProps = new Set<string>();
  let passedToDetailComponent = false;

  for (const stateAlias of varsToCheck) {
    for (const ref of stateAlias.references) {
      if (!ref.isRead() || !contains(comp.owner, ref.identifier)) continue;
      if (isPassedAsEditSeed(ref.identifier)) return false;
      const usage = classifyStateRead(source, ref.identifier, tuple);
      if (usage === null) continue;
      if (usage.kind === "prop") renderedProps.add(usage.propName);
      else if (usage.kind === "detailComponent") passedToDetailComponent = true;
    }
  }

  for (const propName of collectDestructuredPropsInRender(source, comp, tuple.stateVar)) {
    renderedProps.add(propName);
  }
  for (const propName of collectPrecomputedPropsInRender(source, comp, varsToCheck, liveSource, derived, itemVars)) {
    renderedProps.add(propName);
  }

  return renderedProps.size >= MIN_RENDERED_DETAIL_PROPS || passedToDetailComponent;
}

function collectStateAliases(source: SourceCode, comp: ComponentData, stateVar: TsVariable): readonly TsVariable[] {
  const aliases = new Set<TsVariable>([stateVar]);
  for (const node of comp.nodes) {
    if (node.type === "VariableDeclarator" && node.id.type === "Identifier" && node.init !== null) {
      const init = unwrapExpression(node.init);
      if (init.type === "Identifier" && aliases.has(resolveVariable(source, init) as TsVariable)) {
        const aliasVar = (source.getDeclaredVariables(node) as TsVariable[])[0];
        if (aliasVar !== undefined && stableValueBinding(aliasVar)) aliases.add(aliasVar);
      }
    } else if (node.type === "CallExpression" && isInsideJsx(node) && !isInsideExcludedRenderContext(node)) {
      addRenderHelperParamAliases(source, comp, node, aliases);
    }
  }
  return [...aliases];
}

function addRenderHelperParamAliases(
  source: SourceCode,
  comp: ComponentData,
  call: ESTree.CallExpression,
  aliases: Set<TsVariable>,
): void {
  const fn = resolveLocalFunction(source, comp, unwrapChain(call.callee));
  if (fn === null) return;
  const declared = source.getDeclaredVariables(fn) as TsVariable[];
  for (let index = 0; index < call.arguments.length; index += 1) {
    const arg = call.arguments[index];
    const param = fn.params[index];
    if (arg === undefined || param?.type !== "Identifier") continue;
    const unwrapped = unwrapExpression(arg);
    if (unwrapped.type !== "Identifier" || !aliases.has(resolveVariable(source, unwrapped) as TsVariable)) continue;
    const paramVar = declared.find((v) => v.identifiers.includes(param));
    if (paramVar !== undefined) aliases.add(paramVar);
  }
}

function collectDestructuredPropsInRender(source: SourceCode, comp: ComponentData, stateVar: TsVariable): readonly string[] {
  const props: string[] = [];
  for (const node of comp.nodes) {
    if (node.type !== "VariableDeclarator" || node.id.type !== "ObjectPattern" || node.init === null || !isSameVar(source, node.init, stateVar)) {
      continue;
    }
    const declared = source.getDeclaredVariables(node) as TsVariable[];
    for (const prop of node.id.properties) {
      if (prop.type !== "Property") continue;
      const name = getPropertyName(prop);
      if (name === null || ID_LIKE_PROP.test(name)) continue;
      const boundIds = new Set<Node>();
      collectPatternIdentifiers(prop.value, boundIds);
      const isRendered = declared.some(
        (v) => v.identifiers.some((id) => boundIds.has(id)) && isVariableRenderedInJsx(comp, v),
      );
      if (isRendered) props.push(name);
    }
  }
  return props;
}

// Collect snapshot property reads computed into top-level render locals (including useMemo) that are rendered in JSX.
function collectPrecomputedPropsInRender(
  source: SourceCode,
  comp: ComponentData,
  stateAliases: readonly TsVariable[],
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): readonly string[] {
  const aliasSet = new Set(stateAliases);
  const props: string[] = [];
  for (const node of comp.nodes) {
    if (node.type !== "VariableDeclarator" || node.id.type !== "Identifier" || node.init === null || enclosingFunction(node) !== comp.owner) {
      continue;
    }
    const localVar = (source.getDeclaredVariables(node) as TsVariable[])[0];
    if (localVar === undefined || !isVariableRenderedInJsx(comp, localVar)) continue;
    const scanTarget = unwrapMemoRenderInit(source, comp, node.init, liveSource, derived, itemVars);
    if (scanTarget === null) continue;
    collectDirectAliasMemberProps(source, comp, scanTarget, aliasSet, liveSource, derived, props);
  }
  return props;
}

// Unwrap useMemo bodies and skip declarators that resolve to a live-lookup item from the refreshed collection.
function unwrapMemoRenderInit(
  source: SourceCode,
  comp: ComponentData,
  init: Node,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): Node | null {
  const expr = unwrapChain(init);
  if (expr.type === "CallExpression" && reactHook(source, expr.callee, "useMemo") && expr.arguments[0] !== undefined) {
    const cb = resolveLocalFunction(source, comp, expr.arguments[0]);
    if (cb?.body == null || sourceFromUpdaterFn(source, comp, cb, derived, itemVars) === liveSource) return null;
    return cb.body;
  }
  return itemSourceOf(source, comp, expr, derived, itemVars) === liveSource ? null : expr;
}

function collectDirectAliasMemberProps(
  source: SourceCode,
  comp: ComponentData,
  root: Node,
  aliasSet: ReadonlySet<TsVariable>,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  out: string[],
): void {
  const visit = (node: Node): void => {
    if ((node !== root && isFunction(node)) || isLiveCollectionLookupCall(source, comp, node, liveSource, derived)) return;
    if (node.type === "MemberExpression") {
      const obj = unwrapExpression(node.object);
      const propName = getPropertyName(node);
      if (obj.type === "Identifier" && propName !== null && !ID_LIKE_PROP.test(propName) && aliasSet.has(resolveVariable(source, obj) as TsVariable)) {
        out.push(propName);
      }
    }
    forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(root);
}

function isLiveCollectionLookupCall(
  source: SourceCode,
  comp: ComponentData,
  node: Node,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapChain(node.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  if (callee.type !== "MemberExpression" || method === null || !ITEM_LOOKUP_METHODS.has(method)) return false;
  return collectionSourceOf(source, comp, callee.object, derived) === liveSource;
}

function isVariableRenderedInJsx(comp: ComponentData, variable: TsVariable): boolean {
  return variable.references.some(
    (ref) => ref.isRead() && contains(comp.owner, ref.identifier) && isInsideJsx(ref.identifier) && !isInsideExcludedRenderContext(ref.identifier),
  );
}

function isSameVar(source: SourceCode, node: Node, target: TsVariable): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "Identifier" && resolveVariable(source, expr) === target;
}

// Walk up through value-propagating fallback/clone wrappers to detect edit-seed props like `initialValues={active ?? EMPTY}`.
function isPassedAsEditSeed(identifier: Node): boolean {
  let current = outerExpression(identifier);
  while (true) {
    const parent = parentOf(current);
    if (parent === null) return false;
    if (parent.type === "JSXExpressionContainer") {
      return isEditSeedJsxContainer(parent);
    }
    if (!isEditSeedWrapper(parent, current)) return false;
    current = outerExpression(parent);
  }
}

function isEditSeedWrapper(node: Node, child: Node): boolean {
  switch (node.type) {
    case "ConditionalExpression":
      return child === node.consequent || child === node.alternate;
    case "LogicalExpression":
      return node.operator === "&&" ? child === node.right : true;
    case "Property":
      return child === node.value;
    case "ObjectExpression":
    case "SpreadElement":
    case "ChainExpression":
      return true;
    case "CallExpression": {
      const name = calledName(unwrapChain(node.callee));
      return name === "structuredClone" || name === "assign";
    }
    default:
      return false;
  }
}

function isEditSeedJsxContainer(container: ESTree.JSXExpressionContainer): boolean {
  const attr = parentOf(container);
  if (attr?.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier") return false;
  if (SEED_PROP_NAME.test(attr.name.name)) return true;
  const opening = parentOf(attr);
  if (opening?.type === "JSXOpeningElement") {
    const elName = jsxElementName(opening.name);
    if (elName !== null && isEditElementName(elName)) return true;
  }
  return false;
}

function classifyStateRead(
  source: SourceCode,
  identifier: Node,
  tuple: StateTuple,
): { readonly kind: "prop"; readonly propName: string } | { readonly kind: "detailComponent" } | null {
  if (isInsideExcludedRenderContext(identifier)) return null;
  const outer = outerExpression(identifier);
  const parent = parentOf(outer);
  const member = parent?.type === "MemberExpression" && parent.object === outer ? parent : null;
  if (member !== null) {
    const propName = getPropertyName(member);
    if (propName === null || ID_LIKE_PROP.test(propName) || !isInsideJsx(member)) return null;
    return { kind: "prop", propName };
  }
  if (parent?.type === "JSXExpressionContainer" && isDirectDetailPropPass(source, parent, tuple)) {
    return { kind: "detailComponent" };
  }
  return null;
}

function isDirectDetailPropPass(source: SourceCode, container: ESTree.JSXExpressionContainer, tuple: StateTuple): boolean {
  const attr = parentOf(container);
  if (attr?.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier") return false;
  const propName = attr.name.name;
  if (NON_DETAIL_JSX_PROPS.has(propName) || ID_LIKE_PROP.test(propName) || EVENT_HANDLER_PROP.test(propName) || SEED_PROP_NAME.test(propName)) {
    return false;
  }
  const opening = parentOf(attr);
  if (opening?.type !== "JSXOpeningElement") return false;
  const elName = jsxElementName(opening.name);
  if (elName === null || !/^[A-Z]/u.test(elName) || isConfirmElementName(elName) || isEditElementName(elName)) return false;
  return !isControlledSelectionComponent(source, opening, attr, tuple);
}

// Ignore passing `selected` back to the same controlled table/combobox that owns the selection callback.
function isControlledSelectionComponent(
  source: SourceCode,
  opening: ESTree.JSXOpeningElement,
  valueAttr: ESTree.JSXAttribute,
  tuple: StateTuple,
): boolean {
  let hasSelectionCallback = false;
  let hasCollectionProp = false;
  for (const sibling of opening.attributes) {
    if (sibling.type !== "JSXAttribute" || sibling === valueAttr || sibling.name.type !== "JSXIdentifier") continue;
    const siblingName = sibling.name.name;
    if (STANDARD_COLLECTION_PROPS.has(siblingName) || siblingName === "options") hasCollectionProp = true;
    if (CONTROLLED_SELECTION_CALLBACK.test(siblingName)) {
      hasSelectionCallback = true;
      if (sibling.value?.type === "JSXExpressionContainer" && callbackUpdatesWithNonNullish(source, sibling.value.expression, tuple.setterVar)) {
        return true;
      }
    }
  }
  return hasSelectionCallback && hasCollectionProp;
}

function callbackUpdatesWithNonNullish(source: SourceCode, expr: Node, setterVar: TsVariable): boolean {
  const unwrapped = unwrapExpression(expr);
  if (unwrapped.type === "Identifier") return resolveVariable(source, unwrapped) === setterVar;
  let found = false;
  const visit = (node: Node): boolean => {
    if (node.type === "CallExpression") {
      const callee = unwrapChain(node.callee);
      const firstArg = node.arguments[0];
      if (callee.type === "Identifier" && resolveVariable(source, callee) === setterVar && firstArg !== undefined && !isNullish(firstArg)) {
        return (found = true);
      }
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(unwrapped);
  return found;
}

function isInsideJsx(node: Node): boolean {
  let current = parentOf(node);
  while (current !== null) {
    if (current.type === "JSXExpressionContainer") return true;
    current = parentOf(current);
  }
  return false;
}

// Return true if the node is inside an event handler, seed prop, confirm dialog, or edit form/wizard.
function isInsideExcludedRenderContext(node: Node): boolean {
  let current = parentOf(node);
  let crossedFunction = false;
  while (current !== null) {
    if (isFunction(current)) crossedFunction = true;
    if (current.type === "JSXAttribute" && current.name.type === "JSXIdentifier") {
      const attrName = current.name.name;
      if (SEED_PROP_NAME.test(attrName) || STYLE_OR_META_JSX_PROP.test(attrName) || (crossedFunction && EVENT_HANDLER_PROP.test(attrName))) {
        return true;
      }
    }
    if (current.type === "JSXElement") {
      const elName = jsxElementName(current.openingElement.name);
      if (elName !== null && (isConfirmElementName(elName) || isEditElementName(elName))) return true;
    }
    current = parentOf(current);
  }
  return false;
}

function jsxElementName(name: Node): string | null {
  if (name.type === "JSXIdentifier") return name.name;
  if (name.type === "JSXMemberExpression") {
    const obj = jsxElementName(name.object);
    return obj === null ? null : `${obj}.${name.property.name}`;
  }
  return null;
}

function isConfirmElementName(name: string): boolean {
  return CONFIRM_ELEMENT_NAME.test(name);
}

function isEditElementName(name: string): boolean {
  return name.split(".").some((segment) => EDIT_ELEMENT_NAME.test(segment));
}

// Check whether the snapshot state is genuinely synced or cleared when the live source refreshes.
function isSyncedOnRefresh(
  source: SourceCode,
  comp: ComponentData,
  tuple: StateTuple,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): boolean {
  if (
    hasSyncingSetterCallIn(source, tuple, liveSource.refreshFunctions) ||
    hasRenderTimeSync(source, comp, tuple, liveSource, derived, itemVars)
  ) {
    return true;
  }
  for (const node of comp.nodes) {
    if (node.type !== "CallExpression" || (!reactHook(source, node.callee, "useEffect") && !reactHook(source, node.callee, "useLayoutEffect"))) continue;
    const effectArg = node.arguments[0];
    const effectFn = effectArg === undefined ? null : resolveLocalFunction(source, comp, effectArg);
    if (effectFn === null) continue;
    const dependsOnLive = effectDependsOnSource(source, node.arguments[1], liveSource, derived);
    if (dependsOnLive && hasUnconditionalClearInEffect(tuple.setterVar, effectFn)) return true;
    const reached = reachableFunctions(source, comp, [effectFn]);
    if (!hasSyncingSetterCallIn(source, tuple, reached)) continue;
    if (dependsOnLive || setterCallReadsSource(source, tuple.setterVar, reached, liveSource, derived, itemVars)) {
      return true;
    }
  }
  return false;
}

// Recognize official React render-time sync (`if (orders !== prevOrders) { setSelected(orders.find(...)); }`).
function hasRenderTimeSync(
  source: SourceCode,
  comp: ComponentData,
  tuple: StateTuple,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): boolean {
  for (const ref of tuple.setterVar.references) {
    if (!ref.isRead()) continue;
    const call = parentOf(outerExpression(ref.identifier));
    if (call?.type !== "CallExpression" || unwrapChain(call.callee) !== outerExpression(ref.identifier)) continue;
    const firstArg = call.arguments[0];
    if (
      firstArg === undefined ||
      isNullish(firstArg) ||
      enclosingFunction(call) !== comp.owner ||
      isInsideJsx(call) ||
      isInitOnlySelectionUpdate(source, call, firstArg, tuple.stateVar)
    ) {
      continue;
    }
    if (nodeReadsLiveSource(source, firstArg, liveSource, derived, itemVars)) return true;
  }
  return false;
}

// Recognize `useEffect(() => { setSelected(null); }, [liveList])` which clears selection on every refresh.
function hasUnconditionalClearInEffect(setterVar: TsVariable, effectFn: FunctionNode): boolean {
  if (effectFn.body === null) return false;
  const statements = effectFn.body.type === "BlockStatement" ? effectFn.body.body : [];
  if (effectFn.body.type !== "BlockStatement") {
    return isNullishSetterCallExpr(effectFn.body, setterVar);
  }
  return statements.some((stmt) => stmt.type === "ExpressionStatement" && isNullishSetterCallExpr(stmt.expression, setterVar));
}

function isNullishSetterCallExpr(node: Node, setterVar: TsVariable): boolean {
  const expr = unwrapChain(node);
  if (expr.type !== "CallExpression") return false;
  const callee = unwrapChain(expr.callee);
  if (callee.type !== "Identifier" || !setterVar.references.some((ref) => ref.identifier === callee)) return false;
  const firstArg = expr.arguments[0];
  return firstArg !== undefined && isNullish(firstArg);
}

function hasSyncingSetterCallIn(source: SourceCode, tuple: StateTuple, fns: ReadonlySet<FunctionNode>): boolean {
  for (const ref of tuple.setterVar.references) {
    if (!ref.isRead()) continue;
    const call = parentOf(outerExpression(ref.identifier));
    if (call?.type !== "CallExpression" || unwrapChain(call.callee) !== outerExpression(ref.identifier)) continue;
    const firstArg = call.arguments[0];
    if (firstArg === undefined || isNullish(firstArg) || isInitOnlySelectionUpdate(source, call, firstArg, tuple.stateVar)) continue;
    const owner = enclosingFunction(call);
    if ((owner !== null && fns.has(owner)) || [...fns].some((fn) => contains(fn, call))) return true;
  }
  return false;
}

// Reject auto-select-first-row updaters like `setSelected((prev) => prev ?? rows[0])` that never update a non-null selection.
function isInitOnlySelectionUpdate(
  source: SourceCode,
  call: ESTree.CallExpression,
  firstArg: Node,
  stateVar: TsVariable,
): boolean {
  const arg = unwrapExpression(firstArg);
  if (isFunction(arg)) return isKeepPrevUnchangedUpdater(source, arg);
  return isGuardedByEmptyState(source, call, stateVar);
}

function isKeepPrevUnchangedUpdater(source: SourceCode, fn: FunctionNode): boolean {
  const prevParam = fn.params[0];
  if (prevParam?.type !== "Identifier" || fn.body === null) return false;
  const prevVar = (source.getDeclaredVariables(fn) as TsVariable[]).find((v) => v.identifiers.includes(prevParam));
  if (prevVar === undefined) return false;
  if (fn.body.type !== "BlockStatement") return exprKeepsPrevUnchanged(source, fn.body, prevVar);
  const block = fn.body;
  const hasDirectKeep = block.body.some((stmt) => {
    if (stmt.type === "ReturnStatement" && stmt.argument !== null) {
      return exprKeepsPrevUnchanged(source, stmt.argument, prevVar);
    }
    return stmt.type === "IfStatement" && testChecksTruthyVar(source, stmt.test, prevVar) && returnsBareVar(source, stmt.consequent, prevVar);
  });
  return hasDirectKeep || (blockReturnsBareVar(source, block, prevVar) && !isVarDereferencedOrPassed(prevVar, block));
}

function blockReturnsBareVar(source: SourceCode, block: ESTree.BlockStatement, target: TsVariable): boolean {
  let found = false;
  const visit = (node: Node): boolean => {
    if (node !== block && isFunction(node)) return false;
    if (node.type === "ReturnStatement" && node.argument !== null && isSameVar(source, node.argument, target)) {
      return (found = true);
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(block);
  return found;
}

function isVarDereferencedOrPassed(target: TsVariable, scopeRoot: Node): boolean {
  for (const ref of target.references) {
    if (!ref.isRead() || !contains(scopeRoot, ref.identifier)) continue;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    if (
      (parent?.type === "MemberExpression" && parent.object === outer) ||
      (parent?.type === "CallExpression" && parent.arguments.some((arg) => outerExpression(unwrapExpression(arg)) === outer)) ||
      (parent?.type === "VariableDeclarator" && parent.id.type === "ObjectPattern" && parent.init === outer)
    ) {
      return true;
    }
  }
  return false;
}

function exprKeepsPrevUnchanged(source: SourceCode, node: Node, prevVar: TsVariable): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "LogicalExpression" && (expr.operator === "??" || expr.operator === "||")) {
    return isSameVar(source, expr.left, prevVar) || exprKeepsPrevUnchanged(source, expr.left, prevVar);
  }
  if (expr.type === "ConditionalExpression") {
    return (
      (testChecksTruthyVar(source, expr.test, prevVar) && isSameVar(source, expr.consequent, prevVar)) ||
      (testChecksEmptyVar(source, expr.test, prevVar) && isSameVar(source, expr.alternate, prevVar))
    );
  }
  return false;
}

function testChecksTruthyVar(source: SourceCode, test: Node, target: TsVariable): boolean {
  const expr = unwrapExpression(test);
  if (isSameVar(source, expr, target)) return true;
  if (expr.type === "BinaryExpression" && (expr.operator === "!==" || expr.operator === "!=")) {
    return (isSameVar(source, expr.left, target) && isNullish(expr.right)) || (isSameVar(source, expr.right, target) && isNullish(expr.left));
  }
  return false;
}

function testChecksEmptyVar(source: SourceCode, test: Node, target: TsVariable): boolean {
  const expr = unwrapExpression(test);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return testChecksEmptyVar(source, expr.left, target) || testChecksEmptyVar(source, expr.right, target);
  }
  if (expr.type === "UnaryExpression" && expr.operator === "!") return isSameVar(source, expr.argument, target);
  if (expr.type === "BinaryExpression" && (expr.operator === "===" || expr.operator === "==")) {
    return (isSameVar(source, expr.left, target) && isNullish(expr.right)) || (isSameVar(source, expr.right, target) && isNullish(expr.left));
  }
  return false;
}

function returnsBareVar(source: SourceCode, branch: Node, target: TsVariable): boolean {
  if (branch.type === "ReturnStatement") return branch.argument !== null && isSameVar(source, branch.argument, target);
  if (branch.type === "BlockStatement" && branch.body.length === 1) {
    const [only] = branch.body;
    return only !== undefined && returnsBareVar(source, only, target);
  }
  return false;
}

function isGuardedByEmptyState(source: SourceCode, call: ESTree.CallExpression, stateVar: TsVariable): boolean {
  let current = parentOf(call);
  while (current !== null && !isFunction(current)) {
    if (current.type === "IfStatement" && contains(current.consequent, call) && testChecksEmptyVar(source, current.test, stateVar)) {
      return true;
    }
    current = parentOf(current);
  }
  return false;
}

function effectDependsOnSource(
  source: SourceCode,
  depsArg: Node | undefined,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited = new Set<TsVariable>(),
): boolean {
  if (depsArg?.type !== "ArrayExpression") return false;
  return depsArg.elements.some((el) => {
    if (el === null) return false;
    const root = rootIdentifier(unwrapChain(el));
    const binding = root === null ? null : resolveVariable(source, root);
    if (binding === null) return false;
    if (derived.get(binding) === liveSource) return true;
    return callbackDepDependsOnSource(source, binding, liveSource, derived, visited);
  });
}

function callbackDepDependsOnSource(
  source: SourceCode,
  binding: TsVariable,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  visited: Set<TsVariable>,
): boolean {
  if (visited.has(binding)) return false;
  visited.add(binding);
  const decl = binding.defs[0]?.node;
  if (decl?.type !== "VariableDeclarator" || decl.init === null) return false;
  const init = unwrapExpression(decl.init);
  if (init.type !== "CallExpression" || (!reactHook(source, init.callee, "useCallback") && !reactHook(source, init.callee, "useMemo"))) {
    return false;
  }
  return effectDependsOnSource(source, init.arguments[1], liveSource, derived, visited);
}

function setterCallReadsSource(
  source: SourceCode,
  setterVar: TsVariable,
  fns: ReadonlySet<FunctionNode>,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): boolean {
  for (const ref of setterVar.references) {
    if (!ref.isRead()) continue;
    const call = parentOf(outerExpression(ref.identifier));
    if (call?.type !== "CallExpression" || unwrapChain(call.callee) !== outerExpression(ref.identifier)) continue;
    const firstArg = call.arguments[0];
    if (firstArg === undefined || isNullish(firstArg) || ![...fns].some((fn) => contains(fn, call))) continue;
    if (nodeReadsLiveSource(source, firstArg, liveSource, derived, itemVars)) return true;
  }
  return false;
}

function nodeReadsLiveSource(
  source: SourceCode,
  root: Node,
  liveSource: LiveSource,
  derived: ReadonlyMap<TsVariable, LiveSource>,
  itemVars: ReadonlyMap<TsVariable, LiveSource>,
): boolean {
  let reads = false;
  const visit = (node: Node): boolean => {
    if (node.type === "Identifier") {
      const binding = resolveVariable(source, node);
      if (binding !== null && (derived.get(binding) === liveSource || itemVars.get(binding) === liveSource)) {
        return (reads = true);
      }
    }
    return forEachOwnAstChild(node, visit, (key) => key !== "tokens" && key !== "comments");
  };
  visit(root);
  return reads;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not keep an unsynced snapshot copy of an item from a live-refreshed collection in state",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noStaleSelectedSnapshot:
        "`{{state}}` stores a snapshot item from `{{source}}`, which refreshes live via {{mechanism}}, so rendered details and actions go stale when `{{source}}` updates. Store only the item's ID in state (for example `{{state}}Id`) and derive the live item from `{{source}}` with `.find(...) ?? null` — or, for server-paged/filtered lists, derive `list.find(...) ?? {{state}}` and render the derived value, or fetch the detail by ID.",
    },
  },
  createOnce(context) {
    return {
      before() {
        if (!isProductCode(context)) return false;
        const { text } = context.sourceCode;
        return text.includes("useState") && LIVE_REFRESH_TEXT.test(text);
      },
      Program() {
        const source = context.sourceCode;
        const byOwner = groupStatesByOwner(source);
        for (const [owner, states] of byOwner) {
          const comp = buildComponentData(source, owner, states);
          const liveSources = findLiveSources(source, comp);
          if (liveSources.size === 0) continue;
          const { derived, itemVars } = traceCollectionsAndItems(source, comp, liveSources);
          for (const tuple of states) {
            if (!isCandidateSelectionState(source, tuple)) continue;
            const liveSource = findSelectedItemSource(source, comp, tuple, derived, itemVars);
            if (
              liveSource === null ||
              liveSource.variable === tuple.stateVar ||
              !isRenderedAsStaleDetail(source, comp, tuple, liveSource, derived, itemVars) ||
              isSyncedOnRefresh(source, comp, tuple, liveSource, derived, itemVars)
            ) {
              continue;
            }
            context.report({
              node: tuple.declarator,
              messageId: "noStaleSelectedSnapshot",
              data: {
                state: tuple.stateVar.name,
                source: liveSource.name,
                mechanism: liveSource.mechanism,
              },
            });
          }
        }
      },
    };
  },
});
