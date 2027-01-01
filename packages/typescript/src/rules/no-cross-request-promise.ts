/** @fileoverview no-cross-request-promise — report I/O promises that a Cloudflare Worker keeps at module scope for later requests. */

import { existsSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, directArgumentCall, forEachAstChild, isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { nativeFetchReference } from "../utils/native-fetch-reference.js";
import { isGeneratedFile, isScriptFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { sqlTextOf } from "../utils/sql.js";
import { calleeName, classBodyOf, fieldTypeOf, typeOfVariable, variableOf } from "../utils/sql-transaction.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-cross-request-promise";

const WRANGLER_FILES = ["wrangler.jsonc", "wrangler.json", "wrangler.toml"] as const;
/** Browser code, test helpers and settings of tools. */
const OTHER_PATH = /\/(?:client|react-app|testing)\/|\.(?:config|setup)\.[cm]?[jt]s$/u;
const NODE_HTTP = /^(?:node:)?(?:http|https|http2)$/u;
const BROWSER_GLOBALS: ReadonlySet<string> = new Set(["document", "history", "indexedDB", "localStorage", "location", "navigator", "sessionStorage", "window"]);
const REACT_HOOK = /^use(?:[A-Z]|$)/u;

const HANDLE_TYPE = /\b(?:D1Database|D1PreparedStatement|DurableObject(?:Namespace|Stub)|Fetcher|Hyperdrive|KVNamespace|R2Bucket|Queue|SqlStorage|PoolClient|PostgresJsDatabase|NodePgDatabase|DatabaseSync)\b/u;
/** `PilotDb`, `D1Like`: a name for the one database of the Worker. */
const DATABASE_TYPE = /^:\s*\w*(?:D1\w*|DB|Db|Database)\s*$/u;
/** One connection or session, which a request opens for itself. */
const CONNECTION_TYPE = /\b(?:NodePgDatabase|PoolClient|PostgresJsDatabase|\w*(?:Session|Transaction))\b/u;
/** Methods of text settings and of Durable Object ids. `fetch` has a check of its own. */
const SYNCHRONOUS_METHOD = /^(?:at|endsWith|fetch|idFrom\w+|includes|match|newUniqueId|replace|replaceAll|slice|split|startsWith|substring|to\w+|trim\w*)$/u;
const MAKES_OBJECT = /^(?:build|create|make)/u;
const ENVIRONMENT = /^(?:env|\w+Env)$/u;
const STORAGE_BINDING = /(?:^|_)(?:DB|D1|KV|R2|BUCKET|HYPERDRIVE)$/u;
const BINDING_METHOD = /^(?:all|batch|delete|exec|execute|fetch|first|get|head|list|put|query|raw|run|send|sendBatch|transaction)$/u;
const DATABASE_OPERATION = /^(?:create|ensure|init|migrate|seed|setup|sync|upgrade)(?:\w*(?:Database|DB|Data|Rows?|Schema|Tables?))?$/u;
const SQL_OPERATION = /^(?:exec|execute|query|run|sql)$/u;
const DATA_OPERATION = /^(?:batch|count|delete|exec|fetch|find|get|insert|list|load|query|read|run|save|select|sql|store|update|upsert|write)/u;
const IMPORTED_OPERATION = /^(?:exec|execute|load|query|read|run|write)\w*$/u;
const DEFERRAL = /^(?:after|defer\w*|keepAlive|\w*[wW]aitUntil)$/u;
/** Functions that only wrap the database they are given. */
const MAKES_CLIENT = /^drizzle|^(?:build|create|get|make|open)\w*(?:Auth|Client|DB|Database|Db)$/u;
const DATABASE_MODULE = /(?:^|[/@-])(?:d1|database|db|postgres|sql)(?:\.[jt]s)?$/u;
const SQL_TEXT = /^\s*(?:ALTER\s+TABLE|CREATE\s+(?:(?:TEMP|TEMPORARY|UNIQUE|VIRTUAL)\s+)?(?:INDEX|TABLE)|DELETE\s+FROM|INSERT\s+(?:\w+\s+){0,2}INTO|PRAGMA|SELECT\s.*\sFROM|UPDATE\s.*\sSET|WITH\s+\w+\s+AS)\b/isu;
const PROMISE_TYPE = /\bPromise(?:Like)?</u;
const PROMISE_CHAIN = /^(?:catch|finally|then)$/u;
const PROMISE_COMBINATOR = /^(?:all|allSettled|any|race)$/u;
const REQUEST_KEY_TYPE = /^(?:Request|Headers|ExecutionContext|RequestEvent|EventContext|FetchEvent|Context)(?:\b|<)/u;
const UNKNOWN_MAP_KEY = Symbol("unknown map key");

interface MapEntry {
  readonly value: Node | string | number | bigint | boolean | null | undefined | typeof UNKNOWN_MAP_KEY;
  readonly binding: TsVariable | null;
}

type PlaceKey = string | null | MapEntry;

/** A property or collection entry where a module variable holds a value. */
interface Place {
  readonly variable: TsVariable;
  readonly keys: readonly PlaceKey[];
  /** The mention of the variable that leads here. */
  readonly via: Node;
}

interface Store {
  readonly node: Node;
  readonly places: readonly Place[];
  readonly value: Node;
}

type FunctionNode = ESTree.ArrowFunctionExpression | ESTree.Function;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not let a request of a Cloudflare Worker wait for a promise that another request started.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      sharedPromise: "If the request that started this work ends first, requests that wait for this promise fail or hang. Share the finished value, or a flag set after success, and let each request run repeatable work itself; work that must run once needs a stored claim.",
    },
  },
  createOnce(context) {
    let assignments: Node[] = [];
    let waits: Node[] = [];
    let otherRuntime = false;
    return {
      before() {
        assignments = [];
        waits = [];
        otherRuntime = false;
        const path = { filename: context.filename, cwd: context.cwd };
        return !/\.[jt]sx$/u.test(context.filename) && !isTestFile(path, ["fixtureTree"]) && !OTHER_PATH.test(scopedFilename(path)) &&
          !isScriptFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      AssignmentExpression(node) {
        assignments.push(node);
      },
      CallExpression(node) {
        const name = calleeName(node);
        if (name === "set" && node.arguments.length >= 2) assignments.push(node);
        if (!otherRuntime) otherRuntime = isOtherRuntimeCall(node, context.sourceCode);
      },
      MemberExpression(node) {
        const key = getPropertyName(node);
        const object = unwrapChain(node.object);
        if (key === "argv" && isUnboundName(object, "process", context.sourceCode) ||
          key === "env" && object.type === "MetaProperty" && object.meta.name === "import") otherRuntime = true;
      },
      AwaitExpression(node) {
        waits.push(node.argument);
      },
      ReturnStatement(node) {
        if (node.argument !== null) waits.push(node.argument);
      },
      ArrowFunctionExpression(node) {
        if (node.body.type !== "BlockStatement") waits.push(node.body);
      },
      "Program:exit"() {
        if (otherRuntime || waits.length === 0) return;
        const source = context.sourceCode;
        const writes = assignments.flatMap((node) => storeOf(node, source));
        const stores = writes.filter((store) => startsIo(store, source));
        if (stores.length === 0 || source.text.startsWith("#!") || isBrowserModule(source) || !isInWorker(context.filename, context.cwd)) return;
        const waited = waits.flatMap((wait) => waitedPlaces(wait, source));
        const reported = new Set<TsVariable>();
        for (const store of stores) {
          const { node, places } = store;
          const shared = places.find((place) => waited.some((other) => isSamePlace(place, other) && !replacedBeforeRead(writes, other, source)) &&
            !isKeptAlive(store, place, source));
          if (shared === undefined || reported.has(shared.variable)) continue;
          reported.add(shared.variable);
          context.report({ node, messageId: "sharedPromise" });
        }
      },
    };
  },
});

