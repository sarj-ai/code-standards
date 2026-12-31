/**
 * @fileoverview no-stale-effect-answer — an effect that asks again for each new value must drop the answer for the old one.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, isWrittenOrDeleted, outerExpression, parentOf, rootIdentifier, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import {
  calledName, canUseQuery, forEachValue, type FunctionNode, functionNode, isProductCode, PROMISE_METHODS, readName, ServerReadTrace, some, someValue, type StoredRead, words,
} from "./_server-reads.js";
import { isGetRequest } from "./no-client-side-data-fetching.js";
import { queryableRead } from "./no-server-data-in-effect.js";

const NAME = "no-stale-effect-answer";
const EFFECTS = ["useEffect", "useLayoutEffect"] as const;
const SIGNAL_NAME = /^(?!AbortSignal$).*(?:abort|signal)/iu;
const ACTION_PATH = /\bactions?\b/u;
const WRITE_NAME = /^(?:on |handle )?(?:add|apply|archive|cancel|create|delete|disable|enable|insert|mark|patch|publish|put|remove|rename|reset|save|send \w+|set|submit|sync|toggle|update|upload|upsert|write)\b/u;
const QUERY_WORD = /\b(?:advice|answer|filter|find|graphql|insight|list|lookup|preview|query|report|search|suggest|summary)s?\b/u;
const ADDING_METHOD = /^(?:add|append|push|set)$/u;

type Use = ESTree.CallExpression | ESTree.JSXOpeningElement;
const USES = new WeakMap<Node, readonly Use[]>();

interface StaleAnswer extends StoredRead {
  readonly key: string;
  readonly messageId: "dropOldAnswer" | "dropOldFailure" | "numberRequests" | "rememberKey";
}

/** One effect that runs again when a value changes. Its keys are the names of the states, search parameters and props that this file changes. */
class KeyedEffect {
  readonly #source: SourceCode;
  readonly #effect: ESTree.CallExpression;
  readonly #start: FunctionNode | null;
  readonly #component: FunctionNode;
  readonly #trace: ServerReadTrace;
  readonly #reruns: ReadonlySet<string>;
  readonly #known = new Map<TsVariable, ReadonlySet<string>>();
  #knownSites = 0;

  constructor(source: SourceCode, effect: ESTree.CallExpression, component: FunctionNode) {
    this.#source = source;
    this.#effect = effect;
    this.#component = component;
    this.#trace = new ServerReadTrace(source, component, null, (call) => this.#keyOf(call) !== null);
    this.#start = this.#trace.functionOf(effect.arguments[0]);
    this.#reruns = effect.arguments[1] === undefined ? new Set() : this.#keys(effect.arguments[1]);
  }

