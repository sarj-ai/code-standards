/**
 * @fileoverview no-server-data-in-handler — a handler that reads server data into state rebuilds a query by hand.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook, renderFunction } from "../utils/react-prop-bindings.js";
import { hookTupleElement, transitionStarter } from "../utils/react-transition.js";
import { enclosingFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import {
  calledName, canUseQuery, type FunctionNode, functionNode, isArrayCallback, namedAsRead, readName, type ServerReads, ServerReadTrace, type StoredRead, words,
} from "./_server-reads.js";
import { isFetchCall } from "./no-client-side-data-fetching.js";

const NAME = "no-server-data-in-handler";
const PROGRESS_WORD = /\b(?:busy|errors?|failed|failure|fetching|loading|pending|refreshing|searching)\b/u;
const FORM_WORD = /\b(?:draft|edited|editing|form)\b/u;
const WRITE_VERB = /^(?:on )?(?:add|apply|approve|archive|assign|cancel|change|clone|create|delete|disable|duplicate|edit|enable|insert|mutate|patch|post|publish|put|remove|rename|restore|run|save|send|set|start|stop|submit|update|upload)\b/u;
const REPORTING_WORD = /^(?:capture|debug|error|info|log|report|track|warn)\b/u;
const LOADING_HOOK = /^(?:use(?:Layout|Insertion)?Effect|use\w*(?:Mutation|Queries|Query)|useSWR\w*|\w*[qQ]ueryOptions)$/u;
const PROMISE_METHODS: ReadonlySet<string> = new Set(["then", "catch", "finally"]);

interface Load extends StoredRead {
  readonly isPageData: boolean;
  readonly isEdited: boolean;
}

/** The handlers of one component that load server data without a query. */
class Handlers {
  readonly #source: SourceCode;
  readonly #component: FunctionNode;
  readonly #trace: ServerReads;
  readonly #edited = new Map<TsVariable, boolean>();
  readonly #otherUses = new Map<FunctionNode, boolean>();
  readonly #progress = new Map<FunctionNode, boolean>();

  constructor(source: SourceCode, component: FunctionNode) {
    this.#source = source;
    this.#component = component;
    this.#trace = new ServerReadTrace(source, component, null);
  }