/** Read from the disk only for a file that keeps an I/O promise, so an editor that stays open never sees an old answer. */
function isInWorker(filename: string, cwd: string): boolean {
  const root = resolve(cwd);
  for (let folder = dirname(resolve(root, filename)); !relative(root, folder).startsWith(".."); folder = dirname(folder)) {
    if (WRANGLER_FILES.some((name) => existsSync(join(folder, name)))) return !relative(folder, resolve(root, filename)).startsWith("tools/");
    if (folder === root || existsSync(join(folder, "package.json"))) return false;
  }
  return false;
}

function isBrowserModule(source: SourceCode): boolean {
  return source.ast.body.some((statement) =>
    statement.type === "ExpressionStatement" && statement.directive === "use client" ||
    statement.type === "ImportDeclaration" && (statement.source.value === "@hono/node-server" ||
      /^(?:node:)?process$/u.test(statement.source.value) && statement.specifiers.some(({ local }) => local.name === "argv") ||
      statement.source.value === "react" && statement.specifiers.some(({ local }) => REACT_HOOK.test(local.name)))) ||
    source.scopeManager.globalScope?.through.some(({ identifier }) => {
      const parent = parentOf(identifier);
      if (identifier.name === "navigator" && parent?.type === "MemberExpression" &&
        parent.object === identifier && getPropertyName(parent) === "userAgent") return false;
      return BROWSER_GLOBALS.has(identifier.name) && !(parent?.type === "UnaryExpression" && parent.operator === "typeof");
    }) === true;
}

function isOtherRuntimeCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const [first] = call.arguments;
  if (isGlobalFetch(call, source)) {
    return startsWithSlash(first, source) || first !== undefined && /^(?:https?:)?\/\/metadata\.google\.internal(?:[:/]|$)/iu.test(sqlTextOf(first) ?? "");
  }
  const receiver = receiverOf(call);
  if (receiver !== null) {
    const name = calleeName(call);
    return name === "serve" && isUnboundName(receiver, "Bun", source) ||
      name === "listen" && isNodeListener(receiver, source);
  }
  return isUnboundName(call.callee, "addEventListener", source) && first !== undefined &&
    !/^(?:fetch|rejectionhandled|scheduled|unhandledrejection)$/u.test(sqlTextOf(first) ?? "") && sqlTextOf(first) !== null;
}

function isNodeListener(receiver: Node, source: SourceCode): boolean {
  const created = resolveAlias(receiver, source);
  if (created.type !== "CallExpression" || calleeName(created) !== "createServer") return false;
  const module = importedFrom(receiverOf(created) ?? created.callee, source);
  // Cloudflare can route requests to a Node HTTP listener through its Worker bridge.
  return module !== null && NODE_HTTP.test(module) && !source.ast.body.some((statement) =>
    statement.type === "ImportDeclaration" && statement.source.value === "cloudflare:node");
}

function startsWithSlash(url: Node | undefined, source: SourceCode): boolean {
  const written = url === undefined ? null : unwrapChain(url);
  const [value] = written === null ? [] : written.type === "Identifier" ? valuesOf(written, source) : [written];
  return value !== undefined && /^\/(?!\/)/u.test(sqlTextOf(value) ?? "");
}

/** `place = value`, `place ??= value` and `map.set(key, value)` inside a function, once for each value of a stored object. */
function storeOf(node: Node, source: SourceCode): readonly Store[] {
  if (enclosingFunction(node) === null) return [];
  if (node.type === "AssignmentExpression") return isLocal(node.left, source) ? [] : storesOf(node, placesOf(node.left, source), node.right);
  if (node.type !== "CallExpression") return [];
  const [key, value] = node.arguments;
  const map = receiverOf(node);
  if (key === undefined || value === undefined || map === null || isRequestKey(key, source)) return [];
  const shared = placesOf(map, source).filter(({ keys, variable }) => keys.length > 0 || !isWeakMap(variable) ||
    !CONNECTION_TYPE.test(typeOf(key, source)) && (isHandle(key, source) || DATABASE_TYPE.test(typeOf(key, source)) || isWorkerEnv(key, source) || isSharedIdentifier(key, source)));
  return storesOf(node, shared.map((place) => inside(place, mapEntry(key, source))), value);
}

function storesOf(node: Node, places: readonly Place[], value: Node): readonly Store[] {
  const object = unwrapChain(value);
  if (places.length === 0) return [];
  if (object.type !== "ObjectExpression") return [{ node, places, value }];
  return object.properties.flatMap((property) => {
    const name = property.type === "Property" ? getPropertyName(property) : null;
    return property.type !== "Property" || name === null ? [] : storesOf(node, places.map((place) => inside(place, name)), property.value);
  });
}

/** Its keys are objects: the database, which all requests share, or a request, its headers or its context, which they don't. */
function isWeakMap(variable: TsVariable): boolean {
  const init = initializerOf(variable);
  return init?.type === "NewExpression" && init.callee.type === "Identifier" && init.callee.name === "WeakMap";
}

function initializerOf(variable: TsVariable | null): Node | null {
  const node = variable?.defs[0]?.node;
  return node?.type === "VariableDeclarator" ? node.init : null;
}

