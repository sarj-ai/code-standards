/** @fileoverview _server-reads — which calls read from the server, and whether the answer reaches a state setter. */

import type { Context, ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { hookTupleElement, transitionStarter } from "../utils/react-transition.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isAnalyticsCall, isFetchCall, isGetRequest } from "./no-client-side-data-fetching.js";

const QUERY_PACKAGES: ReadonlySet<string> = new Set(["@tanstack/react-query", "swr"]);
const READ_WORD = /^(?:on )?(?:fetch|find|get|list|load|query|read|search)\b|\bfetch$/u;
const WRITE_WORD = /^(?:on )?[a-z]+ (?:and|or)\b|\bor (?:create|insert)\b/u;
const PROJECT_MODULE = /^(?:\.|@\/|~|#|src\/)/u;
const BROWSER_WORD = /\b(?:auth|session|token|(?:audio input|battery|buffer|camera|capacitor|chrome|clipboard|component|cookie|db|device|dimension|dom|duration|element|extension|font|geolocation|idb|image|indexed|indexeddb|locale|microphone|mime|module|offline|permission|position|script|sentry|speaker|storage|stripe|wasm|worker)s?)\b/u;
const FILE_NAME = /(?:blob|buffer|canvas|element|files?)$/iu;
const FILE_TYPE = /\b(?:ArrayBuffer|AudioBuffer|Blob|DataView|File|FileList|ImageData|MediaStream|Uint8Array|HTML\w*Element)\b/u;
export const PROMISE_METHODS: ReadonlySet<string> = new Set(["then", "catch", "finally"]);
export const ARRAY_METHODS: ReadonlySet<string> = new Set(["filter", "find", "flatMap", "forEach", "map"]);

const DELAYING_CALL = /^(?:setTimeout|request(?:AnimationFrame|IdleCallback)|\w*(?:[dD]ebounce|[tT]hrottle)\w*)$/u;
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["globalThis", "self", "window"]);

const MAX_PASSES = 20;

export type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

export interface StoredRead {
  readonly read: ESTree.CallExpression;
  readonly setter: ESTree.IdentifierReference;
}

export interface ServerReads {
  /** Runs these functions and returns the reads whose answer reaches a state setter. */
  follow(starts: readonly (Node | undefined)[]): readonly StoredRead[];
  /** These functions and everything they run. */
  reach(starts: readonly FunctionNode[]): ReadonlySet<FunctionNode>;
  /** The read whose answer is part of this value. */
  carried(node: Node): ESTree.CallExpression | null;
  /** Where a called function comes from: a module of the project, or a prop of the component. */
  origin(callee: Node): string | null;
  isSetter(input: Node | undefined): boolean;
  functionOf(input: Node | undefined): FunctionNode | null;
  variable(node: Node): TsVariable | null;
  /** The calls that run this function, directly or as their callback. */
  sites(fn: FunctionNode): readonly ESTree.CallExpression[];
  /** Grows with every newly found call, so a caller can tell when an earlier answer of `sites` is old. */
  readonly siteCount: number;
}

/** Follows what the functions of a component run. */
export class ServerReadTrace implements ServerReads {
  readonly #source: SourceCode;
  readonly #component: FunctionNode | null;
  readonly #ignoredFetches: Node | null;
  readonly #counts: ((call: ESTree.CallExpression) => boolean) | null;
  readonly #running = new Set<FunctionNode>();
  readonly #values = new Map<TsVariable, ESTree.CallExpression>();
  readonly #pending = new Map<TsVariable, ESTree.CallExpression>();
  readonly #answers = new Map<FunctionNode, ESTree.CallExpression>();
  readonly #promises = new Map<FunctionNode, ESTree.CallExpression>();
  readonly #askedInPass = new Set<FunctionNode>();
  readonly #sites = new Map<FunctionNode, Set<ESTree.CallExpression>>();
  #siteCount = 0;
  readonly #starts = new Map<FunctionNode, Set<FunctionNode>>();
  #current: FunctionNode | null = null;
  readonly #unwrapping = new Set<TsVariable>();
  readonly #stored = new Map<Node, StoredRead>();

  /** With `counts`, that decides which calls are followed instead of their names, and work that a timer or a debounce starts is followed too. */
  constructor(source: SourceCode, component: FunctionNode | null, ignoredFetches: Node | null, counts: ((call: ESTree.CallExpression) => boolean) | null) {
    this.#source = source;
    this.#component = component;
    this.#ignoredFetches = ignoredFetches;
    this.#counts = counts;
  }

  follow(starts: readonly (Node | undefined)[]): readonly StoredRead[] {
    for (const start of starts) {
      const fn = this.functionOf(start);
      if (fn !== null) this.#running.add(fn);
    }
    const size = () => this.#running.size + this.#values.size + this.#pending.size + this.#answers.size + this.#promises.size;
    for (let known = -1, pass = 0; known !== size() && pass < MAX_PASSES; pass += 1) {
      known = size();
      this.#askedInPass.clear();
      for (const fn of this.#running) this.#run(fn);
    }
    return [...this.#stored.values()];
  }

  reach(starts: readonly FunctionNode[]): ReadonlySet<FunctionNode> {
    const reached = new Set(starts);
    for (const fn of reached) for (const next of this.#starts.get(fn) ?? []) reached.add(next);
    return reached;
  }

  get siteCount(): number {
    return this.#siteCount;
  }

  sites(fn: FunctionNode): readonly ESTree.CallExpression[] {
    return [...this.#sites.get(fn) ?? []];
  }

  #run(fn: FunctionNode): void {
    if (fn.body === null) return;
    this.#current = fn;
    if (fn.body.type !== "BlockStatement") this.#answer(fn, fn.body);
    this.#visit(fn.body);
  }

  #visit(node: Node): void {
    if (functionNode(node) !== null) return;
    if (node.type === "VariableDeclarator" && node.init !== null) {
      this.#store(this.#source.getDeclaredVariables(node) as TsVariable[], node.init);
    } else if (node.type === "AssignmentExpression") {
      const variable = this.variable(node.left);
      if (variable !== null) this.#store([variable], node.right);
    } else if (node.type === "ReturnStatement" && node.argument !== null) {
      const fn = enclosingFunction(node);
      if (fn !== null) this.#answer(fn, node.argument);
    } else if (node.type === "CallExpression") {
      this.#call(node);
    }
    forEachOwnAstChild(node, (child) => { this.#visit(child); });
  }

  #call(call: ESTree.CallExpression): void {
    const callee = unwrapExpression(call.callee);
    const [first] = call.arguments;
    const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
    if (callee.type === "MemberExpression" && method !== null && (PROMISE_METHODS.has(method) || ARRAY_METHODS.has(method))) {
      const read = method === "then" ? this.#promised(callee.object) : this.carried(callee.object);
      this.#start(call, first, [read]);
      if (method === "then") this.#start(call, call.arguments[1], []);
      if (method === "then") this.#keep(first, read);
    } else if (this.isSetter(callee) && first !== undefined) {
      this.#keep(callee, this.carried(functionNode(unwrapExpression(first))?.body ?? first));
    } else if (transitionStarter(this.#source, callee) !== null || calledName(callee) === "setInterval" || this.#delays(callee)) {
      this.#start(call, first, []);
    } else {
      this.#start(call, callee, call.arguments.map((argument) => this.carried(argument)));
    }
  }

  #keep(input: Node | undefined, read: ESTree.CallExpression | null): void {
    const setter = input === undefined ? null : unwrapExpression(input);
    if (setter?.type === "Identifier" && read !== null && !this.#stored.has(setter) && this.isSetter(setter)) this.#stored.set(setter, { read, setter: setter as ESTree.IdentifierReference });
  }

  #delays(callee: Node): boolean {
    return this.#counts !== null && DELAYING_CALL.test(calledName(callee) ?? "");
  }

  #start(site: ESTree.CallExpression, callee: Node | undefined, reads: readonly (ESTree.CallExpression | null)[]): void {
    const fn = this.functionOf(callee);
    if (fn === null) return;
    this.#running.add(fn);
    const sites = this.#sites.get(fn) ?? new Set();
    if (!sites.has(site)) this.#siteCount += 1;
    this.#sites.set(fn, sites.add(site));
    if (this.#current !== null) this.#starts.set(this.#current, (this.#starts.get(this.#current) ?? new Set()).add(fn));
    for (const variable of this.#source.getDeclaredVariables(fn) as TsVariable[]) {
      const read = reads[fn.params.findIndex((parameter) => variable.identifiers.some((name) => contains(parameter, name)))] ?? null;
      if (read !== null) this.#values.set(variable, read);
    }
  }

  #store(variables: readonly TsVariable[], value: Node): void {
    const read = this.carried(value);
    const pending = read === null ? this.#promised(value) : null;
    for (const variable of variables) {
      if (read !== null) this.#values.set(variable, read);
      if (pending !== null) this.#pending.set(variable, pending);
    }
  }

  #answer(fn: FunctionNode, value: Node): void {
    const read = this.carried(value) ?? this.#promised(value);
    if (read !== null && !this.#answers.has(fn)) this.#answers.set(fn, read);
  }

  carried(node: Node): ESTree.CallExpression | null {
    if (node.type === "Identifier") {
      const variable = this.variable(node);
      return variable === null ? null : this.#values.get(variable) ?? null;
    }
    const fn = functionNode(node);
    if (fn !== null) return fn.body !== null && isArrayCallback(fn) ? this.carried(fn.body) : null;
    if (node.type === "MemberExpression" && !node.computed) return this.carried(node.object);
    if (node.type === "Property" && !node.computed) return this.carried(node.value);
    if (node.type === "AwaitExpression") return this.#promised(node.argument);
    let read: ESTree.CallExpression | null = null;
    forEachOwnAstChild(node, (child) => (read = this.carried(child)) !== null);
    return read;
  }

  /** The read this promise waits for. */
  #promised(input: Node): ESTree.CallExpression | null {
    const node = unwrapExpression(input);
    if (node.type === "ArrayExpression") return this.#promisedByAny(node.elements);
    if (node.type === "ConditionalExpression") return this.#promisedByAny([node.consequent, node.alternate]);
    if (node.type === "LogicalExpression") return this.#promisedByAny([node.left, node.right]);
    if (node.type === "Identifier") return this.#pending.get(this.variable(node) as TsVariable) ?? this.carried(node);
    const fn = functionNode(node);
    if (fn !== null) return this.#promisedByFunction(fn);
    if (node.type !== "CallExpression") return this.carried(node);
    if (this.#isRead(node)) return node;
    const callee = unwrapExpression(node.callee);
    const called = this.functionOf(callee);
    if (called !== null) return this.#answers.get(called) ?? null;
    if (callee.type !== "MemberExpression") return null;
    const method = getPropertyName(callee) ?? "";
    const next = method === "then" ? this.functionOf(node.arguments[0]) : null;
    if (next !== null) return this.#promised(callee.object) === null ? null : this.#promised(next);
    if (PROMISE_METHODS.has(method)) return this.#promised(callee.object);
    const object = unwrapExpression(callee.object);
    const combines = object.type === "Identifier" && object.name === "Promise" || ARRAY_METHODS.has(method);
    return combines ? this.#promisedByAny(node.arguments) : this.carried(object);
  }

  #promisedByFunction(fn: FunctionNode): ESTree.CallExpression | null {
    if (fn.body === null || fn.body.type === "BlockStatement") return this.#answers.get(fn) ?? null;
    const known = this.#promises.get(fn);
    if (known !== undefined || this.#askedInPass.has(fn)) return known ?? null;
    this.#askedInPass.add(fn);
    const read = this.#promised(fn.body);
    if (read !== null) this.#promises.set(fn, read);
    return read;
  }

  #promisedByAny(nodes: readonly (Node | null)[]): ESTree.CallExpression | null {
    for (const node of nodes) {
      const read = node === null ? null : this.#promised(node);
      if (read !== null) return read;
    }
    return null;
  }

  #isRead(call: ESTree.CallExpression): boolean {
    if (this.#counts !== null) return this.#counts(call);
    if (isFetchCall(call) || this.#isBoundFetchCall(call)) {
      return !(this.#ignoredFetches !== null && contains(this.#ignoredFetches, call) || isAnalyticsCall(call));
    }
    const callee = unwrapExpression(call.callee);
    const name = calledName(callee);
    if (name === null || !namedAsRead(call) || call.arguments.some((argument) => this.#holdsFile(argument))) return false;
    const origin = this.origin(callee);
    return origin !== null && !(origin === "" && name === "load") && !BROWSER_WORD.test(words(`${this.#source.getText(callee)} ${origin}`));
  }

  #isBoundFetchCall(call: ESTree.CallExpression): boolean {
    const callee = unwrapExpression(call.callee);
    if (callee.type !== "Identifier") return false;
    const variable = this.variable(callee);
    const def = variable?.defs[0]?.node;
    if (variable === null || def?.type !== "VariableDeclarator" || def.init === null || !stableValueBinding(variable)) return false;
    return this.#isGlobalFetchRef(def.init, new Set([variable])) && isGetRequest(call.arguments[1]);
  }

  #isGlobalFetchRef(input: Node, seen: Set<TsVariable>): boolean {
    const expr = unwrapExpression(input);
    if (expr.type === "CallExpression") {
      const callee = unwrapExpression(expr.callee);
      const [only, extra] = expr.arguments;
      if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "bind" || only === undefined || extra !== undefined) return false;
      const arg = unwrapExpression(only);
      return arg.type === "Identifier" && GLOBAL_RECEIVERS.has(arg.name) && this.#isUndeclaredGlobal(arg) && this.#isGlobalFetchRef(callee.object, seen);
    }
    if (expr.type === "Identifier") {
      if (expr.name === "fetch" && this.#isUndeclaredGlobal(expr)) return true;
      const variable = this.variable(expr);
      if (variable === null || seen.has(variable) || !stableValueBinding(variable)) return false;
      const def = variable.defs[0]?.node;
      if (def?.type !== "VariableDeclarator" || def.init === null) return false;
      seen.add(variable);
      return this.#isGlobalFetchRef(def.init, seen);
    }
    if (expr.type !== "MemberExpression") return false;
    const obj = unwrapExpression(expr.object);
    return obj.type === "Identifier" && GLOBAL_RECEIVERS.has(obj.name) && this.#isUndeclaredGlobal(obj) && getPropertyName(expr) === "fetch";
  }

  #isUndeclaredGlobal(node: Node): boolean {
    return (this.variable(node)?.defs.length ?? 0) === 0;
  }

  origin(callee: Node): string | null {
    let root = unwrapExpression(callee);
    while (root.type === "MemberExpression") root = unwrapExpression(root.object);
    const variable = root.type === "Identifier" ? this.variable(root) : null;
    const definition = variable?.defs[0];
    if (definition === undefined) return null;
    if (definition.type === "Parameter") return definition.node === this.#component ? "" : null;
    if (definition.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.init !== null && definition.node.range[1] < callee.range[0]) {
      const init = unwrapExpression(definition.node.init);
      return init.type === "Identifier" || init.type === "MemberExpression" ? this.origin(init) : null;
    }
    const declaration = definition.type === "ImportBinding" ? parentOf(definition.node) : null;
    return declaration?.type === "ImportDeclaration" && PROJECT_MODULE.test(declaration.source.value) ? declaration.source.value : null;
  }

  #holdsFile(node: Node): boolean {
    const name = calledName(node);
    if (name === null) return forEachOwnAstChild(node, (child) => this.#holdsFile(child), (key) => key !== "key");
    if (FILE_NAME.test(name)) return true;
    const object = node.type === "MemberExpression" ? unwrapExpression(node.object) : null;
    const variable = this.variable(object ?? node);
    const definition = variable?.defs[0]?.node;
    if (variable === null || definition === undefined) return false;
    if (definition.type === "VariableDeclarator") return object === null && FILE_TYPE.test(this.#source.getText(definition));
    const owner = functionNode(definition);
    const parameter = owner?.params.find((candidate) => variable.identifiers.some((identifier) => contains(candidate, identifier)));
    if (owner === null || parameter === undefined) return false;
    const call = isArrayCallback(owner) ? parentOf(owner) : null;
    if (call?.type === "CallExpression" && call.callee.type === "MemberExpression" && this.#holdsFile(call.callee.object)) return true;
    const typed = this.#source.getText(parameter);
    const declared = this.#source.ast.body.map((statement) => this.#source.getText(statement)).filter((text) => {
      const type = /^(?:export )?(?:interface|type) (\w+)/u.exec(text)?.[1];
      return type !== undefined && new RegExp(`\\b${type}\\b`, "u").test(typed);
    });
    return [typed, ...declared].some((text) => FILE_TYPE.test(new RegExp(`\\b${name.replaceAll(/[$()*+./?[\\\]^{|}]/gu, String.raw`\$&`)}\\??:[^;,}]*`, "u").exec(text)?.[0] ?? ""));
  }

  isSetter(input: Node | undefined): boolean {
    const node = input === undefined ? null : unwrapExpression(input);
    const variable = node?.type === "Identifier" ? this.variable(node) : null;
    return variable !== null && ["useState", "useReducer"].some((hook) => hookTupleElement(this.#source, variable, hook, 1));
  }

  functionOf(input: Node | undefined): FunctionNode | null {
    if (input === undefined) return null;
    const node = unwrapExpression(input);
    if (node.type === "CallExpression") {
      return ["useCallback", "useEffectEvent"].some((hook) => reactHook(this.#source, node.callee, hook)) || this.#delays(node.callee) ? this.#wrappedFunction(node.arguments[0]) : null;
    }
    if (node.type !== "Identifier") return functionNode(node);
    const variable = this.variable(node);
    const definition = variable?.defs[0]?.node;
    if (variable === null || definition === undefined || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
    if (definition.type === "FunctionDeclaration") return variable.defs[0]?.type === "Parameter" ? null : definition;
    if (definition.type !== "VariableDeclarator" || definition.id.type !== "Identifier" || definition.init === null) return null;
    const init = unwrapExpression(definition.init);
    return init.type === "Identifier" ? null : this.functionOf(init);
  }

  #wrappedFunction(input: Node | undefined): FunctionNode | null {
    const variable = input === undefined ? null : this.variable(input);
    if (variable === null) return this.functionOf(input);
    if (this.#unwrapping.has(variable)) return null;
    this.#unwrapping.add(variable);
    const fn = this.functionOf(input);
    this.#unwrapping.delete(variable);
    return fn;
  }

  variable(node: Node): TsVariable | null {
    return node.type === "Identifier" ? findVariable(this.#source.getScope(node), node.name) : null;
  }
}

export function functionNode(node: Node): FunctionNode | null {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration" ? node : null;
}

/** Whether a call reads by its name and its options, wherever the function comes from. */
export function namedAsRead(call: ESTree.CallExpression): boolean {
  const name = words(calledName(unwrapExpression(call.callee)) ?? "");
  return READ_WORD.test(name) && !WRITE_WORD.test(name) && call.arguments.every(isGetRequest);
}

export function readName(call: ESTree.CallExpression): string {
  return isFetchCall(call) ? "fetch" : calledName(unwrapExpression(call.callee)) ?? "";
}

type FileContext = Pick<Context, "cwd" | "filename" | "sourceCode">;

/** Whether this file is neither a test, a story nor generated. */
export function isProductCode(context: FileContext): boolean {
  const file = { filename: context.filename, cwd: context.cwd };
  return !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, context.sourceCode.text);
}

/** Whether this file is product code of a package that can load data with a query. */
export function canUseQuery(context: FileContext): boolean {
  return isProductCode(context) && declaresPackage(context.filename, QUERY_PACKAGES);
}

export function calledName(callee: Node): string | null {
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

export function isArrayCallback(fn: FunctionNode): boolean {
  const call = parentOf(fn);
  return call?.type === "CallExpression" && ARRAY_METHODS.has(calledName(unwrapExpression(call.callee)) ?? "");
}

export function words(text: string): string {
  return text.replaceAll(/([a-z\d])(?=[A-Z])|_/gu, "$1 ").toLowerCase();
}

export function some(node: Node, matches: (node: Node) => boolean): boolean {
  return matches(node) || forEachOwnAstChild(node, (child) => some(child, matches));
}

/** Like `some`, without the names of properties, which can look like variables. */
export function someValue(node: Node, matches: (node: Node) => boolean): boolean {
  return matches(node) || forEachValue(node, (child) => someValue(child, matches));
}

export function forEachValue(node: Node, visit: (child: Node) => boolean | void): boolean {
  if (node.type === "MemberExpression" && !node.computed) return visit(node.object) === true;
  if (node.type === "Property" && !node.computed) return visit(node.value) === true;
  return forEachOwnAstChild(node, visit);
}