  /** The first stored answer that can be old. A setter that an earlier effect was reported for needs only one repair. */
  staleAnswer(reported: WeakSet<Node>): StaleAnswer | null {
    if (this.#start === null || this.#reruns.size === 0) return null;
    const answers = this.#trace.follow([this.#start]);
    if (this.#sendsOneAtATime(this.#start)) return null;
    for (const stored of answers) {
      const key = this.#keyOf(stored.read);
      if (key === null || reported.has(stored.setter) || this.#isServerAction(stored.read) || this.#isWrite(stored.read) || this.#keepsKey(stored.setter)) continue;
      if (!this.#aborts(stored.read) && !this.#isGuarded(stored)) return { ...stored, key, messageId: this.#repair(stored.setter) };
      if (this.#storesOldFailure(stored.read)) return { ...stored, key, messageId: "dropOldFailure" };
    }
    return null;
  }

  /** Whether the call is imported from a module of Server Actions, which Next.js runs one after the other. */
  #isServerAction(read: ESTree.CallExpression): boolean {
    const declaration = this.#trace.variable(rootIdentifier(read.callee) ?? read.callee)?.defs[0]?.parent;
    return declaration?.type === "ImportDeclaration" && ACTION_PATH.test(words(declaration.source.value));
  }

  /** Whether the call writes by its name or its method. A POST to a path that names a query reads. */
  #isWrite(read: ESTree.CallExpression): boolean {
    const [first] = read.arguments;
    return WRITE_NAME.test(words(readName(read))) || (readName(read) === "post" || !read.arguments.every(isGetRequest)) && !(first !== undefined && QUERY_WORD.test(words(this.#source.getText(first))));
  }

  /** A flag of the effect doesn't reach a loader outside it. With an interval, each tick would also make the number of the request before it old. */
  #repair(setter: Node): StaleAnswer["messageId"] {
    const isPolled = some(this.#effect, (node) => node.type === "CallExpression" && calledName(unwrapExpression(node.callee)) === "setInterval");
    if (isPolled && !contains(this.#effect, setter)) return "rememberKey";
    return !isPolled && this.#isStartedElsewhere(setter) ? "numberRequests" : "dropOldAnswer";
  }

  /** Whether a function that leads to this setter is also used outside the effect. */
  #isStartedElsewhere(setter: Node): boolean {
    const storing = enclosingFunction(setter);
    return storing !== null && [...this.#trace.reach(this.#start === null ? [] : [this.#start])].some((fn) => {
      const name = nameOf(fn);
      return name !== null && name !== nameOf(this.#component) && this.#trace.reach([fn]).has(storing) && this.#trace.variable(name)?.references.some((reference) =>
        !reference.isWrite() && parentOf(reference.identifier)?.type !== "ArrayExpression" && !this.#isRun(reference.identifier)) === true;
    });
  }

  /** The key that this call sends, or null when it sends none or only passes on what another call sends. */
  #keyOf(call: ESTree.CallExpression): string | null {
    const callee = unwrapExpression(call.callee);
    const passesOn = this.#trace.functionOf(callee) !== null || callee.type === "MemberExpression" && calledName(callee.object) === "Promise";
    return passesOn ? null : [...this.#keysOfAll(call.arguments)].find((key) => this.#reruns.has(key)) ?? null;
  }

  #sendsKey(node: Node): boolean {
    return !this.#keys(node).isDisjointFrom(this.#reruns);
  }

  /** The changing values that this value is built from. */
  #keys(node: Node): ReadonlySet<string> {
    const variable = this.#trace.variable(node);
    if (variable === null) return this.#keysOfAll(partsOf(node));
    if (this.#knownSites !== this.#trace.siteCount) this.#known.clear();
    this.#knownSites = this.#trace.siteCount;
    const known = this.#known.get(variable);
    if (known !== undefined) return known;
    this.#known.set(variable, new Set());
    const keys = this.#resolveKeys(variable);
    this.#known.set(variable, keys);
    return keys;
  }

  #keysOfAll(nodes: readonly Node[]): ReadonlySet<string> {
    return new Set(nodes.flatMap((node) => [...this.#keys(node)]));
  }

  #resolveKeys(variable: TsVariable): ReadonlySet<string> {
    const definition = variable.defs[0];
    if (definition?.type === "Parameter") return this.#keysOfParameter(variable, definition.node as FunctionNode);
    const declarator = definition?.node;
    if (declarator?.type !== "VariableDeclarator" || declarator.init === null) return new Set();
    const init = unwrapExpression(declarator.init);
    const own = new Set([variable.name]);
    if (init.type === "CallExpression" && calledName(init.callee) === "useSearchParams") return own;
    if (init.type === "CallExpression" && ["useState", "useReducer"].some((name) => reactHook(this.#source, init.callee, name))) return this.#isSetLater(variable, declarator.id) ? own : new Set();
    return this.#keysOfAll([init, ...addedValues(variable)]);
  }

  /** Whether something other than this effect, or an effect that runs once, sets the state. */
  #isSetLater(state: TsVariable, tuple: Node): boolean {
    const [value, setter] = tuple.type === "ArrayPattern" ? tuple.elements : [];
    return value === state.identifiers[0] && setter?.type === "Identifier" && this.#trace.variable(setter)?.references.some(({ identifier }) => {
      if (identifier === setter || parentOf(identifier)?.type === "ArrayExpression") return false;
      let node: Node | null = identifier;
      while (node !== null && !this.#runsOnce(node)) node = parentOf(node);
      return node === null && !this.#isRun(identifier);
    }) === true;
  }

  #runsOnce(node: Node): boolean {
    const dependencies = node.type === "CallExpression" && EFFECTS.some((hook) => reactHook(this.#source, node.callee, hook)) ? node.arguments[1] : null;
    return dependencies?.type === "ArrayExpression" && dependencies.elements.length === 0;
  }

  /** Whether this effect runs the function around the node. */
  #isRun(inner: Node): boolean {
    const reached = this.#trace.reach(this.#start === null ? [] : [this.#start]);
    let fn = enclosingFunction(inner);
    while (fn !== null && !reached.has(fn)) fn = enclosingFunction(fn);
    return fn !== null;
  }

  /** What the effect passes to its own functions, or what this file passes to a component without a `key` or to a hook. */
  #keysOfParameter(variable: TsVariable, fn: FunctionNode): ReadonlySet<string> {
    const index = fn.params.findIndex((parameter) => holds(parameter, variable));
    const sites = this.#trace.sites(fn);
    if (sites.length > 0) return this.#keysOfAll(sites.flatMap((site) => this.#trace.functionOf(site.callee) === fn ? site.arguments[index] ?? [] : []));
    const pattern = fn.params[index];
    const property = pattern?.type === "ObjectPattern" ? pattern.properties.find((item) => holds(item, variable)) : undefined;
    const prop = property?.type === "Property" ? getPropertyName(property) : null;
    const name = nameOf(fn)?.name ?? null;
    const isGiven = name !== null && usesOf(this.#source).some((use) => {
      const given = use.type === "CallExpression" ? calledName(use.callee) === name ? use.arguments[index] : undefined : givenProp(use, name, prop);
      const keys = given === undefined ? new Set() : this.#keys(given);
      return keys.size > 0 && !wrapperKeys(use).some((key) => !this.#keys(key).isDisjointFrom(keys));
    });
    return isGiven ? new Set([variable.name]) : new Set();
  }

  /** Whether the effect returns at a ref that is set for good, or at a state that it sets to true while it waits. */
  #sendsOneAtATime(start: FunctionNode): boolean {
    return start.body?.type === "BlockStatement" && start.body.body.some((statement) => statement.type === "IfStatement" && unconditionallyTerminates(statement.consequent) && someValue(statement.test, (node) => {
      if (node.type === "MemberExpression") return this.#refFlags(node)?.size === 1 && this.#refFlags(node)?.has(null) === false;
      const declarator = this.#trace.variable(node)?.defs[0]?.node;
      const setter = declarator?.type === "VariableDeclarator" && declarator.id.type === "ArrayPattern" ? declarator.id.elements[1] : null;
      return setter?.type === "Identifier" && this.#trace.variable(setter)?.references.some(({ identifier }) =>
        this.#isRun(identifier) && storedValues(identifier).some((value) => value.type === "Literal" && value.value === true)) === true;
    }));
  }

  /** What is assigned to a `useRef` of this file: true, false, or null for anything else. The result is null when the object isn't one. */
  #refFlags(node: ESTree.MemberExpression): ReadonlySet<boolean | null> | null {
    const variable = this.#trace.variable(unwrapExpression(node.object));
    const init = this.#initOf(node.object);
    return variable !== null && init?.type === "CallExpression" && reactHook(this.#source, init.callee, "useRef") ? new Set(memberWrites(variable).map(assignedFlag)) : null;
  }

  /** The value that a variable is declared with. */
  #initOf(node: Node): Node | null {
    const declarator = this.#trace.variable(unwrapExpression(node))?.defs[0]?.node;
    return declarator?.type === "VariableDeclarator" ? declarator.init : null;
  }

  /** Whether the call takes a signal and something aborts it. */
  #aborts(read: ESTree.CallExpression): boolean {
    return read.arguments.some((argument) => [argument, this.#initOf(argument) ?? argument].some((value) => someValue(value, (node) => SIGNAL_NAME.test(calledName(node) ?? "")))) &&
      some(this.#component, (node) => node.type === "CallExpression" && calledName(unwrapExpression(node.callee)) === "abort");
  }

  /** Whether the answer is stored with its key or added to other entries, or the component compares it, or a state stored beside it, with the key. */
  #keepsKey(setter: Node): boolean {
    const storing = enclosingFunction(setter);
    return storedValues(setter).some((value) => this.#mentionsKey(value) || this.#addsToPrevious(value) || this.#holdsRunValue(value)) || this.#comparesKey(setter) || storing !== null && some(storing, (node) =>
      node.type === "CallExpression" && this.#trace.isSetter(node.callee) && node.arguments.some((value) => this.#mentionsKey(value)) && this.#comparesKey(unwrapExpression(node.callee)));
  }

  /** Whether an updater adds the answer to what is stored, such as the next page. */
  #addsToPrevious(updater: Node): boolean {
    const [previous] = functionNode(updater)?.params ?? [];
    return previous !== undefined && this.#trace.variable(previous)?.references.some(({ identifier }) => {
      let node: Node = identifier;
      while (parentOf(node)?.type === "MemberExpression") node = parentOf(node) ?? node;
      const user = parentOf(node);
      return user?.type === "CallExpression" || user?.type === "NewExpression" || user?.type === "SpreadElement" && parentOf(user)?.type === "ArrayExpression";
    }) === true;
  }

  /** Whether an object holds a value beside the answer that a function of the effect made, such as a request number. */
  #holdsRunValue(value: Node): boolean {
    return value.type === "ObjectExpression" && value.properties.some((property) => {
      const made = property.type === "Property" ? unwrapExpression(property.value) : null;
      const init = made === null ? null : this.#initOf(made);
      return made !== null && init !== null && init.type !== "Literal" && calledName(init.type === "CallExpression" ? init.callee : init) !== "now" && this.#trace.carried(made) === null && this.#isChangedByRun(made);
    });
  }

  /** Whether the component combines the state of this setter with the key. */
  #comparesKey(setter: Node): boolean {
    const declarator = this.#trace.variable(setter)?.defs[0]?.node;
    const state = declarator?.type === "VariableDeclarator" && declarator.id.type === "ArrayPattern" ? declarator.id.elements[0] : null;
    return state?.type === "Identifier" && this.#trace.variable(state)?.references.some(({ identifier }) => {
        let node: Node = identifier;
        let parent = parentOf(node);
        for (; parent?.type === "MemberExpression" && !parent.computed || parent?.type === "ChainExpression"; parent = parentOf(node)) node = parent;
        return (parent?.type === "BinaryExpression" || parent?.type === "MemberExpression") && forEachValue(parent, (side) => side !== node && this.#sendsKey(side));
      }) === true;
  }

  #mentionsKey(node: Node): boolean {
    if (node.type === "AwaitExpression") return false;
    if (node.type === "Identifier") {
      if (this.#trace.functionOf(node) !== null) return false;
      const init = this.#initOf(node);
      return this.#trace.carried(node) === null ? this.#sendsKey(node) : init !== null && this.#mentionsKey(init);
    }
    const spreads = node.type === "ObjectExpression" ? node.properties.flatMap((property) => property.type === "SpreadElement" ? [this.#trace.carried(property.argument) !== null] : []) : [];
    return new Set(spreads).size === 2 || forEachValue(node, (child) => this.#mentionsKey(child));
  }

  /** Whether a failure of an old call reaches state without a check. An abort is such a failure. */
  #storesOldFailure(read: ESTree.CallExpression): boolean {
    return this.#failureHandlers(read, new Set()).some((handler) => some(handler, (node) => {
      if (node.type !== "CallExpression" || !this.#trace.isSetter(node.callee)) return false;
      const fn = enclosingFunction(node);
      const isEnd = node.arguments.some((value) => value.type === "Literal" && value.value === false);
      return fn !== null && !isEnd && !this.#keepsKey(unwrapExpression(node.callee)) && !this.#isCheckedHere(node, fn);
    }));
  }

  /** The nearest handlers that a failure of this node reaches. */
  #failureHandlers(inner: Node, seen: Set<Node>): readonly Node[] {
    let node = inner;
    for (let parent = parentOf(node); parent !== null && functionNode(node) === null; node = parent, parent = parentOf(node)) {
      if (parent.type === "TryStatement" && parent.block === node && parent.handler !== null) return [parent.handler.body];
      if (parent.type === "CallExpression" && parent.callee === node && calledName(node) === "catch") return parent.arguments;
    }
    const fn = functionNode(node);
    return fn === null || seen.has(fn) ? [] : this.#trace.sites(fn).flatMap((site) => this.#failureHandlers(site, seen.add(fn)));
  }