/** The parts of module variables that an expression may stand for, also through local variables. */
function placesOf(node: Node, source: SourceCode, seen = new Set<TsVariable>()): readonly Place[] {
  const value = unwrapChain(node);
  switch (value.type) {
    case "Identifier": {
      const variable = variableOf(value, source);
      const definition = variable?.defs[0];
      if (variable === null || definition === undefined || seen.has(variable)) return [];
      if (!isLocal(value, source)) {
        return definition.type === "Variable" ? [{ variable, keys: [], via: value }] : [];
      }
      seen.add(variable);
      const key = destructuredKey(definition.name);
      return valuesOf(value, source).flatMap((written) => placesOf(written, source, seen)).map((place) => key === null ? place : inside(place, key));
    }
    case "MemberExpression":
      return placesOf(value.object, source, seen).map((place) => inside(place, getPropertyName(value)));
    case "CallExpression": {
      const map = calleeName(value) === "get" ? receiverOf(value) : null;
      const [key] = value.arguments;
      return map === null || key === undefined || isRequestKey(key, source) ? [] :
        placesOf(map, source, seen).map((place) => inside(place, mapEntry(key, source)));
    }
    case "AssignmentExpression":
      return value.operator === "=" ? [] : placesOf(value.left, source, seen);
    case "LogicalExpression":
    case "ConditionalExpression":
      return choicesOf(value).flatMap((choice) => placesOf(choice, source, seen));
    default:
      return [];
  }
}

function isLocal(target: Node, source: SourceCode): boolean {
  const scope = variableOf(target, source)?.scope.type;
  return scope !== undefined && scope !== "module" && scope !== "global";
}

function inside(place: Place, key: PlaceKey): Place {
  return { ...place, keys: [...place.keys, key] };
}

function isSamePlace(left: Place, right: Place, match: "possible" | "exact" = "possible"): boolean {
  if (left.variable !== right.variable || left.keys.length !== right.keys.length) return false;
  return left.keys.every((key, index) => {
    const other = right.keys[index];
    if (key === null || other === null) return match === "possible" && key === other;
    if (typeof key !== "object" || typeof other !== "object") return key === other;
    if (key.value === UNKNOWN_MAP_KEY || other.value === UNKNOWN_MAP_KEY) {
      return match === "possible" || key.value === other.value && key.binding !== null && key.binding === other.binding;
    }
    if (key.value !== other.value && !Object.is(key.value, other.value)) return false;
    if (match === "exact" || key.value === null || typeof key.value !== "object") return true;
    const allocation = enclosingFunction(key.value);
    return allocation === null || allocation !== enclosingFunction(left.via) || allocation !== enclosingFunction(right.via);
  });
}

/** Maps compare primitives by value and objects by identity. */
function mapEntry(key: Node, source: SourceCode): MapEntry {
  const origin = resolveAlias(key, source);
  if (origin.type === "ObjectExpression" || origin.type === "ArrayExpression" || isFunction(origin) ||
    origin.type === "CallExpression" && isUnboundName(origin.callee, "Symbol", source)) {
    return { value: origin, binding: null };
  }
  const evaluated = staticValue(origin);
  if (evaluated !== null) {
    const value = evaluated.value;
    if (value == null || typeof value === "string" || typeof value === "number" ||
      typeof value === "bigint" || typeof value === "boolean") return { value, binding: null };
  }
  return { value: UNKNOWN_MAP_KEY, binding: stableBinding(origin, source) };
}

function stableBinding(node: Node, source: SourceCode): TsVariable | null {
  const binding = variableOf(node, source);
  return binding !== null && binding.defs.length === 1 && stableValueBinding(binding) ? binding : null;
}

/** Follow non-destructured aliases that cannot be reassigned. */
function resolveAlias(node: Node, source: SourceCode, until: "shared-binding" | "value" = "value"): Node {
  let value = unwrapChain(node);
  const seen = new Set<TsVariable>();
  while (value.type === "Identifier") {
    const binding = stableBinding(value, source);
    const declarator = binding?.defs[0]?.node;
    if (binding === null || seen.has(binding) || until === "shared-binding" && !isLocal(value, source) || declarator?.type !== "VariableDeclarator" ||
      declarator.id.type !== "Identifier" || declarator.init === null) break;
    seen.add(binding);
    value = unwrapChain(declarator.init);
  }
  return value;
}

function isSharedIdentifier(node: Node, source: SourceCode): boolean {
  const value = resolveAlias(node, source, "shared-binding");
  const binding = variableOf(value, source);
  return binding !== null && !isLocal(value, source);
}

function isRequestKey(node: Node, source: SourceCode): boolean {
  const seen = new Set<Node>();
  let value = resolveAlias(node, source);
  while (value.type === "MemberExpression" && /^(?:executionCtx|req|request|headers)$/u.test(nameOf(value))) {
    if (seen.has(value)) return false;
    seen.add(value);
    value = resolveAlias(value.object, source);
  }
  const parameter = stableBinding(value, source)?.defs[0];
  return parameter?.type === "Parameter" && enclosingFunction(parameter.name) === enclosingFunction(node) &&
    REQUEST_KEY_TYPE.test(typeOfVariable(parameter.name, source).trim().replace(/^:\s*/u, ""));
}

/** `snapshot` in `const { snapshot } = pending`. */
function destructuredKey(name: Node): string | null {
  const property = parentOf(name);
  return property?.type === "Property" && parentOf(property)?.type === "ObjectPattern" ? getPropertyName(property) : null;
}

/** Follow waits through promise chains and native combinators given an inline array. */
function waitedPlaces(wait: Node, source: SourceCode): readonly Place[] {
  const value = unwrapChain(wait);
  if (value.type === "CallExpression") {
    if (isWaitUntil(value, source)) return [];
    const name = calleeName(value) ?? "";
    const receiver = receiverOf(value);
    if (receiver !== null && PROMISE_CHAIN.test(name)) return waitedPlaces(receiver, source);
    const [first] = value.arguments;
    if (receiver !== null && PROMISE_COMBINATOR.test(name) && isUnboundName(receiver, "Promise", source) && first !== undefined) {
      const array = unwrapChain(first);
      if (array.type === "ArrayExpression") {
        return array.elements.flatMap((element) => element === null || element.type === "SpreadElement" ? [] : waitedPlaces(element, source));
      }
    }
  }
  return placesOf(value, source);
}

/** Every path to the read writes fresh work and reaches the read without suspending. */
function replacedBeforeRead(writes: readonly Store[], read: Place, source: SourceCode): boolean {
  const owner = enclosingFunction(read.via);
  const branches = new Map<ESTree.IfStatement, Node>();
  for (const { node, places, value } of writes) {
    if (node.range[1] > read.via.range[0] || enclosingFunction(node) !== owner ||
      !places.some((place) => isSamePlace(place, read, "exact")) ||
      (node.type === "AssignmentExpression" ? node.operator !== "=" : unwrapChain(node).type === "ChainExpression") ||
      placesOf(value, source).some(({ variable }) => variable === read.variable) ||
      read.variable.references.some(({ identifier }) => contains(value, identifier))) continue;
    const statement = expressionStatementOf(node);
    if (statement === null || statement.type === "ReturnStatement") continue;
    if (statementReaches(statement, read.via) && !suspendsBetween(node, read.via, source)) return true;
    const block = parentOf(statement);
    const branch = block?.type === "BlockStatement" ? block : statement;
    const decision = parentOf(branch);
    if (decision?.type !== "IfStatement" || decision.alternate === null ||
      decision.range[1] > read.via.range[0] || !statementReaches(decision, read.via) ||
      suspendsBetween(node, read.via, source)) continue;
    const other = branches.get(decision);
    if (other !== undefined && other !== branch) return true;
    branches.set(decision, branch);
  }
  return false;
}

