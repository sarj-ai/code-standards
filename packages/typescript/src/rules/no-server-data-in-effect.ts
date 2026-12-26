/**
 * @fileoverview no-server-data-in-effect — an effect that reads server data into state rebuilds a query by hand.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { hookTupleElement, transitionStarter } from "../utils/react-transition.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isAnalyticsCall, isFetchCall, isGetRequest } from "./no-client-side-data-fetching.js";
import { inspectFunction } from "./no-manual-async-state-triplet.js";

const NAME = "no-server-data-in-effect";
const QUERY_PACKAGES: ReadonlySet<string> = new Set(["@tanstack/react-query", "swr"]);
const READ_WORD = /^(?:on )?(?:fetch|find|get|list|load|query|read|search)\b|\bfetch$/u;
const WRITE_WORD = /^(?:on )?[a-z]+ (?:and|or)\b|\bor (?:create|insert)\b/u;
const PROJECT_MODULE = /^(?:\.|@\/|~|#|src\/)/u;
const BROWSER_WORD = /\b(?:auth|session|token|(?:audio input|battery|buffer|camera|capacitor|chrome|clipboard|component|cookie|db|device|dimension|dom|duration|element|extension|font|geolocation|idb|image|indexed|indexeddb|locale|microphone|mime|module|offline|permission|position|script|sentry|speaker|storage|stripe|wasm|worker)s?)\b/u;
const FILE_NAME = /(?:blob|buffer|canvas|element|files?)$/iu;
const FILE_TYPE = /\b(?:ArrayBuffer|AudioBuffer|Blob|DataView|File|FileList|ImageData|MediaStream|Uint8Array|HTML\w*Element)\b/u;
const PROMISE_METHODS: ReadonlySet<string> = new Set(["then", "catch", "finally"]);
const ARRAY_METHODS: ReadonlySet<string> = new Set(["filter", "find", "flatMap", "forEach", "map"]);

const MAX_PASSES = 20;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

/** Follows what the effect runs and returns the name of a read whose answer reaches a state setter. */
class EffectTrace {
  readonly #source: SourceCode;
  readonly #effect: ESTree.CallExpression;
  readonly #running = new Set<FunctionNode>();
  readonly #values = new Map<TsVariable, string>();
  readonly #pending = new Map<TsVariable, string>();
  readonly #answers = new Map<FunctionNode, string>();
  readonly #following = new Set<FunctionNode>();
  readonly #unwrapping = new Set<TsVariable>();
  #stored: string | null = null;

  constructor(source: SourceCode, effect: ESTree.CallExpression) {
    this.#source = source;
    this.#effect = effect;
  }

  storedRead(): string | null {
    const start = this.#functionOf(this.#effect.arguments[0]);
    if (start === null) return null;
    this.#running.add(start);
    const size = () => this.#running.size + this.#values.size + this.#pending.size + this.#answers.size;
    for (let known = -1, pass = 0; known !== size() && this.#stored === null && pass < MAX_PASSES; pass += 1) {
      known = size();
      for (const fn of this.#running) this.#run(fn);
    }
    return this.#stored;
  }

  #run(fn: FunctionNode): void {
    if (fn.body === null) return;
    if (fn.body.type !== "BlockStatement") this.#answer(fn, fn.body);
    this.#visit(fn.body);
  }

  #visit(node: Node): void {
    if (functionNode(node) !== null) return;
    if (node.type === "VariableDeclarator" && node.init !== null) {
      this.#store(this.#source.getDeclaredVariables(node) as TsVariable[], node.init);
    } else if (node.type === "AssignmentExpression") {
      const variable = this.#variable(node.left);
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
      const read = method === "then" ? this.#promised(callee.object) : this.#carried(callee.object);
      this.#start(first, [read]);
      if (method === "then") this.#start(call.arguments[1], []);
      if (method === "then" && this.#isSetter(first)) this.#stored ??= read;
    } else if (this.#isSetter(callee) && first !== undefined) {
      this.#stored ??= this.#carried(functionNode(unwrapExpression(first))?.body ?? first);
    } else if (transitionStarter(this.#source, callee) !== null || calledName(callee) === "setInterval") {
      this.#start(first, []);
    } else {
      this.#start(callee, call.arguments.map((argument) => this.#carried(argument)));
    }
  }

  #start(callee: Node | undefined, reads: readonly (string | null)[]): void {
    const fn = this.#functionOf(callee);
    if (fn === null) return;
    this.#running.add(fn);
    for (const variable of this.#source.getDeclaredVariables(fn) as TsVariable[]) {
      const read = reads[fn.params.findIndex((parameter) => variable.identifiers.some((name) => contains(parameter, name)))] ?? null;
      if (read !== null) this.#values.set(variable, read);
    }
  }