  #isGuarded({ read, setter }: StoredRead): boolean {
    const reader = enclosingFunction(read);
    const values = storedValues(setter);
    const isReaderGuarded = (enclosingFunction(setter) !== reader || values.length === 0) && reader?.body != null && this.#checksAfter(reader.body, read.range[1]);
    return isReaderGuarded || this.#hasGate(enclosingFunction(setter)) || values.some((value) => this.#checksAfter(value, 0) || this.#isReachedGuarded(value, new Set()));
  }

  /** Whether the function gives the answer and a value that the next run changes to one call, which can then drop an old answer. */
  #hasGate(fn: FunctionNode | null): boolean {
    return fn !== null && some(fn, (node) => node.type === "CallExpression" && node.arguments.some((argument) => this.#trace.carried(argument) !== null) &&
      node.arguments.some((argument) => argument.type === "MemberExpression" && this.#isLiveMember(argument)));
  }

  /** Whether a check stands between the last await and this node, here or in the functions that call this one. */
  #isReachedGuarded(node: Node, seen: ReadonlySet<Node>): boolean {
    const fn = enclosingFunction(node);
    if (fn === null || seen.has(fn)) return fn !== null;
    if (this.#isCheckedHere(node, fn)) return true;
    const sites = lastAwait(fn, node) > 0 ? [] : this.#trace.sites(fn);
    return sites.length > 0 && sites.every((site) => !isPromiseStep(site) && this.#isReachedGuarded(site, new Set([...seen, fn])));
  }

  #isCheckedHere(node: Node, fn: FunctionNode): boolean {
    const awaited = lastAwait(fn, node);
    return testsBefore(node, fn).some((test) => test.range[0] >= awaited && this.#checks(test));
  }

  #checksAfter(node: Node, after: number): boolean {
    return someValue(node, (part) => testsOf(part).some((test) => test.range[0] >= after && this.#checks(test)));
  }

  /** Whether a condition reads something that the next run of the effect changes. When in doubt, it does. */
  #checks(test: Node, seen = new Set<Node>()): boolean {
    const node = unwrapExpression(test);
    if (node.type === "AwaitExpression" || this.#trace.variable(node) !== null && this.#trace.carried(node) !== null) return false;
    if (node.type === "Identifier") return this.#isChangedByRun(node);
    if (node.type === "MemberExpression") return this.#isLiveMember(node) || this.#checks(node.object, seen);
    if (node.type !== "CallExpression") return forEachValue(node, (child) => this.#checks(child, seen));
    const callee = unwrapExpression(node.callee);
    const fn = this.#trace.functionOf(callee);
    if (fn !== null) return !seen.has(fn) && fn.body !== null && this.#checks(fn.body, seen.add(fn));
    const root = rootIdentifier(callee) ?? callee;
    const isUnknown = (this.#trace.variable(root)?.defs.length ?? 0) > 0 && this.#keys(root).size === 0;
    const testsAnswer = this.#trace.carried(root) !== null || node.arguments.length > 0 && node.arguments.every((argument) => this.#trace.carried(argument) !== null);
    return isUnknown && !testsAnswer || callee.type === "MemberExpression" && this.#checks(callee.object, seen) || node.arguments.some((argument) => this.#checks(argument, seen));
  }

  /** Whether a function inside the component declares or writes this variable. */
  #isChangedByRun(node: Node): boolean {
    const variable = this.#trace.variable(node);
    const [name] = variable?.identifiers ?? [];
    if (variable === null || name === undefined) return false;
    const owner = enclosingFunction(name);
    return owner !== null && owner !== this.#component && contains(this.#component, owner) || variable.references.some((reference) => reference.isWrite() && enclosingFunction(reference.identifier) !== owner);
  }

  /** Whether the next run changes this member. A flag that is set back to true, or only cleared on unmount, tells nothing about the run. */
  #isLiveMember(node: ESTree.MemberExpression): boolean {
    const name = getPropertyName(node);
    const variable = this.#trace.variable(unwrapExpression(node.object));
    if (name === "aborted" || variable === null) return name === "aborted";
    if (this.#trace.carried(node.object) !== null) return false;
    const flags = this.#refFlags(node);
    if (flags === null) return name === "current" || memberWrites(variable).length > 0;
    return flags.has(null) || flags.size === 1 && memberWrites(variable).some((write) => contains(this.#effect, write));
  }
}

function memberWrites(variable: TsVariable): readonly ESTree.MemberExpression[] {
  return variable.references.flatMap(({ identifier }) => {
    const object = outerExpression(identifier);
    const written = parentOf(object);
    return written?.type === "MemberExpression" && written.object === object && isWrittenOrDeleted(written) ? [written] : [];
  });
}

/** The `true` or `false` that is assigned to this member. */
function assignedFlag(written: Node): boolean | null {
  const assignment = parentOf(outerExpression(written));
  return assignment?.type === "AssignmentExpression" && assignment.right.type === "Literal" && typeof assignment.right.value === "boolean" ? assignment.right.value : null;
}

function nameOf(fn: FunctionNode): ESTree.BindingIdentifier | null {
  let owner: Node | null = fn;
  while (owner !== null && owner.type !== "VariableDeclarator" && owner.type !== "FunctionDeclaration") owner = parentOf(owner);
  return owner?.id?.type === "Identifier" ? owner.id : null;
}

/** The elements and calls of a file. */
function usesOf(source: SourceCode): readonly Use[] {
  const known = USES.get(source.ast);
  if (known !== undefined) return known;
  const uses: Use[] = [];
  some(source.ast, (node) => {
    if (node.type === "JSXOpeningElement" || node.type === "CallExpression") uses.push(node);
    return false;
  });
  USES.set(source.ast, uses);
  return uses;
}

function attributeOf(element: ESTree.JSXOpeningElement, name: string | null): Node | undefined {
  const attribute = element.attributes.find((item) => item.type === "JSXAttribute" && item.name.name === name);
  return attribute?.type === "JSXAttribute" && attribute.value?.type === "JSXExpressionContainer" && attribute.value.expression.type !== "Literal" ? attribute.value.expression : undefined;
}

/** What an element of this component passes as a prop. */
function givenProp(element: ESTree.JSXOpeningElement, component: string, prop: string | null): Node | undefined {
  return element.name.type === "JSXIdentifier" && element.name.name === component ? attributeOf(element, prop) : undefined;
}

/** The `key` values of this element and the ones around it. A new value mounts a new component. */
function wrapperKeys(use: Use): readonly Node[] {
  const keys: Node[] = [];
  for (let node: Node | null = use; node !== null; node = parentOf(node)) {
    const key = node.type === "JSXElement" ? attributeOf(node.openingElement, "key") : undefined;
    if (key !== undefined) keys.push(key);
  }
  return keys;
}

function holds(pattern: Node, variable: TsVariable): boolean {
  return variable.identifiers.some((name) => contains(pattern, name));
}

function partsOf(node: Node): readonly Node[] {
  const parts: Node[] = [];
  forEachValue(node, (part) => { parts.push(part); });
  return parts;
}

/** What is put into a list, a map or search parameters after they are made. */
function addedValues(variable: TsVariable): readonly Node[] {
  return variable.references.flatMap(({ identifier }) => {
    const method = parentOf(identifier);
    const call = method?.type === "MemberExpression" && ADDING_METHOD.test(getPropertyName(method) ?? "") ? parentOf(method) : null;
    return call?.type === "CallExpression" && call.callee === method ? call.arguments : [];
  });
}

/** The arguments of a call of this setter. */
function storedValues(setter: Node): readonly Node[] {
  const call = parentOf(outerExpression(setter));
  return call?.type === "CallExpression" && unwrapExpression(call.callee) === setter ? call.arguments : [];
}

function isPromiseStep(call: ESTree.CallExpression): boolean {
  return call.callee.type === "MemberExpression" && PROMISE_METHODS.has(getPropertyName(call.callee) ?? "");
}

/** Where the last await on the way to the end of this node ends, or 0 when there is none. A block that returns isn't on the way. */
function lastAwait(fn: FunctionNode, before: Node): number {
  let last = 0;
  const visit = (node: Node): void => {
    if (functionNode(node) !== null || node.range[0] >= before.range[1] || !contains(node, before) && unconditionallyTerminates(node)) return;
    if (node.type === "AwaitExpression") last = Math.max(last, node.range[1]);
    forEachValue(node, visit);
  };
  if (fn.body !== null) visit(fn.body);
  return last;
}

function testsOf(node: Node): readonly Node[] {
  if (node.type === "IfStatement" || node.type === "ConditionalExpression") return [node.test];
  return node.type === "LogicalExpression" ? [node.left] : [];
}

/** The conditions that must hold to get from the start of this function to the node. */
function testsBefore(inner: Node, fn: FunctionNode): readonly Node[] {
  const tests: Node[] = [];
  let node = inner;
  for (let parent = parentOf(node); parent !== null && node !== fn; node = parent, parent = parentOf(node)) {
    if (!testsOf(parent).includes(node)) tests.push(...testsOf(parent));
    for (const statement of parent.type === "BlockStatement" ? parent.body : []) {
      if (statement.range[0] >= node.range[0]) break;
      if (statement.type === "IfStatement" && [statement.consequent, statement.alternate].some((branch) => branch !== null && unconditionallyTerminates(branch))) tests.push(statement.test);
      if (statement.type === "ExpressionStatement" && statement.expression.type === "CallExpression" && calledName(statement.expression.callee) === "throwIfAborted") tests.push(statement.expression);
    }
  }
  return tests;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Drop the answer to a request that an effect sent for an older value before it reaches state.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      dropOldAnswer:
        "This effect calls `{{read}}` again when `{{key}}` changes. The older answer can arrive last and replace the newer one. Start the effect with `let current = true`, set it to false in the cleanup, and check it after the last await and in the catch, before you store anything.",
      numberRequests:
        "This effect calls `{{read}}` again when `{{key}}` changes, and other code starts the same function. The older answer can arrive last and replace the newer one. Count the requests in a ref, keep the number of this request before the await, and after the last await and in the catch store something only if the ref still holds that number.",
      rememberKey:
        "This effect calls `{{read}}` again when `{{key}}` changes, from an interval and a function outside the effect. The older answer can arrive last and replace the newer one. Keep the newest `{{key}}` in a ref, and after the last await and in the catch store something only if the ref still equals the `{{key}}` this request was sent with.",
      dropOldFailure:
        "This effect calls `{{read}}` again when `{{key}}` changes. The answer is protected, but the older request can fail last, and its `catch` then replaces the newer answer. Check the same flag, or `signal.aborted`, in the catch before you store anything.",
    },
  },
  createOnce(context) {
    const reported = new WeakSet<Node>();
    return {
      before() {
        const { text } = context.sourceCode;
        return /\buse(?:Layout)?Effect\b/u.test(text) && /\buse(?:State|Reducer)\b/u.test(text) && isProductCode(context);
      },
      CallExpression(node): void {
        const { sourceCode } = context;
        const component = EFFECTS.some((hook) => reactHook(sourceCode, node.callee, hook)) ? enclosingFunction(node) : null;
        const stale = component === null ? null : new KeyedEffect(sourceCode, node, component).staleAnswer(reported);
        if (stale === null || canUseQuery(context) && queryableRead(sourceCode, node) !== null) return;
        reported.add(stale.setter);
        context.report({ node: node.callee, messageId: stale.messageId, data: { read: readName(stale.read), key: stale.key } });
      },
    };
  },
});