/** A statement before the read in the same block, or inside a try that must run it. */
function statementReaches(statement: Node, later: Node, { evenAfterThrow = false } = {}): boolean {
  for (let block = parentOf(statement); block?.type === "BlockStatement";) {
    if (contains(block, later)) return true;
    const holder = parentOf(block);
    if (holder?.type !== "TryStatement" || holder.block !== block ||
      holder.handler !== null && !unconditionallyTerminates(holder.handler.body) &&
      !evenAfterThrow) break;
    block = parentOf(holder);
  }
  return false;
}

function suspendsBetween(earlier: Node, later: Node, source: SourceCode): boolean {
  const owner = enclosingFunction(earlier);
  if (owner?.body == null) return false;
  function check(node: Node): boolean {
    if (isFunction(node) || node.range[1] < earlier.range[1] || node.range[0] > later.range[0]) return false;
    const suspension = node.type === "ForOfStatement" && node.await ? node.right.range[1] :
      node.type === "AwaitExpression" || node.type === "YieldExpression" ? node.range[1] : null;
    if (suspension !== null && suspension > earlier.range[1] && suspension <= later.range[0]) return true;
    return forEachAstChild(node, source.visitorKeys, check);
  }
  return check(owner.body);
}

/** Keep a promise alive in the invocation that starts it. */
function isKeptAlive({ node, value }: Store, shared: Place, source: SourceCode): boolean {
  const producer = enclosingFunction(node);
  if (producer === null) return false;
  const local = stableBinding(unwrapChain(value), source);
  const mentions = [
    ...(node.type === "AssignmentExpression" ? [node] : []),
    ...(local?.references ?? []).filter((reference) => reference.isRead()).map(({ identifier }) => identifier),
    ...shared.variable.references.filter((reference) => reference.isRead()).flatMap(({ identifier }) => mentionsPlace(identifier, shared, source)),
  ];
  return mentions.some((mention) => {
    if (isGivenToDeferral(mention, node, source)) return true;
    if (enclosingFunction(mention) !== producer) return false;
    const handoff = handoffCall(mention, source);
    return handoff !== null && (mention === node || reachesHandoff(node, handoff.call, source));
  }) || returnsStoredPromise(node, producer, shared, source) && onlyCalledInWaitUntil(producer, source);
}

/** `after(() => work)` and `deferWrites("refresh", async () => { await work; })`: an imported helper that keeps its request alive. */
function isGivenToDeferral(mention: Node, store: Node, source: SourceCode): boolean {
  const producer = enclosingFunction(store);
  for (let node = parentOf(mention); node !== null && node !== producer; node = parentOf(node)) {
    if (node.type === "CallExpression" && enclosingFunction(node) === producer && !isPromiseStep(node, source) && (node.range[0] >= store.range[1] || contains(node, store))) {
      return DEFERRAL.test(calleeName(node) ?? "") && importedFrom(node.callee, source) !== null;
    }
  }
  return false;
}

/** `work.catch(log)` and `Promise.allSettled([work])` pass the promise on. */
function isPromiseStep(call: ESTree.CallExpression, source: SourceCode): boolean {
  const receiver = receiverOf(call);
  const name = calleeName(call) ?? "";
  return receiver !== null && (PROMISE_CHAIN.test(name) || PROMISE_COMBINATOR.test(name) && isUnboundName(receiver, "Promise", source));
}

function mentionsPlace(identifier: Node, shared: Place, source: SourceCode): readonly Node[] {
  for (let mention = identifier; ;) {
    if (placesOf(mention, source).some((place) => isSamePlace(place, shared, "exact"))) return [mention];
    const parent = parentOf(mention);
    if (parent?.type !== "MemberExpression" || parent.object !== mention) return [];
    const call = parentOf(parent);
    mention = call?.type === "CallExpression" && call.callee === parent && calleeName(call) === "get" ? call : parent;
  }
}

interface Handoff {
  readonly call: ESTree.CallExpression;
  readonly contextParameter: Node | null;
}

/** Follow the promise and its context through same-file forwarding helpers. */
function handoffCall(value: Node, source: SourceCode, seen = new Set<Node>()): Handoff | null {
  const argument = promiseArgument(value);
  const call = directArgumentCall(argument);
  if (call === null || seen.has(call)) return null;
  const direct = waitUntilContext(call, source);
  if (direct !== null) return { call, contextParameter: direct.type === "Identifier" ? direct : null };
  seen.add(call);
  const fn = functionOf(call.callee, source);
  const body = fn?.body;
  const parameter = fn?.params[call.arguments.findIndex((value) => value === argument)];
  if (fn === null || body == null || parameter?.type !== "Identifier") return null;
  const positions = new Map<Node, number>(fn.params.map((param, position) => [param, position]));
  for (const { identifier } of stableBinding(parameter, source)?.references ?? []) {
    if (enclosingFunction(identifier) !== fn) continue;
    const next = handoffCall(identifier, source, seen);
    if (next === null || next.call !== body && !reachesHandoff(body, next.call, source)) continue;
    const context = forwardedContext(next, call, positions, source);
    if (context !== undefined) return { call, contextParameter: context };
  }
  return null;
}

function forwardedContext(
  next: Handoff,
  call: ESTree.CallExpression,
  positions: ReadonlyMap<Node, number>,
  source: SourceCode,
): Node | null | undefined {
  if (next.contextParameter === null) return null;
  const position = positions.get(next.contextParameter);
  const forwarded = position === undefined ? undefined : call.arguments[position];
  if (forwarded === undefined) return undefined;
  const context = executionContext(forwarded, source);
  if (context === null) return undefined;
  return context.type === "Identifier" ? context : null;
}

function promiseArgument(value: Node): Node {
  let argument = outerExpression(value);
  for (let member = parentOf(argument); member?.type === "MemberExpression" && member.object === argument; member = parentOf(argument)) {
    const chain = parentOf(member);
    if (chain?.type !== "CallExpression" || chain.callee !== member || !PROMISE_CHAIN.test(calleeName(chain) ?? "")) break;
    argument = outerExpression(chain);
  }
  return argument;
}

function isWaitUntil(call: ESTree.CallExpression, source: SourceCode): boolean {
  return waitUntilContext(call, source) !== null;
}