  storedReads(): ReadonlyMap<Node, StoredRead> {
    const found = new Map<Node, StoredRead>();
    const loaders = this.#loadersOfHooks();
    const starts = functionsIn(this.#component).flatMap((fn) => {
      const handler = waits(fn) ? this.#handlerOf(fn) : null;
      return handler === null || loaders.has(fn) || loaders.has(handler) ? [] : [{ fn, handler }];
    });
    const loads = this.#loads(starts.flatMap(({ fn, handler }) => [handler, fn]));
    if (loads.size === 0) return found;
    const checks = this.#checksBeforeWrite();
    for (const { fn, handler } of starts) {
      if (checks.has(handler)) continue;
      const reached = this.#trace.reach([handler, fn]);
      const bodies = [...reached];
      const own = bodies.flatMap((body) => loads.get(body) ?? []).filter(({ read }) => reached.has(enclosingFunction(read) ?? handler));
      const stored = own.find((load) => load.isPageData && !this.#returnsAnswer(handler, load));
      if (stored === undefined || own.some(({ isEdited }) => isEdited) || bodies.some((body) => remembered(this.#otherUses, body, (node) => this.#writes(node) || this.#usesAnswer(node)))) continue;
      if (bodies.some((body) => remembered(this.#progress, body, (node) => this.#tracksProgress(node)))) found.set(stored.setter, stored);
    }
    return found;
  }

  #loads(starts: readonly FunctionNode[]): ReadonlyMap<FunctionNode, readonly Load[]> {
    const loads = new Map<FunctionNode, Load[]>();
    for (const answer of this.#trace.follow(starts)) {
      const owner = enclosingFunction(answer.setter);
      const load = { ...answer, isPageData: this.#isPageData(answer), isEdited: this.#isEdited(answer) };
      if (owner === null) continue;
      const others = loads.get(owner);
      if (others === undefined) loads.set(owner, [load]);
      else others.push(load);
    }
    return loads;
  }

  /** Functions that an effect, a query or a mutation of the component runs, however indirectly. */
  #loadersOfHooks(): ReadonlySet<FunctionNode> {
    const loaders = new Set<FunctionNode>();
    const collect = (node: Node): void => {
      const fn = functionNode(node) ?? (node.type === "Identifier" ? this.#trace.functionOf(node) : null);
      if (fn !== null && loaders.has(fn)) return;
      if (fn !== null) loaders.add(fn);
      forEachValue(fn ?? node, collect);
    };
    some(this.#component, (node) => {
      if (node.type === "CallExpression" && LOADING_HOOK.test(calledName(unwrapExpression(node.callee)) ?? "")) node.arguments.forEach(collect);
      return false;
    });
    return loaders;
  }

  /** The outermost function around this one that runs on an event instead of while rendering. */
  #handlerOf(fn: FunctionNode): FunctionNode | null {
    let handler: FunctionNode | null = null;
    for (let current: FunctionNode | null = fn; current !== null && current !== this.#component; current = enclosingFunction(current)) {
      if (!isArrayCallback(current) && current.body !== null && renderFunction(current.body) === null) handler = current;
    }
    return handler;
  }

  /** Whether the answer lands in state of this component that starts without server data. */
  #isPageData({ setter }: StoredRead): boolean {
    const variable = this.#trace.variable(setter);
    const declarator = variable?.defs[0]?.node;
    return variable !== null && declarator?.type === "VariableDeclarator" && declarator.init !== null &&
      enclosingFunction(declarator) === this.#component && hookTupleElement(this.#source, variable, "useState", 1) &&
      !PROGRESS_WORD.test(words(setter.name)) && !someValue(declarator.init, (node) => node.type === "Identifier" && this.#trace.origin(node) === "");
  }

  /** Whether people edit the state: by its name, because the setter is given away, or because another call changes what is there. */
  #isEdited({ setter }: StoredRead): boolean {
    const variable = this.#trace.variable(setter);
    if (variable === null) return false;
    const edited = this.#edited.get(variable) ?? (FORM_WORD.test(words(setter.name)) ||
      variable.references.some(({ identifier }) => !isOwnUse(identifier) || this.#mergesState(identifier) || takesInput(identifier)));
    this.#edited.set(variable, edited);
    return edited;
  }

  /** Whether this call of a setter builds on what was there before, like the next page of a list. */
  #mergesState(setter: Node): boolean {
    const call = parentOf(outerExpression(setter));
    const value = call?.type === "CallExpression" && call.callee === setter ? call.arguments[0] : undefined;
    const declarator = this.#trace.variable(setter)?.defs[0]?.node;
    if (value === undefined || declarator?.type !== "VariableDeclarator" || declarator.id.type !== "ArrayPattern") return false;
    const updater = functionNode(unwrapExpression(value));
    const previous = [updater?.params[0], declarator.id.elements[0]].flatMap((name) => name?.type === "Identifier" ? [this.#trace.variable(name)] : []);
    const source = this.#trace.variable(value)?.defs[0]?.node;
    const stored = source?.type === "VariableDeclarator" && source.init !== null ? source.init : updater?.body ?? value;
    return someValue(stored, (node) =>
      node.type === "Identifier" && previous.includes(this.#trace.variable(node)) && !spreadIntoObject(node) ||
      node.type === "ArrayExpression" && this.#trace.carried(node) !== null && node.elements.some((element) => element?.type === "SpreadElement" && this.#trace.carried(element) === null));
  }

  /** Functions that another handler calls before it writes, like a check before a save. */
  #checksBeforeWrite(): ReadonlySet<FunctionNode> {
    const checks = new Set<FunctionNode>();
    const lastWrites = new Map<FunctionNode, number>();
    some(this.#component, (call) => {
      const called = call.type === "CallExpression" ? this.#trace.functionOf(call.callee) : null;
      const caller = called === null ? null : enclosingFunction(call);
      if (called === null || caller === null) return false;
      const lastWrite = lastWrites.get(caller) ?? this.#lastWrite(caller);
      lastWrites.set(caller, lastWrite);
      if (lastWrite > call.range[0]) checks.add(called);
      return false;
    });
    return checks;
  }

  #lastWrite(fn: FunctionNode): number {
    let last = 0;
    some(fn, (node) => {
      if (this.#writes(node)) last = Math.max(last, node.range[0]);
      return false;
    });
    return last;
  }

  #writes(node: Node): boolean {
    if (node.type === "NewExpression") return calledName(node.callee) === "Promise";
    if (node.type !== "CallExpression") return false;
    const callee = unwrapExpression(node.callee);
    const name = words(calledName(callee) ?? "");
    if (this.#trace.isSetter(callee) || this.#trace.functionOf(callee) !== null || REPORTING_WORD.test(name)) return false;
    if (WRITE_VERB.test(name) && (isFetchCall(node) || this.#trace.origin(callee) !== null || name.startsWith("mutate"))) return true;
    if (!isAwaited(node) || namedAsRead(node)) return false;
    return callee.type !== "MemberExpression" || !isPromiseStep(callee) && this.#trace.carried(callee.object) === null;
  }

  /** A caller can await the handler for the same answer, even when the selection hasn't changed. */
  #returnsAnswer(handler: FunctionNode, { setter }: StoredRead): boolean {
    const call = parentOf(outerExpression(setter));
    const stored = call?.type === "CallExpression" && unwrapExpression(call.callee) === setter ? call.arguments[0] : undefined;
    if (stored === undefined) return false;
    const binding = this.#answerBinding(stored);
    return binding !== null && stableValueBinding(binding) && some(handler, (node) =>
      node.type === "ReturnStatement" && node.argument !== null && enclosingFunction(node) === handler &&
      this.#answerBinding(node.argument) === binding) && this.#exposes(handler);
  }

  #answerBinding(input: Node): TsVariable | null {
    let value = unwrapExpression(input);
    while (value.type === "MemberExpression" && (!value.computed || value.property.type === "Literal")) value = unwrapExpression(value.object);
    return this.#trace.variable(value);
  }

  /** Only a returned handler has a result contract outside the component or hook. */
  #exposes(handler: FunctionNode): boolean {
    return some(this.#component, (node) => {
      if (node.type !== "ReturnStatement" || node.argument === null || enclosingFunction(node) !== this.#component) return false;
      const result = unwrapExpression(node.argument);
      if (result.type !== "ObjectExpression") return this.#trace.functionOf(result) === handler;
      return result.properties.some((property) => property.type === "Property" && property.kind === "init" && this.#trace.functionOf(property.value) === handler);
    });
  }

  /** Whether the answer also goes to a form, a player, the router, a message or the parent. */
  #usesAnswer(node: Node): boolean {
    if (node.type === "AssignmentExpression") return unwrapExpression(node.left).type === "MemberExpression" && this.#trace.carried(node.right) !== null;
    if (node.type !== "CallExpression" || !isDiscarded(node)) return false;
    const callee = unwrapExpression(node.callee);
    return !this.#trace.isSetter(callee) && this.#trace.functionOf(callee) === null && !REPORTING_WORD.test(words(calledName(callee) ?? "")) &&
      this.#comesFromOutside(callee) && node.arguments.some((argument) => this.#trace.carried(argument) !== null);
  }

  #comesFromOutside(callee: Node): boolean {
    let root = callee;
    while (root.type === "MemberExpression") root = unwrapExpression(root.object);
    const definition = this.#trace.variable(root)?.defs[0];
    if (definition === undefined || definition.type === "ImportBinding") return true;
    if (definition.type === "Parameter") return definition.node === this.#component;
    return definition.node.type === "VariableDeclarator" && enclosingFunction(definition.node) === this.#component;
  }

  /** Whether this keeps a loading or failed state, compares a request counter, or wraps the read in a transition. */
  #tracksProgress(node: Node): boolean {
    if (node.type === "BinaryExpression") return [node.left, node.right].some((side) => this.#isRequestCount(side));
    if (node.type !== "CallExpression") return false;
    const callee = unwrapExpression(node.callee);
    if (transitionStarter(this.#source, callee) === "hook") return true;
    return this.#trace.isSetter(callee) && (PROGRESS_WORD.test(words(calledName(callee) ?? "")) || node.arguments.some(namesProgress));
  }

  #isRequestCount(input: Node): boolean {
    const node = unwrapExpression(input);
    if (node.type !== "MemberExpression" || getPropertyName(node) !== "current") return false;
    const declarator = this.#trace.variable(unwrapExpression(node.object))?.defs[0]?.node;
    const init = declarator?.type === "VariableDeclarator" && declarator.init !== null ? unwrapExpression(declarator.init) : null;
    const first = init?.type === "CallExpression" && reactHook(this.#source, init.callee, "useRef") ? init.arguments[0] : undefined;
    return first?.type === "Literal" && typeof first.value === "number";
  }
}

function some(node: Node, matches: (node: Node) => boolean): boolean {
  return matches(node) || forEachOwnAstChild(node, (child) => some(child, matches));
}

/** Like `some`, without the names of properties, which can look like variables. */
function someValue(node: Node, matches: (node: Node) => boolean): boolean {
  return matches(node) || forEachValue(node, (child) => someValue(child, matches));
}

function forEachValue(node: Node, visit: (child: Node) => boolean | void): boolean {
  if (node.type === "MemberExpression" && !node.computed) return visit(node.object) === true;
  if (node.type === "Property" && !node.computed) return visit(node.value) === true;
  return forEachOwnAstChild(node, visit);
}

function remembered(known: Map<FunctionNode, boolean>, fn: FunctionNode, matches: (node: Node) => boolean): boolean {
  const result = known.get(fn) ?? some(fn, matches);
  known.set(fn, result);
  return result;
}

function functionsIn(component: FunctionNode): readonly FunctionNode[] {
  const functions: FunctionNode[] = [];
  some(component, (node) => {
    const fn = functionNode(node);
    if (fn !== null && fn !== component) functions.push(fn);
    return false;
  });
  return functions;
}

function waits(fn: FunctionNode): boolean {
  return some(fn, (node) => node.type === "AwaitExpression" || node.type === "MemberExpression" && getPropertyName(node) === "then");
}

function namesProgress(node: Node): boolean {
  if (node.type === "Literal") return typeof node.value === "string" && PROGRESS_WORD.test(node.value);
  if (node.type === "BinaryExpression") return false;
  if (node.type === "Property" && PROGRESS_WORD.test(words(getPropertyName(node) ?? ""))) return true;
  return forEachOwnAstChild(node, namesProgress);
}

/** Whether a setter is called, handed to `then` or listed as a dependency, instead of given to something that edits the state. */
function isOwnUse(identifier: Node): boolean {
  const parent = parentOf(outerExpression(identifier));
  return parent?.type === "ArrayPattern" || parent?.type === "ArrayExpression" ||
    parent?.type === "CallExpression" && (unwrapExpression(parent.callee) === identifier || calledName(unwrapExpression(parent.callee)) === "then");
}

/** Whether a setter stores what was typed or chosen in an input. */
function takesInput(setter: Node): boolean {
  const call = parentOf(outerExpression(setter));
  return call?.type === "CallExpression" && call.arguments.some((argument) => some(argument, (node) => node.type === "MemberExpression" && /^(?:currentTarget|target)$/u.test(getPropertyName(node) ?? "")));
}

function spreadIntoObject(identifier: Node): boolean {
  let node = outerExpression(identifier);
  for (let parent = parentOf(node); parent?.type === "MemberExpression" && parent.object === node; parent = parentOf(node)) node = outerExpression(parent);
  const spread = parentOf(node);
  return spread?.type === "SpreadElement" && parentOf(spread)?.type === "ObjectExpression";
}

function isPromiseStep(callee: ESTree.MemberExpression): boolean {
  const object = unwrapExpression(callee.object);
  return PROMISE_METHODS.has(getPropertyName(callee) ?? "") || object.type === "Identifier" && object.name === "Promise";
}

function isAwaited(call: ESTree.CallExpression): boolean {
  const node = outerExpression(call);
  const parent = parentOf(node);
  if (parent?.type === "AwaitExpression" || parent?.type === "UnaryExpression" && parent.operator === "void") return true;
  if (parent?.type === "MemberExpression") return parent.object === node && PROMISE_METHODS.has(getPropertyName(parent) ?? "");
  if (parent?.type === "ConditionalExpression" || parent?.type === "LogicalExpression") return isAwaitedValue(parent);
  const list = parent?.type === "ArrayExpression" ? parentOf(parent) : null;
  return list?.type === "CallExpression" && list.callee.type === "MemberExpression" && isPromiseStep(list.callee);
}

function isAwaitedValue(node: Node): boolean {
  const parent = parentOf(outerExpression(node));
  return parent?.type === "AwaitExpression" || (parent?.type === "ConditionalExpression" || parent?.type === "LogicalExpression") && isAwaitedValue(parent);
}

function isDiscarded(call: ESTree.CallExpression): boolean {
  let parent = parentOf(outerExpression(call));
  while (parent?.type === "AwaitExpression" || parent?.type === "UnaryExpression") parent = parentOf(outerExpression(parent));
  return parent?.type === "ExpressionStatement" || parent?.type === "ArrowFunctionExpression";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Let a handler store what was selected and load the server data for it with a query.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      useQuery:
        "This handler puts the answer of `{{read}}` into state and keeps its loading, error or request order by hand. Store only what was selected or opened, and load the rest with `useQuery`: put the selection into `queryKey` and `enabled`. If an old answer would be wrong, set `staleTime: 0` and `gcTime: 0`.",
    },
  },
  createOnce(context) {
    const seen = new Set<Node>();
    return {
      before() {
        seen.clear();
        const { text } = context.sourceCode;
        return text.includes("useState") && /\bawait\b|\bthen\b/u.test(text) && canUseQuery(context);
      },
      CallExpression(node): void {
        const component = enclosingFunction(node);
        if (component === null || seen.has(component) || !reactHook(context.sourceCode, node.callee, "useState")) return;
        seen.add(component);
        for (const { read, setter } of new Handlers(context.sourceCode, component).storedReads().values()) {
          context.report({ node: setter, messageId: "useQuery", data: { read: readName(read) } });
        }
      },
    };
  },
});