  #store(variables: readonly TsVariable[], value: Node): void {
    const read = this.#carried(value);
    const pending = read === null ? this.#promised(value) : null;
    for (const variable of variables) {
      if (read !== null) this.#values.set(variable, read);
      if (pending !== null) this.#pending.set(variable, pending);
    }
  }

  #answer(fn: FunctionNode, value: Node): void {
    const read = this.#carried(value) ?? this.#promised(value);
    if (read !== null && !this.#answers.has(fn)) this.#answers.set(fn, read);
  }

  /** The read whose answer is part of this value. */
  #carried(node: Node): string | null {
    if (node.type === "Identifier") {
      const variable = this.#variable(node);
      return variable === null ? null : this.#values.get(variable) ?? null;
    }
    const fn = functionNode(node);
    if (fn !== null) return fn.body !== null && isArrayCallback(fn) ? this.#carried(fn.body) : null;
    if (node.type === "MemberExpression" && !node.computed) return this.#carried(node.object);
    if (node.type === "Property" && !node.computed) return this.#carried(node.value);
    if (node.type === "AwaitExpression") return this.#promised(node.argument);
    let read: string | null = null;
    forEachOwnAstChild(node, (child) => (read = this.#carried(child)) !== null);
    return read;
  }

  /** The read this promise waits for. */
  #promised(input: Node): string | null {
    const node = unwrapExpression(input);
    if (node.type === "ArrayExpression") return this.#promisedByAny(node.elements);
    if (node.type === "ConditionalExpression") return this.#promisedByAny([node.consequent, node.alternate]);
    if (node.type === "LogicalExpression") return this.#promisedByAny([node.left, node.right]);
    if (node.type === "Identifier") return this.#pending.get(this.#variable(node) as TsVariable) ?? this.#carried(node);
    const fn = functionNode(node);
    if (fn !== null) return this.#promisedByFunction(fn);
    if (node.type !== "CallExpression") return this.#carried(node);
    const read = this.#readName(node);
    if (read !== null) return read;
    const callee = unwrapExpression(node.callee);
    const called = this.#functionOf(callee);
    if (called !== null) return this.#answers.get(called) ?? null;
    if (callee.type !== "MemberExpression") return null;
    const method = getPropertyName(callee) ?? "";
    const next = method === "then" ? this.#functionOf(node.arguments[0]) : null;
    if (next !== null) return this.#promised(callee.object) === null ? null : this.#promised(next);
    if (PROMISE_METHODS.has(method)) return this.#promised(callee.object);
    const object = unwrapExpression(callee.object);
    const combines = object.type === "Identifier" && object.name === "Promise" || ARRAY_METHODS.has(method);
    return combines ? this.#promisedByAny(node.arguments) : this.#carried(object);
  }

  #promisedByFunction(fn: FunctionNode): string | null {
    if (fn.body === null || fn.body.type === "BlockStatement") return this.#answers.get(fn) ?? null;
    if (this.#following.has(fn)) return null;
    this.#following.add(fn);
    const read = this.#promised(fn.body);
    this.#following.delete(fn);
    return read;
  }

  #promisedByAny(nodes: readonly (Node | null)[]): string | null {
    for (const node of nodes) {
      const read = node === null ? null : this.#promised(node);
      if (read !== null) return read;
    }
    return null;
  }

  #readName(call: ESTree.CallExpression): string | null {
    if (isFetchCall(call)) return contains(this.#effect, call) || isAnalyticsCall(call) ? null : "fetch";
    const callee = unwrapExpression(call.callee);
    const name = calledName(callee);
    if (name === null || !READ_WORD.test(words(name)) || WRITE_WORD.test(words(name)) || !call.arguments.every((argument) => isGetRequest(argument) && !this.#holdsFile(argument))) return null;
    const origin = this.#origin(callee);
    return origin === null || origin === "" && name === "load" || BROWSER_WORD.test(words(`${this.#source.getText(callee)} ${origin}`)) ? null : name;
  }

  /** Where a called function comes from: a module of the project, or a prop of the component. */
  #origin(callee: Node): string | null {
    let root = unwrapExpression(callee);
    while (root.type === "MemberExpression") root = unwrapExpression(root.object);
    const variable = root.type === "Identifier" ? this.#variable(root) : null;
    const definition = variable?.defs[0];
    if (definition === undefined) return null;
    if (definition.type === "Parameter") return definition.node === enclosingFunction(this.#effect) ? "" : null;
    if (definition.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.init !== null && definition.node.range[1] < callee.range[0]) {
      const init = unwrapExpression(definition.node.init);
      return init.type === "Identifier" || init.type === "MemberExpression" ? this.#origin(init) : null;
    }
    const declaration = definition.type === "ImportBinding" ? parentOf(definition.node) : null;
    return declaration?.type === "ImportDeclaration" && PROJECT_MODULE.test(declaration.source.value) ? declaration.source.value : null;
  }

  #holdsFile(node: Node): boolean {
    const name = calledName(node);
    if (name === null) return forEachOwnAstChild(node, (child) => this.#holdsFile(child), (key) => key !== "key");
    if (FILE_NAME.test(name)) return true;
    const object = node.type === "MemberExpression" ? unwrapExpression(node.object) : null;
    const variable = this.#variable(object ?? node);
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
    return [typed, ...declared].some((text) => FILE_TYPE.test(new RegExp(`\\b${name}\\??:[^;,}]*`, "u").exec(text)?.[0] ?? ""));
  }

  #isSetter(input: Node | undefined): boolean {
    const node = input === undefined ? null : unwrapExpression(input);
    const variable = node?.type === "Identifier" ? this.#variable(node) : null;
    return variable !== null && ["useState", "useReducer"].some((hook) => hookTupleElement(this.#source, variable, hook, 1));
  }

  #functionOf(input: Node | undefined): FunctionNode | null {
    if (input === undefined) return null;
    const node = unwrapExpression(input);
    if (node.type === "CallExpression") {
      return ["useCallback", "useEffectEvent"].some((hook) => reactHook(this.#source, node.callee, hook)) ? this.#wrappedFunction(node.arguments[0]) : null;
    }
    if (node.type !== "Identifier") return functionNode(node);
    const variable = this.#variable(node);
    const definition = variable?.defs[0]?.node;
    if (variable === null || definition === undefined || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
    if (definition.type === "FunctionDeclaration") return definition;
    if (definition.type !== "VariableDeclarator" || definition.id.type !== "Identifier" || definition.init === null) return null;
    const init = unwrapExpression(definition.init);
    return init.type === "Identifier" ? null : this.#functionOf(init);
  }

  #wrappedFunction(input: Node | undefined): FunctionNode | null {
    const variable = input === undefined ? null : this.#variable(input);
    if (variable === null) return this.#functionOf(input);
    if (this.#unwrapping.has(variable)) return null;
    this.#unwrapping.add(variable);
    const fn = this.#functionOf(input);
    this.#unwrapping.delete(variable);
    return fn;
  }

  #variable(node: Node): TsVariable | null {
    return node.type === "Identifier" ? findVariable(this.#source.getScope(node), node.name) : null;
  }
}

function functionNode(node: Node): FunctionNode | null {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration" ? node : null;
}

function calledName(callee: Node): string | null {
  if (callee.type === "Identifier") return callee.name;
  return callee.type === "MemberExpression" ? getPropertyName(callee) : null;
}

function isArrayCallback(fn: FunctionNode): boolean {
  const call = parentOf(fn);
  return call?.type === "CallExpression" && ARRAY_METHODS.has(calledName(unwrapExpression(call.callee)) ?? "");
}

function contains(outer: Node, inner: Node): boolean {
  return outer.range[0] <= inner.range[0] && inner.range[1] <= outer.range[1];
}

function words(text: string): string {
  return text.replaceAll(/([a-z\d])(?=[A-Z])|_/gu, "$1 ").toLowerCase();
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Load server data with a query or in the server component, not in an effect that puts it into state.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      useQuery:
        "This effect puts the answer of `{{read}}` into state. Use `useQuery`, which drops old answers, retries and caches, and pass its `signal` to the read if it takes one. Or load the data in the server component.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        return /\buse(?:Layout)?Effect\b/u.test(text) && /\buse(?:State|Reducer)\b/u.test(text) &&
          !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, text) && declaresPackage(context.filename, QUERY_PACKAGES);
      },
      CallExpression(node): void {
        const { sourceCode } = context;
        if (!["useEffect", "useLayoutEffect"].some((hook) => reactHook(sourceCode, node.callee, hook))) return;
        const read = new EffectTrace(sourceCode, node).storedRead();
        const owner = enclosingFunction(node);
        let triplet = false;
        if (read !== null && owner !== null) inspectFunction(owner, (target) => { triplet ||= target === node; });
        if (read !== null && !triplet) context.report({ node: node.callee, messageId: "useQuery", data: { read } });
      },
    };
  },
});