function waitUntilContext(call: ESTree.CallExpression, source: SourceCode): Node | null {
  const receiver = receiverOf(call);
  const callee = unwrapChain(call.callee);
  if (calleeName(call) !== "waitUntil" || receiver === null || call.optional ||
    callee.type === "MemberExpression" && callee.optional || call.arguments.length !== 1) return null;
  return executionContext(receiver, source);
}

/** Return the parameter supplying the context, or the OpenNext lookup itself. */
function executionContext(receiver: Node, source: SourceCode): Node | null {
  const context = resolveAlias(receiver, source);
  if (context.type === "MemberExpression" && (nameOf(context) === "executionCtx" ||
    nameOf(context) === "ctx" && unwrapChain(context.object).type === "ThisExpression")) return context;
  if (context.type === "MemberExpression" && nameOf(context) === "ctx") {
    return openNextContext(context.object, receiver, source);
  }
  if (context.type !== "Identifier") return null;
  const definition = stableBinding(context, source)?.defs[0];
  if (definition?.type === "Parameter" && definition.name.type === "Identifier" && !definition.name.optional &&
    enclosingFunction(definition.name) === enclosingFunction(receiver) &&
    isContextParameter(definition.name, source)) return definition.name;
  return definition?.type === "Variable" && destructuredKey(definition.name) === "ctx" &&
    definition.node.type === "VariableDeclarator" && definition.node.init !== null
    ? openNextContext(definition.node.init, receiver, source) : null;
}

/** By its type, or by its name where a handler type such as `ExportedHandler` or `PagesFunction` gives the type. */
function isContextParameter(name: Node, source: SourceCode): boolean {
  const type = typeOfVariable(name, source);
  return type.trim() === "" ? /^(?:context|ctx|executionContext)$/u.test(nameOf(name)) : /^:\s*(?:EventContext\b|ExecutionContext(?:<.*>)?\s*$|Pick<\s*ExecutionContext\b|\w*WaitUntil\s*$)/u.test(type);
}

function openNextContext(lookup: Node, receiver: Node, source: SourceCode): Node | null {
  const value = resolveAlias(lookup, source);
  const call = value.type === "AwaitExpression" ? unwrapChain(value.argument) : value;
  return call.type === "CallExpression" && !call.optional && calleeName(call) === "getCloudflareContext" &&
    importedFrom(call.callee, source) === "@opennextjs/cloudflare" &&
    enclosingFunction(call) === enclosingFunction(receiver) ? call : null;
}

function returnsStoredPromise(write: Node, fn: FunctionNode, shared: Place, source: SourceCode): boolean {
  if (fn.body?.type !== "BlockStatement") return false;
  const statement = expressionStatementOf(write);
  const last = fn.body.body.at(-1);
  return last?.type === "ReturnStatement" && last.argument !== null && statement === fn.body.body.at(-2) &&
    waitedPlaces(last.argument, source).some((place) => isSamePlace(place, shared, "exact"));
}

function onlyCalledInWaitUntil(fn: FunctionNode, source: SourceCode): boolean {
  const holder = parentOf(fn);
  const name = fn.type === "FunctionDeclaration" ? fn.id : holder?.type === "VariableDeclarator" ? holder.id : null;
  const declaration = holder?.type === "VariableDeclarator" ? parentOf(holder) : fn;
  if (name?.type !== "Identifier" || declaration === null) return false;
  const wrapper = parentOf(declaration);
  if (wrapper?.type === "ExportNamedDeclaration" || wrapper?.type === "ExportDefaultDeclaration") return false;
  const reads = stableBinding(name, source)?.references.filter((reference) => reference.isRead()) ?? [];
  return reads.length > 0 && reads.every(({ identifier }) => {
    const call = parentOf(identifier);
    const handoff = call?.type === "CallExpression" && call.callee === identifier ? directArgumentCall(call) : null;
    return handoff !== null && isWaitUntil(handoff, source);
  });
}

function reachesHandoff(start: Node, call: ESTree.CallExpression, source: SourceCode): boolean {
  const statement = expressionStatementOf(call);
  let block = statement === null ? null : parentOf(statement);
  if (block?.type !== "BlockStatement" || statement === null) return false;
  let handoff = statement;
  const guard = parentOf(block);
  const receiver = receiverOf(call);
  if (guard?.type === "IfStatement" && guard.consequent === block && isWaitUntil(call, source) && receiver?.type === "Identifier" &&
    variableOf(guard.test, source) === variableOf(receiver, source)) {
    handoff = guard;
    block = parentOf(guard);
  }
  if (block?.type !== "BlockStatement") return false;
  const producing = start === block ? null : expressionStatementOf(start);
  if (start !== block && (producing === null || parentOf(producing) !== block || producing.range[1] > handoff.range[0] ||
    suspendsBetween(start, call, source))) return false;
  return !block.body.some((child) => child.range[0] >= (producing?.range[1] ?? 0) && child.range[1] <= handoff.range[0] && canExitBeforeHandoff(child, source));
}

function canExitBeforeHandoff(node: Node, source: SourceCode): boolean {
  if (isFunction(node)) return false;
  if (node.type === "AwaitExpression" || node.type === "YieldExpression" || unconditionallyTerminates(node)) return true;
  return forEachAstChild(node, source.visitorKeys, (child) => canExitBeforeHandoff(child, source));
}

function expressionStatementOf(expression: Node): Node | null {
  let statement = parentOf(outerExpression(expression));
  while (statement?.type === "AwaitExpression" || statement?.type === "VariableDeclarator") statement = parentOf(statement);
  return statement?.type === "ExpressionStatement" || statement?.type === "VariableDeclaration" || statement?.type === "ReturnStatement" ? statement : null;
}

function importedFrom(name: Node, source: SourceCode): string | null {
  const definition = variableOf(name, source)?.defs[0];
  return definition?.type === "ImportBinding" && definition.parent?.type === "ImportDeclaration" ? definition.parent.source.value : null;
}

function startsIo(store: Store, source: SourceCode): boolean {
  const { places, value } = store;
  return !isSettled(store, source) && startedCalls(value, source).some((call) => placesOf(call, source).length === 0 &&
    (isPromise(call, source) || call.type === "CallExpression" && places.some(({ variable }) => isTypedAsPromise(variable, source))) && doesIo(call, source));
}

/** `await work; running.set(id, work);`, also through an alias, a promise chain or a combinator, and after a caught failure. */
function isSettled({ node, value }: Store, source: SourceCode): boolean {
  const stored = unwrapChain(value);
  const owner = enclosingFunction(node);
  if (stored.type !== "Identifier" || owner?.body == null) return false;
  const work = resolveAlias(stored, source);
  if (work.type === "Identifier") return false;
  const isWork = (child: Node): boolean => child.type === "Identifier" ? resolveAlias(child, source) === work :
    !isFunction(child) && forEachAstChild(child, source.visitorKeys, isWork);
  const settles = (child: Node): boolean => {
    if (isFunction(child) || child.range[0] >= node.range[0]) return false;
    if (child.type === "AwaitExpression" && child.range[1] <= node.range[0] && isWork(child.argument)) {
      const statement = certainStatementOf(child);
      return statement !== null && statementReaches(statement, node, { evenAfterThrow: true });
    }
    return forEachAstChild(child, source.visitorKeys, settles);
  };
  const callback = directArgumentCall(owner);
  const awaited = callback !== null && calleeName(callback) === "then" ? receiverOf(callback) : null;
  return awaited !== null && callback?.arguments[0] === owner && isWork(awaited) || settles(owner.body);
}

