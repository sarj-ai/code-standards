/** @fileoverview no-dropped-load-failure — a load that an effect starts must give its failure a state of its own. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, outerExpression, parentOf, rootIdentifier, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { failureReader } from "./_discarded-refusal.js";
import { calledName, functionNode, type FunctionNode, isProductCode, ServerReadTrace, some, someValue, type StoredRead, words } from "./_server-reads.js";

const NAME = "no-dropped-load-failure";
const FLAG = /\b(?:boot\w*|busy|done|fetch\w*|load\w*|pending|ready|refresh\w*)\b/u;
const LOOKS_EMPTY = "looks as if there were no data";
const REFUSED = " (throw if `!response.ok`, because a refused request doesn't reach the `catch` by itself)";
/** Code that reads the body of a request without a test of its status. */
const UNTESTED = /^(?!.*(?:\bok\b|\.status [!<=>])).*fetch\(.*\.json\(/isu;
/** Statements of a request helper that only build a request or keep a value. */
const FILLS = /^[^(]*=|^[\w.]+\.(?:abort|append|delete|push|set)\(/u;
const ASKS_AGAIN = /\b(?:interval|poll\w*|retry|sleep)\b|^set timeout$/u;
const EMPTY = /^(?:\[\]|\{\}|new (?:Map|Set)(?:<.*>)?\(\))$/su;
const EMPTINESS_PRESERVING = /^(?:filter|flat|flatMap|map|slice|sort|toReversed|toSorted)$/u;
/** In names, classes and keys of a text, and in a text, in English and in Arabic for "in the middle of" or "loading". */
const LOADING_NAME = /\b(?:fetching|loader|loading|pulse|shimmer|skeletons?|spin|spinner)\b/u;
const LOADING_TEXT = /^\s*(?:fetching\b|loading\b|(?:جار|جارٍ|جاري)\s|تحميل)/iu;

type Operator = ESTree.LogicalOperator;
type Condition = ESTree.ConditionalExpression | ESTree.IfStatement | ESTree.LogicalExpression;
type Span = Node["range"];

/** The variable is null for an `await` that is used in place. `better` is the code that stores the failure. */
interface Answer {
  readonly variable: TsVariable | null;
  readonly isStatus: boolean;
  readonly better: (name: string) => string;
}

interface Finding {
  readonly node: Node;
  readonly messageId: "droppedFailure" | "hiddenFailure";
  readonly data: Record<string, string>;
}

/** A call that stores a value in a state, and what the state starts with. `parts` are `a` and `[]` of `a ?? []` and of `(old) => a ?? old ?? []`. */
interface Store {
  readonly call: Node;
  readonly value: Node;
  readonly parts: readonly Node[];
  readonly state: TsVariable;
  readonly setter: TsVariable;
  readonly start: Node | undefined;
}

/** What one file stores, tests and reports, read once. */
class LoadFile {
  readonly source: SourceCode;
  readonly nodes: readonly Node[];
  readonly effects: readonly ESTree.CallExpression[];
  readonly conditions: readonly Condition[];
  readonly stores: ReadonlyMap<Node, Store>;
  /** The names of lists for which something is drawn when they are empty, and the names that they are made from. */
  readonly emptyViews: ReadonlySet<string>;
  /** Statements that leave with more than null, or do more than end a busy flag, log or store an empty value. */
  readonly #reporting: readonly Node[];
  readonly #filename: string;
  #failureOf: ReturnType<typeof failureReader> | null = null;

  constructor(source: SourceCode, filename: string) {
    this.source = source;
    this.#filename = filename;
    const nodes: Node[] = [];
    some(source.ast, (node) => nodes.push(node) === 0);
    this.nodes = nodes;
    this.effects = nodes.filter((node) => node.type === "CallExpression").filter((call) => enclosingFunction(call) !== null && ["useEffect", "useLayoutEffect"].some((hook) => reactHook(source, call.callee, hook)));
    this.conditions = nodes.filter((node) => node.type === "IfStatement" || node.type === "ConditionalExpression" || node.type === "LogicalExpression");
    this.stores = new Map(nodes.flatMap((node) => this.#storeOf(node) ?? []).map((store) => [store.call, store]));
    this.#reporting = nodes.filter((node) => node.type === "ThrowStatement" || (node.type === "ReturnStatement" && node.argument !== null && !isNullish(node.argument)) ||
      (node.type === "ExpressionStatement" && !this.isSilent(node.expression)) || (node.type === "ArrowFunctionExpression" && node.body?.type === "CallExpression" && !this.isSilent(node.body)));
    const names = new Set(this.conditions.flatMap(emptyNames));
    for (const node of nodes.toReversed()) {
      if (node.type === "VariableDeclarator" && node.id.type === "Identifier" && node.init !== null && names.has(node.id.name)) someValue(node.init, (part) => part.type === "Identifier" && names.add(part.name).size === 0);
    }
    this.emptyViews = names;
  }

  variable(node: Node): TsVariable | null {
    return node.type === "Identifier" ? findVariable(this.source.getScope(node), node.name) : null;
  }

  /** What the called request helper answers for a failure, if that looks like no data. */
  failureOf(request: Node): ReturnType<ReturnType<typeof failureReader>> {
    this.#failureOf ??= failureReader(this.#filename, this.source);
    return this.#failureOf(request);
  }

  storesIn(spans: readonly Span[]): readonly Store[] {
    return [...this.stores.values()].filter(({ call }) => isWithin(call, spans));
  }

  /** Whether this code, which runs after a failure, tells somebody about it or leaves with a value. */
  reports(spans: readonly Span[]): boolean {
    return this.#reporting.some((node) => isWithin(node, spans));
  }

  isSilent(input: Node): boolean {
    const store = this.stores.get(unwrapExpression(input));
    return store === undefined ? /^(?:console|log|logger)\./u.test(this.source.getText(input)) : this.endsFlag(store) || this.isEmpty(store.value);
  }

  /** Whether the call turns a boolean state about loading over from its start or from what another call sets. */
  endsFlag({ setter, start, state, value }: Store): boolean {
    const isOn = booleanOf(value);
    return isOn !== null && FLAG.test(words(state.name)) && (booleanOf(start) !== isOn || setter.references.some(({ identifier }) =>
      booleanOf(this.stores.get(parentOf(identifier) ?? identifier)?.value) === !isOn));
  }

  isEmpty(node: Node): boolean {
    return EMPTY.test(this.source.getText(unwrapExpression(node)));
  }

  stateOf(node: Node): Pick<Store, "setter" | "start" | "state"> | null {
    const setter = this.variable(node);
    const state = setter === null ? undefined : stateForSetter(this.source, setter)?.state;
    const init = state === undefined ? null : initOf(state);
    return setter === null || state === undefined || init?.type !== "CallExpression" ? null : { setter, start: init.arguments[0], state };
  }

  isGuard(name: string): boolean {
    return /^is(?:Array|Object|Record)$/u.test(name) || (/^is[A-Z]\w*$/u.test(name) && new RegExp(`\\b${name}\\b[^;{]*\\): \\w+ is `, "u").test(this.source.text));
  }

  #storeOf(call: Node): Store | null {
    const [given] = call.type === "CallExpression" ? call.arguments : [];
    const state = call.type === "CallExpression" ? this.stateOf(unwrapExpression(call.callee)) : null;
    if (given === undefined || state === null) return null;
    const update = unwrapExpression(given);
    const old = update.type === "ArrowFunctionExpression" && update.params[0]?.type === "Identifier" ? update.params[0].name : null;
    const body = update.type === "ArrowFunctionExpression" && update.body !== null && old !== null ? unwrapExpression(update.body) : update;
    const parts = (body.type === "LogicalExpression" ? operands(body, body.operator) : [body]).filter((part) => part.type !== "Identifier" || part.name !== old);
    const last = parts.at(-1);
    // An update that ends in anything but an empty value keeps the old value, builds on it or only fills a gap.
    const isKept = old !== null && (last === undefined || !this.isEmpty(last));
    return { ...state, call, parts, value: isKept ? update : parts.length === 1 && last !== undefined ? last : body };
  }
}

class EffectLoad {
  readonly #file: LoadFile;
  readonly #trace: ServerReadTrace;
  readonly #reached: ReadonlySet<FunctionNode>;
  readonly #stored: readonly StoredRead[];
  /** What the component tests, or nothing if it asks again by itself. */
  readonly #tested: readonly Condition[];

  constructor(file: LoadFile, effects: readonly ESTree.CallExpression[], owner: FunctionNode) {
    this.#file = file;
    this.#tested = file.nodes.some((node) => node.type === "CallExpression" && contains(owner, node) && ASKS_AGAIN.test(words(calledName(node.callee) ?? ""))) ? [] : file.conditions;
    this.#trace = new ServerReadTrace(file.source, owner, null, () => true);
    this.#stored = this.#trace.follow(effects.map((effect) => effect.arguments[0]));
    this.#reached = this.#trace.reach(effects.flatMap((effect) => this.#trace.functionOf(effect.arguments[0]) ?? []));
  }

  findings(): readonly Finding[] {
    const all = [
      ...this.#file.conditions.flatMap((node) => (node.type === "IfStatement" ? this.#dropped(node) : null) ?? []),
      ...[...this.#file.stores.values()].flatMap((store) => (this.#reached.has(enclosingFunction(store.call) as FunctionNode) ? this.#folded(store) : null) ?? []),
      ...this.#stored.flatMap((stored) => this.#hidden(stored) ?? []),
      ...this.#stored.flatMap((stored) => this.#swallowed(stored) ?? []),
    ];
    return [...new Map(all.toReversed().map((found) => [found.data["state"], found])).values()];
  }

  /** `if (good) setX(…)`, or `if (bad) return;` before `setX(…)`. */
  #dropped(branch: ESTree.IfStatement): Finding | null {
    const { alternate, consequent, test } = branch;
    const isLast = unconditionallyTerminates(consequent);
    const good = this.#answer(test, "&&");
    const answer = good ?? (isLast ? this.#answer(test, "||") : null);
    if (answer === null) return null;
    const rest = codeAfter(branch);
    const stored = good === null ? rest : [consequent.range];
    const failing = good === null ? [consequent.range] : [...alternate === null ? [] : [alternate.range], ...isLast ? rest : []];
    if (this.#file.reports(failing) || this.#isUsed(answer.variable, [branch.range, ...stored])) return null;
    const storedLater = new Set((good === null ? [] : this.#file.storesIn(rest)).map(({ setter }) => setter));
    const isEnded = this.#file.storesIn([...this.#reached].map(({ range }) => range)).some((store) =>
      branch.range[0] < store.call.range[0] && !isWithin(store.call, stored) && this.#file.endsFlag(store) &&
      !ancestors(store.call).some((node) => node.type === "CatchClause" || (node.type === "CallExpression" && getPropertyName(node.callee) === "catch" && !contains(node.callee, store.call))));
    // The good branch also sets a boolean whose other value the component asks for, as in `!available`.
    const isTold = this.#file.storesIn(stored).some(({ start, state }) => booleanOf(start) !== null &&
      state.references.some(({ identifier }) => this.#file.source.text[identifier.range[0] - 1] === "!"));
    for (const store of this.#file.storesIn(stored)) {
      if (this.#trace.carried(store.value) === null || storedLater.has(store.setter)) continue;
      const shown = this.#shownAfter(store, answer, failing, isEnded);
      if (shown !== null && !(isTold && shown === LOOKS_EMPTY)) return finding(branch, store, shown, answer);
    }
    return null;
  }

  #shownAfter(store: Store, { isStatus }: Answer, failing: readonly Span[], isEnded: boolean): string | null {
    const isEmptied = this.#file.emptyViews.has(store.state.name) && this.#file.storesIn(failing).some(({ setter }) => setter === store.setter);
    if (isEmptied) return isStatus || !this.#isRejectionTold(store.call) ? LOOKS_EMPTY : null;
    if (this.#staysLoading(store)) return "keeps its loading view";
    return isEnded && isStatus && this.#staysEmpty(store) ? LOOKS_EMPTY : null;
  }

  // `setX(answer ?? [])`, `setX(answer?.list ?? [])`, `setX((old) => answer ?? old ?? [])` or `setX(good ? answer : [])`.
  #folded(store: Store): Finding | null {
    const answer = this.#replaced(store);
    const isTold = answer === null || !this.#file.emptyViews.has(store.state.name) || this.#isUsed(answer.variable, [store.call.range]) || (!answer.isStatus && this.#isRejectionTold(store.call));
    return isTold ? null : finding(store.call, store, LOOKS_EMPTY, answer);
  }

  #swallowed({ read, setter: identifier }: StoredRead): Finding | null {
    const loader = enclosingFunction(identifier) as FunctionNode;
    const [caught] = [identifier, ...this.#trace.sites(loader)].flatMap((node) => catching(node) ?? []);
    const state = this.#file.stateOf(identifier);
    if (caught === undefined || state === null || !this.#file.emptyViews.has(state.state.name)) return null;
    const ending = [(this.#trace.functionOf(caught.handler) ?? caught.handler).range, ...caught.after];
    const emptied = this.#file.storesIn(ending).find(({ setter }) => setter === state.setter);
    const ended = new Set(this.#file.storesIn(ending).map(({ setter }) => setter));
    const good = [caught.tried.range, loader.range];
    // A request that tells its own failure, or a flag that only a good answer turns over.
    const isTold = this.#file.reports(ending) || this.#reportsItself(read) || this.#file.nodes.some((node) => isWithin(node, good) && (node.type === "AwaitExpression" && !contains(node, identifier) ? this.#reportsItself(node.argument) : this.#tellsRejection(node))) ||
      this.#file.storesIn(good).some(({ setter, start, value }) => value.type === "Literal" && (start?.type !== "Literal" || value.raw !== start.raw) && !ended.has(setter));
    if (isTold || (emptied === undefined && (state.start === undefined || !this.#file.isEmpty(state.start))) || this.#isToldByAnother(identifier, state.setter)) return null;
    const refused = UNTESTED.test([caught.tried, loader].map((node) => this.#file.source.getText(node)).join("\n")) ? REFUSED : "";
    return finding(emptied?.call ?? caught.handler, state, LOOKS_EMPTY, { better: (name) => `\`${name}(true)\` here and \`${name}(false)\` after a good answer${refused}` });
  }

  /** `setX(await fetchX())`, when `fetchX` answers a failure with a value that looks like no data. */
  #hidden({ read, setter: identifier }: StoredRead): Finding | null {
    const store = this.#file.stores.get(parentOf(identifier) ?? identifier);
    const state = store ?? this.#file.stateOf(identifier);
    if (state === null) return null;
    const start = store === undefined ? null : chainStart(store.value);
    const origin = start === null ? { name: "answer", request: read } : this.#requestOf(start);
    const shownForEmpty = this.#file.emptyViews.has(state.state.name) ? LOOKS_EMPTY : null;
    // Null has no parts, so a part of the answer means that it isn't null.
    const shownForNull = store === undefined || start === unwrapChain(store.value) ? this.#shownForNull(state) : null;
    const given = origin === null || (shownForEmpty ?? shownForNull) === null ? null : this.#file.failureOf(origin.request);
    const isNull = given?.answer === "`null`";
    const shown = isNull ? shownForNull : shownForEmpty;
    if (origin === null || given === null || shown === null || this.#reportsItself(origin.request) || (start !== null && this.#isAsked(start))) return null;
    const repair = isNull ? "Store" : `Return \`null\` or a tagged result for a failure in \`${given.helper}\`, and store`;
    return { node: store?.call ?? identifier, messageId: "hiddenFailure", data: { ...given, state: state.state.name, shown, repair, better: `\`${state.setter.name}Failed(${origin.name} === null)\`` } };
  }

  /** What the component draws when the state is null again. One that starts as `undefined` can draw null as the failure. */
  #shownForNull(state: Pick<Store, "start" | "state">): string | null {
    if (state.start?.type !== "Literal" || !isNullish(state.start)) return null;
    if (this.#staysLoading(state)) return "keeps its loading view";
    return this.#file.emptyViews.has(state.state.name) && this.#staysEmpty(state) ? LOOKS_EMPTY : null;
  }

  /** Whether an answer does more than fill states with its parts. */
  #isAsked(start: Node): boolean {
    const answer = this.#file.variable(start);
    const fills = [...this.#file.stores.values()].filter(({ value }) => this.#file.variable(chainStart(value)) === answer);
    return this.#isUsed(answer, fills.map(({ call }) => call.range));
  }

  /** The call whose answer this is (or the answer of which it is a part), and the name directly bound to it. */
  #requestOf(start: Node): { readonly name: string; readonly request: Node } | null {
    if (start.type === "AwaitExpression") return { name: "answer", request: unwrapExpression(start.argument) };
    const name = this.#file.variable(start)?.identifiers[0];
    const holder = name === undefined ? undefined : ancestors(name).find((node) => node.type === "VariableDeclarator" || functionNode(node) !== null);
    if (name === undefined || holder === undefined) return null;
    if (holder.type === "VariableDeclarator") {
      if (holder.init === null || holder.range[1] > start.range[0]) return null;
      const head = chainStart(holder.init);
      const from = this.#requestOf(head);
      const request = from === null ? null : partOf(from.request, holder.id, name);
      if (from === null || request === null) return null;
      const isDirect = (head === unwrapChain(holder.init) && head.type === "AwaitExpression") || request !== from.request;
      return { name: isDirect ? boundName(holder.id, name) : from.name, request };
    }
    const call = parentOf(holder);
    const isAnswer = call?.type === "CallExpression" && getPropertyName(call.callee) === "then" && call.arguments[0] === holder;
    const param = functionNode(holder)?.params[0];
    const request = isAnswer ? partOf(this.#trace.carried(start), param, name) : null;
    return request === null ? null : { name: boundName(param, name), request };
  }

  // A quiet refresh is fine beside a first load of the same state that tells its failure.
  #isToldByAnother(identifier: Node, setter: TsVariable): boolean {
    const loads = new EffectLoad(this.#file, this.#file.effects, enclosingFunction(identifier) as FunctionNode);
    return loads.#stored.some(({ setter: other }) => other !== identifier && this.#file.variable(other) === setter && loads.#isRejectionTold(other));
  }

  /** Whether a rejection of the same request is told, so that a missing answer means that there is nothing. */
  #isRejectionTold(call: Node): boolean {
    return ancestors(call).some((node) => node.type === "TryStatement" && node.handler !== null && this.#file.reports([node.handler.range])) ||
      [call, ...this.#trace.sites(enclosingFunction(call) as FunctionNode)].flatMap(ancestors).some((node) => this.#tellsRejection(node));
  }

  /** Whether `.catch(…)` or the second function of `.then(…)` tells somebody. One from another file is believed. */
  #tellsRejection(call: Node): boolean {
    const handler = call.type === "CallExpression" ? call.arguments[["catch", "then"].indexOf(getPropertyName(call.callee) ?? "")] : undefined;
    const fn = this.#trace.functionOf(handler);
    return handler !== undefined && (fn === null ? !this.#file.isSilent(handler) : this.#file.reports([fn.range]));
  }

  /** The answer that an empty value stands in for. */
  #replaced({ parts: [given, empty, more], value }: Store): Answer | null {
    if (value.type === "ConditionalExpression") return this.#file.isEmpty(value.alternate) ? this.#answer(value.test, "&&") : null;
    if (given === undefined || empty === undefined || more !== undefined || !this.#file.isEmpty(empty)) return null;
    const left = unwrapChain(given);
    const root = rootIdentifier(left);
    const canBeMissing = root === null ? left.type === "AwaitExpression" : root === left || this.#file.source.getText(left).startsWith(`${root.name}?.`);
    return !canBeMissing || this.#trace.carried(root ?? left) === null ? null
      : { variable: root === null ? null : this.#file.variable(root), isStatus: false, better: (name) => `\`${name}(!${root?.name ?? "answer"})\`` };
  }

  /** The answer that the whole test depends on: a good one with `&&`, a bad one with `||`. Other parts may ask for more of it or for the current run. */
  #answer(test: Node, operator: Operator): Answer | null {
    const answers = operands(test, operator).flatMap((part) => {
      const { isThere, value: asked } = presence(part);
      const value = asked.type === "CallExpression" && this.#file.isGuard(calledName(asked.callee) ?? "") ? unwrapChain(asked.arguments[0] ?? asked) : asked;
      const root = rootIdentifier(value);
      const variable = root === null ? null : this.#file.variable(root);
      if (isThere !== (operator === "&&") || root === null || variable === null || this.#trace.carried(root) === null) return [];
      const text = this.#file.source.getText(part);
      const failed = !isThere ? text : part.type === "BinaryExpression" ? text.replace("!=", "==") : `!${this.#file.source.getText(asked)}`;
      return { variable, isStatus: /^(?:ok|success)$/u.test(calledName(value) ?? ""), failed };
    });
    const answer = answers.find(({ isStatus }) => isStatus) ?? answers[0];
    return answer === undefined ? null : { ...answer, better: (name) => `\`${name}(${answer.isStatus ? answer.failed : answers.map(({ failed }) => failed).join(" || ")})\`` };
  }

  /** Whether code outside the allowed places uses the answer, what it was made from, or another part taken from it. Filling another state as in `setNext(page?.next ?? null)` is no use. */
  #isUsed(variable: TsVariable | null, allowed: readonly Span[], seen = new Set<TsVariable>()): boolean {
    if (variable === null || seen.has(variable)) return false;
    seen.add(variable);
    const pattern = variable.identifiers.flatMap(ancestors).findLast((node) => node.type === "ObjectPattern");
    const parts = (this.#file.source.getDeclaredVariables(variable.defs[0]?.node as Node) as TsVariable[]).filter(({ identifiers }) => pattern !== undefined && identifiers.some((name) => contains(pattern, name)));
    const origins = [initOf(variable) ?? [], variable.references.flatMap(({ identifier }) => this.#trace.carried(identifier) ?? []).slice(0, 1)].flat();
    return origins.some((origin) => this.#reportsItself(origin) ||
      someValue(origin, (node) => node.type === "Identifier" && this.#trace.carried(node) !== null && this.#isUsed(this.#file.variable(node), [...allowed, origin.range], seen))) ||
      [variable, ...parts].some((part) => part.references.some((reference) =>
        reference.isRead() && !isWithin(reference.identifier, allowed) && !(part === variable && [...this.#file.stores.values()].some(({ value }) =>
          contains(value, reference.identifier) && value.type === "LogicalExpression" && (isNullish(value.right) || this.#file.isEmpty(value.right))))));
  }

  /** Whether the request is given a setter, tells about its rejection, runs a function of this file that tells somebody, or comes from a hook, which can hold the failure. */
  #reportsItself(request: Node): boolean {
    return someValue(request, (node) => {
      const fn = this.#trace.functionOf(node);
      const root = node.type === "CallExpression" ? rootIdentifier(node.callee) : null;
      const made = root === null ? null : initOf(this.#file.variable(root));
      const tells = (child: Node): boolean => this.#trace.isSetter(child) || this.#tellsRejection(child);
      return tells(node) || (made?.type === "CallExpression" && /^use[A-Z]/u.test(calledName(made.callee) ?? "")) ||
        (fn !== null && some(fn, (child) => tells(child) || (child.type === "ExpressionStatement" && !FILLS.test(this.#file.source.getText(child)) && !this.#file.isSilent(child.expression))));
    });
  }

  /** Whether the state starts empty, its missing value is drawn as loading and as nothing else, and nothing asks again. */
  #staysLoading({ start, state }: Pick<Store, "start" | "state">): boolean {
    const isThere = (part: Node): boolean | null => {
      const { isThere: says, value } = presence(part);
      return this.#file.variable(value) === state ? says : null;
    };
    const drawn = this.#tested.map((node) => {
      const { no, test, yes } = branches(node);
      if (operands(test, "||").some((part) => isThere(part) === false)) return { isLoading: saysLoading(yes), isTold: false };
      const says = operands(test, "&&").map(isThere);
      return { isLoading: says.includes(true) && saysLoading(no), isTold: says.includes(false) && drawsElement(yes) && !saysLoading(yes) };
    });
    return (start === undefined || isNullish(start)) && drawn.some(({ isLoading }) => isLoading) && !drawn.some(({ isTold }) => isTold);
  }

  // A list with a view for no data, or null that is read as an empty value.
  #staysEmpty({ start, state }: Pick<Store, "start" | "state">): boolean {
    const isListed = this.#file.emptyViews.has(state.name);
    if (start === undefined || !isNullish(start)) return isListed && start !== undefined && this.#file.isEmpty(start);
    return state.references.every(({ identifier }) => skipsNull(identifier)) && (isListed ||
      state.references.some(({ identifier }) => ancestors(identifier).some((node) => node.type === "LogicalExpression" && this.#file.isEmpty(node.right))));
  }
}

function finding(node: Node, { setter, state }: Pick<Store, "setter" | "state">, shown: string, { better }: Pick<Answer, "better">): Finding {
  return { node, messageId: "droppedFailure", data: { state: state.name, shown, better: better(`${setter.name}Failed`) } };
}

// What `a` in `a.rows` or `a.filter(…).toSorted()` starts from.
function chainStart(input: Node): Node {
  const node = unwrapChain(input);
  if (node.type === "MemberExpression") return chainStart(node.object);
  const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : null;
  return callee?.type === "MemberExpression" && EMPTINESS_PRESERVING.test(getPropertyName(callee) ?? "") ? chainStart(callee.object) : node;
}

// The request behind a name: for `[a, b]` of `Promise.all([x(), y()])` the one in its place.
function partOf(request: Node | null, pattern: Node | undefined, name: Node): Node | null {
  if (pattern?.type !== "ArrayPattern") return request;
  const all = request?.type === "CallExpression" && getPropertyName(request.callee) === "all" ? request.arguments[0] : undefined;
  const index = pattern.elements.findIndex((element) => element !== null && contains(element, name));
  if (all?.type !== "ArrayExpression" || index < 0 || pattern.elements[index]?.type === "RestElement") return null;
  return all.elements.slice(0, index + 1).some((element) => element?.type === "SpreadElement") ? null : all.elements[index] ?? null;
}

function boundName(pattern: Node | undefined, name: { readonly name: string } & Node): string {
  if (pattern === name) return name.name;
  return pattern?.type === "ArrayPattern" && pattern.elements.some((element) => element === name) ? name.name : "answer";
}

// A refresh in an interval has older data, and a `try` never sees the rejection of a promise that it doesn't await.
function catching(code: Node) {
  const path = ancestors(code);
  if (path.some((node) => node.type === "CallExpression" && calledName(node.callee) === "setInterval")) return null;
  for (const [index, node] of path.entries()) {
    const inner = path.slice(0, index);
    const isLost = inner.some((part) => part.type === "CallExpression" && getPropertyName(part.callee) === "then") && !inner.some(({ type }) => type === "AwaitExpression");
    if (node.type === "TryStatement" && node.handler !== null && !isLost) return { handler: node.handler, tried: node.block, after: [...node.finalizer === null ? [] : [node.finalizer.range], ...codeAfter(node)] };
    const handler = node.type === "CallExpression" && getPropertyName(node.callee) === "catch" ? node.arguments[0] : undefined;
    if (handler !== undefined) return { handler, tried: node, after: parentOf(node)?.type === "AwaitExpression" ? codeAfter(node) : [] };
  }
  return null;
}

function isWithin(node: Node, spans: readonly Span[]): boolean {
  return spans.some(([start, end]) => start <= node.range[0] && node.range[1] <= end);
}

// The node and everything around it.
function ancestors(node: Node): readonly Node[] {
  const parent = parentOf(node);
  return parent === null ? [node] : [node, ...ancestors(parent)];
}

// What runs after the node in the blocks of its function.
function codeAfter(node: Node): readonly Span[] {
  const path = ancestors(node);
  return path.slice(1, path.indexOf(enclosingFunction(node) as Node)).flatMap((block, index): readonly Span[] =>
    (block.type === "BlockStatement" ? [[(path[index] as Node).range[1], block.range[1]]] : []));
}

function operands(node: Node, operator: Operator): readonly Node[] {
  const test = unwrapExpression(node);
  return test.type === "LogicalExpression" && test.operator === operator ? [...operands(test.left, operator), ...operands(test.right, operator)] : [test];
}

// What a condition is about, and whether it says that this is there: `x`, `!x`, `x !== null`.
function presence(node: Node): { readonly isThere: boolean; readonly value: Node } {
  const test = unwrapChain(node);
  if (test.type === "UnaryExpression" && test.operator === "!") {
    const inner = presence(test.argument);
    return { isThere: !inner.isThere, value: inner.value };
  }
  const isCompared = test.type === "BinaryExpression" && isNullish(test.right);
  return isCompared ? { isThere: test.operator.startsWith("!"), value: unwrapChain(test.left) } : { isThere: true, value: test };
}

// The names of lists for which the condition draws something when they are empty: `x.length === 0`, `x.length > 0`, `!x.length`.
function emptyNames(node: Condition): readonly string[] {
  const { no, test, yes } = branches(node);
  return operands(test, "||").flatMap((part) => operands(part, "&&")).flatMap((part) => {
    const isCompared = part.type === "BinaryExpression" && part.right.type === "Literal" && part.right.value === 0;
    const { isThere, value } = isCompared ? { isThere: !part.operator.startsWith("="), value: unwrapChain(part.left) } : presence(part);
    const name = value.type === "MemberExpression" && getPropertyName(value) === "length" ? rootIdentifier(value)?.name : undefined;
    return name !== undefined && drawsElement(isThere ? no : yes) ? [name] : [];
  });
}

// What a condition draws if its test holds, and if not.
function branches(node: Condition) {
  if (node.type !== "LogicalExpression") return { test: node.test, yes: node.consequent, no: node.alternate };
  return { test: node.left, yes: node.operator === "&&" ? node.right : null, no: node.operator === "&&" ? null : node.right };
}

function drawsElement(drawn: Node | null): boolean {
  return drawn !== null && some(drawn, (node) => node.type === "JSXElement");
}

// Whether this use of a state reads past null instead of testing it alone or handing it on.
function skipsNull(identifier: { readonly name: string } & Node): boolean {
  const [, use, both] = ancestors(outerExpression(identifier));
  if (/^(?:ArrayExpression|ArrayPattern|MemberExpression)$/u.test(use?.type ?? "")) return true;
  if (both?.type !== "LogicalExpression" || both.operator !== "||" || both.right.type !== "BinaryExpression") return false;
  const left = unwrapChain(both.right.left);
  return both.right.operator.startsWith("=") && both.right.right.type === "Literal" && both.right.right.value === 0 &&
    getPropertyName(left) === "length" && rootIdentifier(left)?.name === identifier.name;
}

function isNullish(node: Node): boolean {
  const value = unwrapExpression(node);
  return (value.type === "Literal" && value.raw === "null") || (value.type === "Identifier" && value.name === "undefined");
}

function booleanOf(node: Node | undefined): boolean | null {
  return node?.type === "Literal" && typeof node.value === "boolean" ? node.value : null;
}

function initOf(variable: TsVariable | null): Node | null {
  const declarator = variable?.defs[0]?.node;
  return declarator?.type === "VariableDeclarator" && declarator.init !== null ? unwrapExpression(declarator.init) : null;
}

// Whether what is drawn here says that it is loading. A further condition inside may say something else after a failure.
function saysLoading(node: Node | null): boolean {
  if (node === null || node.type === "ConditionalExpression" || node.type === "LogicalExpression" || node.type === "IfStatement") return false;
  if (node.type === "JSXAttribute" && node.name.name !== "label") return node.name.name === "className" && some(node, (part) => part.type === "Literal" && LOADING_NAME.test(words(String(part.value))));
  const name = node.type === "JSXIdentifier" ? node.name : node.type === "MemberExpression" ? getPropertyName(node) : node.type === "Literal" ? /^[\w.-]+$/u.exec(String(node.value))?.[0] : null;
  if (LOADING_NAME.test(words(name ?? "")) || ((node.type === "JSXText" || node.type === "Literal") && LOADING_TEXT.test(String(node.value)))) return true;
  return forEachOwnAstChild(node, saysLoading);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Give a load that fails a state of its own, so the screen doesn't keep loading or look empty", url: docsUrl(NAME) },
    schema: [],
    messages: {
      droppedFailure: "If this load fails, `{{state}}` is empty and the screen {{shown}}. After any check for a cancelled load, store {{better}}, or the same in an existing failure state. Show it with a retry while there is no data.",
      hiddenFailure: "`{{helper}}` answers a failure with {{answer}}, so `{{state}}` is empty and the screen {{shown}}. {{repair}} {{better}} here after any check for a cancelled load, or the same in an existing failure state. Show it with a retry, and keep loaded data.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return /use(?:Layout)?Effect\b/u.test(text) && /\bawait\b|\.then\(/u.test(text) && isProductCode(context);
      },
      Program() {
        const file = new LoadFile(context.sourceCode, context.filename);
        const found = file.effects.flatMap((effect) => new EffectLoad(file, [effect], enclosingFunction(effect) as FunctionNode).findings());
        for (const first of new Map(found.toReversed().map((one) => [one.node, one])).values()) context.report(first);
      },
    };
  },
});