/** The statement that always evaluates the expression. */
function certainStatementOf(expression: Node): Node | null {
  let node = parentOf(expression);
  while (node !== null && !/(?:Declaration|Statement)$/u.test(node.type)) {
    if (isFunction(node) || node.type === "LogicalExpression" || node.type === "ConditionalExpression") return null;
    node = parentOf(node);
  }
  return node?.type === "ExpressionStatement" || node?.type === "IfStatement" || node?.type === "VariableDeclaration" ? node : null;
}

/** The calls whose result an expression may be, when nothing awaited them. */
function startedCalls(node: Node, source: SourceCode, seen = new Set<TsVariable>()): readonly Node[] {
  const value = unwrapChain(node);
  switch (value.type) {
    case "CallExpression":
    case "NewExpression":
      return [value];
    case "Identifier": {
      const variable = variableOf(value, source);
      if (variable === null || seen.has(variable) || !isLocal(value, source)) return [];
      seen.add(variable);
      return valuesOf(value, source).flatMap((written) => startedCalls(written, source, seen));
    }
    case "AssignmentExpression":
      return startedCalls(value.right, source, seen);
    case "LogicalExpression":
    case "ConditionalExpression":
      return choicesOf(value).flatMap((choice) => startedCalls(choice, source, seen));
    default:
      return [];
  }
}

function isPromise(call: Node, source: SourceCode): boolean {
  if (call.type === "NewExpression") return call.callee.type === "Identifier" && call.callee.name === "Promise";
  if (call.type !== "CallExpression") return false;
  const name = calleeName(call) ?? "";
  const receiver = receiverOf(call);
  if (isGlobalFetch(call, source) || isWorkerPromiseCall(call, source) ||
    receiver !== null && (PROMISE_CHAIN.test(name) || PROMISE_COMBINATOR.test(name) && isUnboundName(receiver, "Promise", source))) return true;
  const called = functionOf(call.callee, source);
  return called !== null && (called.async || called.returnType != null && PROMISE_TYPE.test(source.getText(called.returnType)));
}

/** Whether the written type of the variable says that a promise is stored in it directly. One in an object needs a proof of its own. */
function isTypedAsPromise(variable: TsVariable, source: SourceCode): boolean {
  const [definition] = variable.defs;
  if (definition === undefined) return false;
  const init = initializerOf(variable);
  const made = init?.type === "NewExpression" && init.typeArguments != null ? source.getText(init.typeArguments) : "";
  const written = typeOfVariable(definition.name, source) + made;
  return PROMISE_TYPE.test(written) && !written.includes("{");
}

/** Whether the call, or a function of this file that it mentions, talks to a database, the network or another binding. What it awaits first is done by then. */
function doesIo(call: Node, source: SourceCode): boolean {
  const caller = enclosingFunction(call);
  const found = new Set([call]);
  for (const node of found) {
    if (node.type === "AwaitExpression" && enclosingFunction(node) === caller ||
      node.type === "UnaryExpression" && node.operator === "void" || isDetachedIo(node, source)) continue;
    if (isIo(node, source) || (node === call || isWaitedOn(node, source)) && isIoWhenWaitedOn(node, source)) return true;
    for (const invoked of invokedFunctions(node, source)) {
      if (invoked.body !== null) found.add(invoked.body);
    }
    forEachAstChild(node, source.visitorKeys, (child) => {
      if (!isFunction(child)) found.add(child);
    });
  }
  return false;
}

function isIo(node: Node, source: SourceCode): boolean {
  return node.type === "CallExpression" ? isIoCall(node, source) : node.type === "TaggedTemplateExpression" && isSqlExecutionTag(node.tag, source);
}

/** Names that synchronous helpers share with a database, so something must wait for the result. */
function isIoWhenWaitedOn(node: Node, source: SourceCode): boolean {
  return node.type === "CallExpression" ? runsPreparedStatement(node, source) || reachesDatabase(node, source)
    : node.type === "TaggedTemplateExpression" && isQueryTag(node.tag, source) && SQL_TEXT.test(sqlTextOf(node) ?? "");
}

/** `await call`, `call.then()`, or a call that an async function returns: its result is a promise. */
function isWaitedOn(node: Node, source: SourceCode): boolean {
  let value = outerExpression(node);
  const list = parentOf(value);
  const combined = list?.type === "ArrayExpression" ? directArgumentCall(list) : null;
  const combinator = combined === null ? null : receiverOf(combined);
  if (combined !== null && combinator !== null && PROMISE_COMBINATOR.test(calleeName(combined) ?? "") && isUnboundName(combinator, "Promise", source)) value = outerExpression(combined);
  const parent = parentOf(value);
  if (parent?.type === "AwaitExpression") return true;
  if (parent?.type === "MemberExpression") return parent.object === value && PROMISE_CHAIN.test(nameOf(parent));
  const fn = enclosingFunction(value);
  return fn !== null && (parent?.type === "ReturnStatement" || parent === fn && fn.body === value) &&
    (fn.async || fn.returnType != null && PROMISE_TYPE.test(source.getText(fn.returnType)));
}

/** A call of code outside this file that is given the database, is a method of an object made with it, or comes from a database module. */
function reachesDatabase(call: ESTree.CallExpression, source: SourceCode): boolean {
  const name = calleeName(call) ?? "";
  if (functionOf(call.callee, source) !== null || MAKES_CLIENT.test(name) || /^(?:bind|prepare)$/u.test(name)) return false;
  const receiver = receiverOf(call);
  if (receiver !== null && (isUnboundName(receiver, "Promise", source) || isSynchronousSql(receiver, source))) return false;
  const isAwaited = parentOf(outerExpression(call))?.type === "AwaitExpression";
  const module = importedFrom(resolveAlias(call.callee, source), source);
  return receiver !== null && (isHandle(receiver, source) || startsAtHandle(receiver, source) ||
    !SYNCHRONOUS_METHOD.test(name) && receiver.type === "MemberExpression" && isWorkerBinding(receiver, source)) ||
    module !== null && DATABASE_MODULE.test(module) && (DATA_OPERATION.test(name) || DATABASE_OPERATION.test(name)) ||
    (!MAKES_OBJECT.test(name) || DATABASE_OPERATION.test(name)) && call.arguments.some((argument) => isAwaited ? holdsHandle(argument, source) : isHandle(argument, source));
}

/** The database of a Durable Object, which answers at once. */
function isSynchronousSql(node: Node, source: SourceCode): boolean {
  return /^:\s*SqlStorage\s*$/u.test(typeOf(node, source));
}

/** `db` in `db.select().from(orders)` and `db.query.orders.findFirst()`. */
function startsAtHandle(receiver: Node, source: SourceCode): boolean {
  let root = receiver;
  while (root.type === "CallExpression" || root.type === "MemberExpression") root = unwrapChain(root.type === "CallExpression" ? root.callee : root.object);
  return root !== receiver && !isSynchronousSql(root, source) && isHandle(root, source);
}

/** `db`, or `{ calls: new CallStore(db) }`. */
function holdsHandle(argument: Node, source: SourceCode, seen = new Set<TsVariable>()): boolean {
  const value = unwrapChain(argument);
  return value.type === "ObjectExpression"
    ? value.properties.some((property) => property.type === "Property" && holdsHandle(property.value, source, seen))
    : isHandle(value, source, seen);
}

function isDetachedIo(node: Node, source: SourceCode): boolean {
  if (node.type === "ExpressionStatement") {
    const expression = unwrapChain(node.expression);
    return expression.type === "CallExpression" && isIoCall(expression, source);
  }
  if (node.type !== "CallExpression" || calleeName(node) !== "waitUntil") return false;
  const receiver = receiverOf(node);
  return receiver !== null && (isWaitUntil(node, source) ||
    /^:\s*ExecutionContext\s*$/u.test(typeOf(resolveAlias(receiver, source), source)));
}

function invokedFunctions(node: Node, source: SourceCode): readonly FunctionNode[] {
  const receiver = node.type === "CallExpression" ? receiverOf(node) : null;
  const calls = node.type === "CallExpression"
    ? [node.callee, ...(receiver !== null && (PROMISE_CHAIN.test(calleeName(node) ?? "") ||
      calleeName(node) === "map" && resolveAlias(receiver, source).type === "ArrayExpression") ? node.arguments : [])]
    : node.type === "NewExpression" && isUnboundName(node.callee, "Promise", source) ? node.arguments.slice(0, 1) : [];
  return calls.flatMap((callee) => {
    const fn = functionOf(callee, source);
    return fn === null ? [] : [fn];
  });
}

function isSqlExecutionTag(tag: Node, source: SourceCode): boolean {
  const value = resolveAlias(tag, source);
  return isHandle(value, source) || importedFrom(value, source) === "postgres" ||
    value.type === "CallExpression" && importedFrom(value.callee, source) === "postgres";
}

/** A tag that this file is given or gets from a database module, but not a text helper or Drizzle's `sql`, which only builds a part of a query. */
function isQueryTag(tag: Node, source: SourceCode): boolean {
  const module = importedFrom(resolveAlias(tag, source), source);
  return functionOf(tag, source) === null && (module === null || DATABASE_MODULE.test(module) || nameOf(tag) === "sql" && !module.startsWith("drizzle-orm"));
}

/** Evidence of network, storage, or database operations at a call site. */
function isIoCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const name = calleeName(call) ?? "";
  if (functionOf(call.callee, source) !== null || MAKES_CLIENT.test(name)) return false;
  if (name === "fetch") return isGlobalFetch(call, source) || isWorkerPromiseCall(call, source);
  if (isWorkerPromiseCall(call, source)) return true;
  const receiver = receiverOf(call);
  if (name === "exec" && receiver !== null && isSynchronousSql(receiver, source)) return false;
  const bindingOperation = receiver !== null && (BINDING_METHOD.test(name) || DATABASE_OPERATION.test(name)) &&
    (isHandle(receiver, source) || receiver.type === "MemberExpression" && isWorkerBinding(receiver, source));
  if (bindingOperation) return true;
  const callee = resolveAlias(call.callee, source);
  const module = importedFrom(callee, source);
  if (module === null) return false;
  if (/^drizzle-orm\/[^/]+\/migrator$/u.test(module) && nameOf(callee) === "migrate") return true;
  return DATABASE_MODULE.test(module) && (IMPORTED_OPERATION.test(name) || DATABASE_OPERATION.test(name)) &&
    call.arguments.some((argument) => isHandle(argument, source) ||
      SQL_OPERATION.test(name) && SQL_TEXT.test(sqlTextOf(resolveAlias(argument, source)) ?? ""));
}

/** A method with visible Worker API evidence and a promise result. */
function isWorkerPromiseCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  const receiver = receiverOf(call);
  if (receiver === null) return false;
  const name = calleeName(call);
  const cache = resolveAlias(receiver, source);
  if (cache.type === "MemberExpression" && nameOf(cache) === "default" &&
    isUnboundName(unwrapChain(cache.object), "caches", source)) return /^(?:match|put|delete)$/u.test(name ?? "");
  if (name === "get" && /^:\s*(?:R2Bucket|KVNamespace)\s*$/u.test(typeOf(receiver, source))) return true;
  if (name !== "fetch") return name !== null && /^(?:all|batch|exec|first|raw|run)$/u.test(name) &&
    isD1Handle(receiver, source);
  if (/^:\s*(?:Fetcher|DurableObjectStub)(?:<|\s*$)/u.test(typeOf(receiver, source))) return true;
  if (receiver.type !== "MemberExpression") return false;
  const object = unwrapChain(receiver.object);
  const definition = variableOf(object, source)?.defs[0]?.name;
  const annotation = definition?.type === "Identifier" ? definition.typeAnnotation?.typeAnnotation : undefined;
  if (annotation?.type === "TSTypeLiteral") {
    return annotation.members.some((member) => member.type === "TSPropertySignature" && !member.computed && member.typeAnnotation != null &&
      getPropertyNameFromType(member.key) === nameOf(receiver) && /^:\s*(?:Fetcher|DurableObjectStub)(?:<|\s*$)/u.test(source.getText(member.typeAnnotation)));
  }
  return isWorkerEnv(object, source) && isWorkerBinding(receiver, source);
}

function isD1Handle(receiver: Node, source: SourceCode): boolean {
  const seen = new Set<Node>();
  let handle = receiver;
  while (!seen.has(handle)) {
    if (/^:\s*D1(?:Database|PreparedStatement)\s*$/u.test(typeOf(handle, source))) return true;
    seen.add(handle);
    const resolved = resolveAlias(handle, source);
    if (resolved !== handle) {
      handle = resolved;
      continue;
    }
    if (handle.type !== "CallExpression" || !/^(?:bind|prepare)$/u.test(calleeName(handle) ?? "")) break;
    const database = receiverOf(handle);
    if (database === null) break;
    handle = database;
  }
  return false;
}

/** `db.prepare(text).bind(id).run()` and `db.batch([db.prepare(text)])` of any type. Drivers that answer at once have the same names, so the caller checks that something waits. */
function runsPreparedStatement(call: ESTree.CallExpression, source: SourceCode): boolean {
  const name = calleeName(call) ?? "";
  if (name === "batch") return call.arguments.some((argument) => mentionsPrepare(resolveAlias(argument, source), source));
  let statement = /^(?:all|first|raw|run)$/u.test(name) ? receiverOf(call) : null;
  while (statement !== null) {
    const made = resolveAlias(statement, source);
    if (made.type !== "CallExpression") return false;
    if (calleeName(made) === "prepare") return true;
    statement = calleeName(made) === "bind" ? receiverOf(made) : null;
  }
  return false;
}

function mentionsPrepare(node: Node, source: SourceCode): boolean {
  return node.type === "CallExpression" && calleeName(node) === "prepare" ||
    forEachAstChild(node, source.visitorKeys, (child) => mentionsPrepare(child, source));
}

function getPropertyNameFromType(key: Node): string | null {
  return key.type === "Identifier" ? key.name : key.type === "Literal" && typeof key.value === "string" ? key.value : null;
}

function isGlobalFetch(call: ESTree.CallExpression, source: SourceCode): boolean {
  return calleeName(call) === "fetch" && nativeFetchReference(unwrapChain(call.callee), source);
}

function isUnboundName(node: Node, name: string, source: SourceCode): boolean {
  if (node.type !== "Identifier" || node.name !== name) return false;
  const binding = variableOf(node, source);
  return binding === null || binding.defs.length === 0;
}

function isWorkerEnv(node: Node, source: SourceCode): boolean {
  return /^:\s*(?:Env|\w+Env)\s*$/u.test(typeOf(unwrapChain(node), source));
}

/** A database, a bucket, or an object made with one of them. */
function isHandle(node: Node, source: SourceCode, seen = new Set<TsVariable>()): boolean {
  const awaited = unwrapChain(node);
  const value = awaited.type === "AwaitExpression" ? unwrapChain(awaited.argument) : awaited;
  switch (value.type) {
    case "Identifier":
      return holdsHandleVariable(value, source, seen);
    case "MemberExpression":
      return HANDLE_TYPE.test(typeOf(value, source)) || nameOf(value) === "connectionString" && isHandle(value.object, source, seen) || STORAGE_BINDING.test(nameOf(value)) && isWorkerBinding(value, source);
    case "NewExpression":
      return value.arguments.some((argument) => holdsHandle(argument, source, seen));
    case "CallExpression":
      return returnsHandle(value, source, seen);
    case "LogicalExpression":
    case "ConditionalExpression":
      return choicesOf(value).some((choice) => isHandle(choice, source, seen));
    default:
      return false;
  }
}

function holdsHandleVariable(name: Node & { readonly name: string }, source: SourceCode, seen: Set<TsVariable>): boolean {
  if (HANDLE_TYPE.test(typeOf(name, source))) return true;
  const module = importedFrom(name, source);
  if (module !== null && DATABASE_MODULE.test(module) && /^(?:db|pool|sql)$/u.test(name.name)) return true;
  const variable = variableOf(name, source);
  if (variable === null || seen.has(variable)) return false;
  seen.add(variable);
  return valuesOf(name, source).some((written) => isHandle(written, source, seen));
}

function returnsHandle(call: ESTree.CallExpression, source: SourceCode, seen: Set<TsVariable>): boolean {
  const name = calleeName(call) ?? "";
  const receiver = receiverOf(call);
  if ((name === "prepare" || name === "bind") && receiver !== null) return isHandle(receiver, source, seen);
  if (!MAKES_CLIENT.test(name)) return false;
  const module = importedFrom(call.callee, source);
  return module !== null && DATABASE_MODULE.test(module) || call.arguments.some((argument) => isHandle(argument, source, seen));
}

function isWorkerBinding(node: ESTree.MemberExpression, source: SourceCode): boolean {
  const object = unwrapChain(node.object);
  return (isWorkerEnv(object, source) || ENVIRONMENT.test(nameOf(object))) &&
    /^[A-Z][A-Z0-9_]*$/u.test(nameOf(node));
}

function nameOf(node: Node): string {
  if (node.type === "Identifier") return node.name;
  if (node.type !== "MemberExpression") return "";
  return node.property.type === "PrivateIdentifier" ? node.property.name : getPropertyName(node) ?? "";
}

/** The written type of a variable or of `this.field`. */
function typeOf(node: Node, source: SourceCode): string {
  const name = variableOf(node, source)?.defs[0]?.name;
  return name === undefined ? fieldTypeOf(node, source) : typeOfVariable(name, source);
}

/** Every value that is written to a variable. */
function valuesOf(node: Node, source: SourceCode): readonly Node[] {
  return variableOf(node, source)?.references.flatMap(({ writeExpr }) => writeExpr == null ? [] : [writeExpr]) ?? [];
}

function choicesOf(node: ESTree.ConditionalExpression | ESTree.LogicalExpression): readonly Node[] {
  return node.type === "LogicalExpression" ? [node.left, node.right] : [node.consequent, node.alternate];
}

/** A function written in place, one of this file by its name, or a method of this class. */
function functionOf(callee: Node, source: SourceCode): FunctionNode | null {
  const value = resolveAlias(callee, source);
  if (isFunction(value)) return value;
  if (value.type === "MemberExpression") {
    const object = resolveAlias(value.object, source);
    const body = object.type === "ThisExpression" ? classBodyOf(value) : constructedClass(object, source);
    return body === null ? null : methodOf(value, body, object.type === "ThisExpression", source);
  }
  const definition = stableBinding(value, source)?.defs[0];
  return definition?.type === "FunctionName" && isFunction(definition.node) ? definition.node : null;
}

function constructedClass(value: Node, source: SourceCode): ESTree.ClassBody | null {
  if (value.type !== "NewExpression") return null;
  const constructor = resolveAlias(value.callee, source);
  if (constructor.type === "ClassExpression") return constructor.body;
  const declaration = stableBinding(constructor, source)?.defs[0]?.node;
  return declaration?.type === "ClassDeclaration" ? declaration.body : null;
}

function methodOf({ property, computed }: ESTree.MemberExpression, body: ESTree.ClassBody, fromThis: boolean, source: SourceCode): FunctionNode | null {
  if (computed) return null;
  for (const member of body.body) {
    if ((member.type === "MethodDefinition" || member.type === "PropertyDefinition") && member.value !== null &&
      !member.computed && (fromThis || !member.static) &&
      isFunction(member.value) && source.getText(member.key) === source.getText(property)) return member.value;
  }
  return null;
}

function receiverOf(call: ESTree.CallExpression): Node | null {
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" ? unwrapChain(callee.object) : null;
}
