/** @fileoverview no-dropped-load-failure — a load that an effect starts must give its failure a state of its own. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isNullish, outerExpression, parentOf, rootIdentifier, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { failureReader } from "./_discarded-refusal.js";
import { calledName, functionNode, type FunctionNode, isProductCode, ServerReadTrace, some, someValue, type StoredRead, words } from "./_server-reads.js";
import { isFetchCall, isGetRequest } from "./no-client-side-data-fetching.js";

const NAME = "no-dropped-load-failure";
const FLAG = /\b(?:boot\w*|busy|done|fetch\w*|load\w*|pending|ready|refresh\w*)\b/u;
const LOOKS_EMPTY = "looks as if there were no data";
const LOOKS_ZERO = "draws zeros as if there were no data";
const LOOKS_BLANK = "draws blank placeholders as if there were no data";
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
const HOOK_NAME = /^use[A-Z]/u;
const HOOK_FAILURE_NAME = /\b(?:available|connected|err(?:or)?s?|fail(?:ed|ure)?|gave\s*up|has\s*error|healthy|is\s*error|lost|missing|offline|ok|paused|problem|reachable|reconnect(?:ing)?|status|unavailable)\b/iu;
const FAILURE_CALLBACK = /^on(?:Err|Fail)/iu;
const FAILURE_LITERAL = /^(?:error|failed|missing|offline|unavailable)$/iu;
const STREAM_CONSTRUCTOR = /^(?:EventSource|RTCPeerConnection|WebSocket)$/u;
const ZERO_TEXT = /^0(?::00|%)?$/u;
const BLANK_TEXT = /^(?:-|—|–|--)$/u;
const COMPARISON_OP = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;
const MUTATING_HTTP_METHOD = /^(?:del|delete|patch|post|put)$/iu;
const NON_RENDERING_CALL = /^(?:at|charAt|charCodeAt|codePointAt|copyWithin|fill|findIndex|findLastIndex|includes|indexOf|lastIndexOf|repeat|slice|splice|substr|substring|take)$/u;
const MAX_ALIAS_PASSES = 6;

interface MemberAlias {
  readonly object: TsVariable;
  readonly prop: string;
}

interface AliasSet {
  readonly vars: ReadonlySet<TsVariable>;
  readonly members: readonly MemberAlias[];
}

type FallbackKind = "blank" | "zero";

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
  readonly messageId: "droppedFailure" | "hiddenFailure" | "hookDroppedFailure" | "hookHiddenFailure";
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
  /** `obj.prop` member paths for which something is drawn when they are empty. */
  readonly emptyMembers: ReadonlySet<string>;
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
    const members = new Set(this.conditions.flatMap(emptyMemberPaths));
    for (const node of nodes.toReversed()) {
      if (node.type === "VariableDeclarator" && node.id.type === "Identifier" && node.init !== null && names.has(node.id.name)) {
        someValue(node.init, (part) => part.type === "Identifier" && names.add(part.name).size === 0);
        const path = memberPathOf(node.init);
        if (path !== null) members.add(path);
      }
    }
    this.emptyViews = names;
    this.emptyMembers = members;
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
  readonly #owner: FunctionNode;
  readonly #trace: ServerReadTrace;
  readonly #reached: ReadonlySet<FunctionNode>;
  readonly #stored: readonly StoredRead[];
  /** What the component tests, or nothing if it asks again by itself. */
  readonly #tested: readonly Condition[];
  readonly #exportedHook: boolean;
  readonly #effects: readonly ESTree.CallExpression[];
  #serverTrace: ServerReadTrace | undefined = undefined;
  #serverStored: readonly StoredRead[] = [];
  readonly #aliases = new Map<TsVariable, AliasSet>();

  constructor(file: LoadFile, effects: readonly ESTree.CallExpression[], owner: FunctionNode) {
    this.#file = file;
    this.#owner = owner;
    this.#effects = effects;
    this.#trace = new ServerReadTrace(file.source, owner, null, () => true);
    this.#stored = this.#trace.follow(effects.map((effect) => effect.arguments[0]));
    this.#reached = this.#trace.reach(effects.flatMap((effect) => this.#trace.functionOf(effect.arguments[0]) ?? []));
    this.#tested = asksAgainForEffect(owner, effects, this.#reached, file) ? [] : file.conditions;
    this.#exportedHook = isExportedHook(owner, file) && !hookHasFailureChannel(owner, file);
  }

  findings(): readonly Finding[] {
    const all = [
      ...this.#file.conditions.flatMap((node) => (node.type === "IfStatement" ? this.#dropped(node) : null) ?? []),
      ...[...this.#file.stores.values()].flatMap((store) => (this.#reached.has(enclosingFunction(store.call) as FunctionNode) ? this.#folded(store) : null) ?? []),
      ...this.#stored.flatMap((stored) => this.#hidden(stored) ?? []),
      ...this.#stored.flatMap((stored) => this.#swallowed(stored) ?? []),
    ];
    const byState = [...new Map(all.toReversed().map((found) => [found.data["state"], found])).values()];
    if (!this.#exportedHook) return byState;
    const primary = byState.find((found) => found.messageId === "droppedFailure" || found.messageId === "hiddenFailure");
    return primary !== undefined ? byState.filter((found) => found.messageId === "droppedFailure" || found.messageId === "hiddenFailure") : byState.slice(-1);
  }

  #aliasesOf(state: TsVariable): AliasSet {
    const cached = this.#aliases.get(state);
    if (cached !== undefined) return cached;
    const result = computeAliases(state, this.#owner, this.#file);
    this.#aliases.set(state, result);
    return result;
  }

  #hasEmptyView(state: TsVariable): boolean {
    const aliases = this.#aliasesOf(state);
    for (const alias of aliases.vars) if (this.#file.emptyViews.has(alias.name)) return true;
    return aliases.members.some(({ object, prop }) => this.#file.emptyMembers.has(`${object.name}.${prop}`));
  }

  #canReportHook(store: Pick<Store, "start" | "state">, value: Node): boolean {
    if (!this.#exportedHook || !isHookStartAllowed(store.start, this.#file)) return false;
    const ret = hookReturnInfo(this.#owner, this.#aliasesOf(store.state), this.#file);
    return ret.isReturned && !ret.fallsBackToParam && this.#isServerGetRead(value);
  }

  #isServerGetRead(value: Node): boolean {
    if (this.#serverTrace === undefined) {
      this.#serverTrace = new ServerReadTrace(this.#file.source, this.#owner, null, null);
      this.#serverStored = this.#serverTrace.follow(this.#effects.map((effect) => effect.arguments[0]));
    }
    const read = this.#serverTrace.carried(value) ?? this.#serverStored.find((entry) => entry.read === value)?.read ?? null;
    if (read === null || (read.callee.type === "MemberExpression" && MUTATING_HTTP_METHOD.test(getPropertyName(read.callee) ?? ""))) return false;
    return !isFetchCall(read) || read.arguments.every(isGetRequest);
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
    const isTold = this.#setsAvailabilityFlag(stored);
    const successFlags = this.#goodOnlyBooleanFlags(stored);
    for (const store of this.#file.storesIn(stored)) {
      if (this.#trace.carried(store.value) === null || storedLater.has(store.setter)) continue;
      const hit = this.#droppedStore(branch, store, answer, failing, { isEnded, isTold, successFlags });
      if (hit !== null) return hit;
    }
    return null;
  }

  #goodOnlyBooleanFlags(stored: readonly Span[]): ReadonlySet<TsVariable> {
    const flags = new Set<TsVariable>();
    for (const { setter, start, state, value } of this.#file.storesIn(stored)) {
      if (booleanOf(start) !== false || booleanOf(value) !== true) continue;
      const setTrueOutside = setter.references.some(({ identifier }) => {
        const call = parentOf(identifier);
        return call !== null && !isWithin(call, stored) && booleanOf(this.#file.stores.get(call)?.value) === true;
      });
      if (!setTrueOutside) flags.add(state);
    }
    return flags;
  }

  // The good branch also sets a boolean whose other value the component asks for (`!available`) or returns from a hook.
  #setsAvailabilityFlag(stored: readonly Span[]): boolean {
    return this.#file.storesIn(stored).some(({ start, state, value }) => booleanOf(start) !== null &&
      (state.references.some(({ identifier }) => this.#file.source.text[identifier.range[0] - 1] === "!") ||
        (this.#exportedHook && booleanOf(value) !== null && this.#trace.carried(value) === null &&
          !FLAG.test(words(state.name)) && hookReturnInfo(this.#owner, this.#aliasesOf(state), this.#file).isReturned)));
  }

  #droppedStore(
    branch: ESTree.IfStatement,
    store: Store,
    answer: Answer,
    failing: readonly Span[],
    state: { readonly isEnded: boolean; readonly isTold: boolean; readonly successFlags: ReadonlySet<TsVariable> },
  ): Finding | null {
    const shown = this.#shownAfter(store, answer, failing, state.isEnded, state.successFlags);
    if (shown !== null && !(state.isTold && shown !== "keeps its loading view")) {
      return finding(branch, store, shown, withTryCatchAdvice(branch, answer, this.#file, false));
    }
    if (!state.isTold && this.#canReportHook(store, store.value) && (answer.isStatus || !this.#isRejectionTold(store.call))) {
      return hookFinding(branch, store, withTryCatchAdvice(branch, answer, this.#file, true));
    }
    return null;
  }

  #shownAfter(store: Store, { isStatus }: Answer, failing: readonly Span[], isEnded: boolean, successFlags: ReadonlySet<TsVariable>): string | null {
    const isEmptied = this.#hasEmptyView(store.state) && this.#file.storesIn(failing).some(({ setter }) => setter === store.setter);
    if (isEmptied) return isStatus || !this.#isRejectionTold(store.call) ? LOOKS_EMPTY : null;
    if (this.#staysLoading(store)) return "keeps its loading view";
    if (!isStatus) return null;
    if (isEnded && this.#staysEmpty(store)) return LOOKS_EMPTY;
    const zeroShown = this.#drawsZeroOrBlank(store, successFlags);
    if (zeroShown !== null && (isEnded || (zeroPropsOf(store.start, this.#file).size > 0 && !hasLoadingFlag(this.#owner, this.#file)))) return zeroShown;
    return null;
  }

  // `setX(answer ?? [])`, `setX(answer?.list ?? [])`, `setX((old) => answer ?? old ?? [])` or `setX(good ? answer : [])`.
  #folded(store: Store): Finding | null {
    const answer = this.#replaced(store);
    if (answer === null || this.#isUsed(answer.variable, [store.call.range]) || (!answer.isStatus && this.#isRejectionTold(store.call))) return null;
    const isNullAlternate = store.value.type === "ConditionalExpression" && isNullish(store.value.alternate);
    if (isNullAlternate) {
      const shown = this.#shownForNull(store);
      if (shown !== null) return finding(store.call, store, shown, answer);
      return this.#canReportHook(store, store.value) ? hookFinding(store.call, store, answer) : null;
    }
    if (this.#hasEmptyView(store.state)) return finding(store.call, store, LOOKS_EMPTY, answer);
    return this.#canReportHook(store, store.value) ? hookFinding(store.call, store, answer) : null;
  }

  #swallowed({ read, setter: identifier }: StoredRead): Finding | null {
    const loader = enclosingFunction(identifier) as FunctionNode;
    const [caught] = [identifier, ...this.#trace.sites(loader)].flatMap((node) => catching(node) ?? []);
    const state = this.#file.stateOf(identifier);
    if (caught === undefined || state === null) return null;
    const ending = [(this.#trace.functionOf(caught.handler) ?? caught.handler).range, ...caught.after];
    const emptied = this.#file.storesIn(ending).find(({ setter }) => setter === state.setter);
    const ended = new Set(this.#file.storesIn(ending).map(({ setter }) => setter));
    const good = [caught.tried.range, loader.range];
    // A request that tells its own failure, or a flag that only a good answer turns over.
    const isTold = this.#file.reports(ending) || this.#reportsItself(read) || this.#file.nodes.some((node) => isWithin(node, good) && (node.type === "AwaitExpression" && !contains(node, identifier) ? this.#reportsItself(node.argument) : this.#tellsRejection(node))) ||
      this.#file.storesIn(good).some((goodStore) => !ended.has(goodStore.setter) && this.#isGoodOnlyLiteral(goodStore));
    if (isTold || this.#isToldByAnother(identifier, state.setter)) return null;
    const shown = this.#swallowedShown(state, emptied !== undefined);
    const isHook = shown === null && (emptied !== undefined || isEmptyOrNullStart(state.start, this.#file)) && this.#canReportHook(state, read);
    if (shown === null && !isHook) return null;
    const refused = UNTESTED.test([caught.tried, loader].map((node) => this.#file.source.getText(node)).join("\n")) ? REFUSED : "";
    const answer = { better: (name: string) => `\`${name}(true)\` here and \`${name}(false)\` after a good answer${refused}` };
    const reportNode = emptied?.call ?? caught.handler;
    return shown !== null ? finding(reportNode, state, shown, answer) : hookFinding(reportNode, state, answer);
  }

  #swallowedShown(state: Pick<Store, "start" | "state">, isEmptied: boolean): string | null {
    if (this.#hasEmptyView(state.state)) {
      if (isEmptied || (state.start !== undefined && this.#file.isEmpty(state.start)) || this.#staysEmpty(state)) return LOOKS_EMPTY;
    }
    return this.#drawsZeroOrBlank(state);
  }

  #isGoodOnlyLiteral({ setter, start, state, value }: Store): boolean {
    if (value.type !== "Literal") return false;
    if (start?.type !== "Literal" || value.raw !== start.raw) return true;
    const isOn = booleanOf(value);
    return isOn !== null && !FLAG.test(words(state.name)) && setter.references.some(({ identifier }) =>
      booleanOf(this.#file.stores.get(parentOf(identifier) ?? identifier)?.value) === !isOn);
  }

  /** `setX(await fetchX())`, when `fetchX` answers a failure with a value that looks like no data. */
  #hidden({ read, setter: identifier }: StoredRead): Finding | null {
    const store = this.#file.stores.get(parentOf(identifier) ?? identifier);
    const state = store ?? this.#file.stateOf(identifier);
    if (state === null) return null;
    const start = store === undefined ? null : chainStart(store.value);
    const origin = start === null ? { name: "answer", request: read } : this.#requestOf(start);
    const shownForEmpty = this.#hasEmptyView(state.state) ? LOOKS_EMPTY : null;
    // Null has no parts, so a part of the answer means that it isn't null.
    const isWholeValue = store === undefined || start === unwrapChain(store.value);
    const shownForNull = isWholeValue ? this.#shownForNull(state) : null;
    const isHook = this.#canReportHook(state, read);
    const given = origin === null || ((shownForEmpty ?? shownForNull) === null && !isHook) ? null : this.#file.failureOf(origin.request);
    const isNull = given?.answer === "`null`";
    const shown = isNull ? shownForNull : shownForEmpty;
    if (origin === null || given === null || (shown === null && !(isHook && (!isNull || isWholeValue))) || this.#reportsItself(origin.request) || (start !== null && this.#isAsked(start))) return null;
    const repair = isNull ? "Store" : `Return \`null\` or a tagged result for a failure in \`${given.helper}\`, and store`;
    const better = `\`${state.setter.name}Failed(${origin.name} === null)\``;
    if (shown === null) return { node: store?.call ?? identifier, messageId: "hookHiddenFailure", data: { ...given, state: state.state.name, repair, better } };
    return { node: store?.call ?? identifier, messageId: "hiddenFailure", data: { ...given, state: state.state.name, shown, repair, better } };
  }

  /** What the component draws when the state is null again. One that starts as `undefined` can draw null as the failure. */
  #shownForNull(state: Pick<Store, "start" | "state">): string | null {
    if (state.start?.type !== "Literal" || !isNullish(state.start)) return null;
    if (this.#staysLoading(state)) return "keeps its loading view";
    if (this.#hasEmptyView(state.state) && this.#staysEmpty(state)) return LOOKS_EMPTY;
    return this.#drawsZeroOrBlank(state);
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
  #replaced({ parts: [given, empty, more], start, value }: Store): Answer | null {
    if (value.type === "ConditionalExpression") {
      const replaces = this.#file.isEmpty(value.alternate) || (start !== undefined && isNullish(start) && isNullish(value.alternate));
      return replaces ? this.#answer(value.test, "&&") : null;
    }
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
    if (start !== undefined && !isNullish(start)) return false;
    const aliases = this.#aliasesOf(state);
    const isThere = (part: Node): boolean | null => {
      const { isThere: says, value } = presence(part);
      return matchesAlias(value, aliases, this.#file) ? says : null;
    };
    const drawn = this.#tested.map((node) => {
      const { no, test, yes } = branches(node);
      if (operands(test, "||").some((part) => isThere(part) === false)) return { isLoading: saysLoading(yes), isTold: false };
      const says = operands(test, "&&").map(isThere);
      return { isLoading: says.includes(true) && saysLoading(no), isTold: says.includes(false) && drawsElement(yes) && !saysLoading(yes) };
    });
    return drawn.some(({ isLoading }) => isLoading) && !drawn.some(({ isTold }) => isTold);
  }

  // A list with a view for no data, or null that is read as an empty value.
  #staysEmpty({ start, state }: Pick<Store, "start" | "state">): boolean {
    const isListed = this.#hasEmptyView(state);
    if (start === undefined || !isNullish(start)) return isListed && start !== undefined && this.#file.isEmpty(start);
    const aliases = this.#aliasesOf(state);
    const refs = readReferences(aliases.vars, this.#owner);
    return refs.every(({ identifier }) => skipsNull(identifier)) && (isListed ||
      refs.some(({ identifier }) => ancestors(identifier).some((node) => node.type === "LogicalExpression" && this.#file.isEmpty(node.right))));
  }

  // A nullable state or zero-initialized stats object drawn in JSX as zeros or blank placeholders, with no null-error branch.
  #drawsZeroOrBlank({ start, state }: Pick<Store, "start" | "state">, successFlags: ReadonlySet<TsVariable> = new Set()): string | null {
    const aliases = this.#aliasesOf(state);
    const zeroProps = zeroPropsOf(start, this.#file);
    if (zeroProps.size > 0) return drawsZeroPropsInJsx(aliases, zeroProps, successFlags, this.#file) ? LOOKS_ZERO : null;
    if (start?.type !== "Literal" || !isNullish(start)) return null;
    const refs = readReferences(aliases.vars, this.#owner);
    if (refs.length === 0 || isNullTold(aliases, refs, this.#file)) return null;
    const kind = jsxPlaceholderKind(aliases, successFlags, this.#file);
    return kind === "zero" ? LOOKS_ZERO : kind === "blank" ? LOOKS_BLANK : null;
  }
}

function finding(node: Node, { setter, state }: Pick<Store, "setter" | "state">, shown: string, { better }: Pick<Answer, "better">): Finding {
  return { node, messageId: "droppedFailure", data: { state: state.name, shown, better: better(`${setter.name}Failed`) } };
}

function hookFinding(node: Node, { setter, state }: Pick<Store, "setter" | "state">, { better }: Pick<Answer, "better">): Finding {
  return { node, messageId: "hookDroppedFailure", data: { state: state.name, better: better(`${setter.name}Failed`) } };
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

// What a condition is about, and whether it says that this is there: `x`, `!x`, `x !== null`, `null !== x`.
function presence(node: Node): { readonly isThere: boolean; readonly value: Node } {
  const test = unwrapChain(node);
  if (test.type === "UnaryExpression" && test.operator === "!") {
    const inner = presence(test.argument);
    return { isThere: !inner.isThere, value: inner.value };
  }
  if (test.type === "BinaryExpression" && /^[!=]==?$/u.test(test.operator)) {
    if (isNullish(test.right)) return { isThere: test.operator.startsWith("!"), value: unwrapChain(test.left) };
    if (isNullish(test.left)) return { isThere: test.operator.startsWith("!"), value: unwrapChain(test.right) };
  }
  return { isThere: true, value: test };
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

function emptyMemberPaths(node: Condition): readonly string[] {
  const { no, test, yes } = branches(node);
  return operands(test, "||").flatMap((part) => operands(part, "&&")).flatMap((part) => {
    const isCompared = part.type === "BinaryExpression" && part.right.type === "Literal" && part.right.value === 0;
    const { isThere, value } = isCompared ? { isThere: !part.operator.startsWith("="), value: unwrapChain(part.left) } : presence(part);
    const path = value.type === "MemberExpression" && getPropertyName(value) === "length" ? memberPathOf(value.object) : null;
    return path !== null && drawsElement(isThere ? no : yes) ? [path] : [];
  });
}

function memberPathOf(input: Node): string | null {
  const expr = unwrapChain(input);
  if (expr.type !== "MemberExpression" || expr.computed) return null;
  const obj = unwrapChain(expr.object);
  const prop = getPropertyName(expr);
  return obj.type === "Identifier" && prop !== null ? `${obj.name}.${prop}` : null;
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
  const outer = outerExpression(identifier);
  const [, use, both] = ancestors(outer);
  if (/^(?:ArrayExpression|ArrayPattern|MemberExpression)$/u.test(use?.type ?? "") || isZeroConditionalUse(outer, use)) return true;
  if (both?.type !== "LogicalExpression" || both.operator !== "||" || both.right.type !== "BinaryExpression") return false;
  const left = unwrapChain(both.right.left);
  return both.right.operator.startsWith("=") && both.right.right.type === "Literal" && both.right.right.value === 0 &&
    getPropertyName(left) === "length" && rootIdentifier(left)?.name === identifier.name;
}

function isZeroLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "Literal" && expr.value === 0;
}

function isZeroConditionalUse(outer: Node, use: Node | undefined): boolean {
  if (use?.type === "ConditionalExpression" && use.test === outer) return isZeroLiteral(use.alternate);
  if (use?.type !== "BinaryExpression" && use?.type !== "UnaryExpression") return false;
  const cond = parentOf(use);
  if (cond?.type !== "ConditionalExpression" || cond.test !== use) return false;
  const { isThere } = presence(use);
  return isZeroLiteral(isThere ? cond.alternate : cond.consequent);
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
  if (node === null || node.type === "ConditionalExpression" || node.type === "LogicalExpression" || node.type === "IfStatement" ||
    (node.type === "BlockStatement" && node.body.some((stmt) => stmt.type === "IfStatement" && drawsElement(stmt.consequent) && !saysLoading(stmt.consequent)))) {
    return false;
  }
  if (node.type === "JSXAttribute") {
    if (node.name.name === "aria-busy") return isTrueBusy(node.value);
    if (node.name.name !== "label") return node.name.name === "className" && some(node, (part) => part.type === "Literal" && LOADING_NAME.test(words(String(part.value))));
  }
  const name = node.type === "JSXIdentifier" ? node.name : node.type === "MemberExpression" ? getPropertyName(node) : node.type === "Literal" ? /^[\w.-]+$/u.exec(String(node.value))?.[0] : null;
  if (LOADING_NAME.test(words(name ?? "")) || ((node.type === "JSXText" || node.type === "Literal") && LOADING_TEXT.test(String(node.value)))) return true;
  return forEachOwnAstChild(node, saysLoading);
}

function isTrueBusy(value: Node | null): boolean {
  if (value === null) return true;
  const expr = value.type === "JSXExpressionContainer" ? unwrapExpression(value.expression) : value;
  return expr.type === "Literal" && (expr.value === true || expr.value === "true");
}

// Read references of aliases, ignoring the hook's own return statement so caller checks decide null handling.
function readReferences(aliases: ReadonlySet<TsVariable>, owner: FunctionNode) {
  const isHook = hookNameOf(owner) !== null && !drawsElement(owner);
  return [...aliases].flatMap((variable) => variable.references.filter((ref) =>
    ref.isRead() && !(isHook && contains(owner, ref.identifier) && isReturnedExpr(ref.identifier, owner))));
}

function isReturnedExpr(node: Node, owner: FunctionNode): boolean {
  const ret = ancestors(node).find((anc) => anc.type === "ReturnStatement" || functionNode(anc) !== null);
  return ret?.type === "ReturnStatement" && enclosingFunction(ret) === owner;
}

function hookNameOf(fn: FunctionNode): string | null {
  if (fn.type === "FunctionDeclaration" && fn.id !== null) return HOOK_NAME.test(fn.id.name) ? fn.id.name : null;
  const parent = parentOf(fn);
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier") return HOOK_NAME.test(parent.id.name) ? parent.id.name : null;
  return null;
}

function isExportedHook(fn: FunctionNode, file: LoadFile): boolean {
  const name = hookNameOf(fn);
  if (name === null || drawsElement(fn)) return false;
  const decl = fn.type === "FunctionDeclaration" ? fn : parentOf(parentOf(fn) ?? fn);
  const outer = decl === null ? null : parentOf(decl);
  if (outer?.type === "ExportNamedDeclaration" || outer?.type === "ExportDefaultDeclaration") return true;
  return file.source.ast.body.some((stmt) =>
    (stmt.type === "ExportNamedDeclaration" && stmt.specifiers.some((spec) => spec.local.type === "Identifier" && spec.local.name === name)) ||
    (stmt.type === "ExportDefaultDeclaration" && stmt.declaration.type === "Identifier" && stmt.declaration.name === name));
}

function hookHasFailureChannel(fn: FunctionNode, file: LoadFile): boolean {
  const hasCallbackOrStream = fn.params.some((param) => some(param, (node) => node.type === "Identifier" && FAILURE_CALLBACK.test(node.name))) ||
    some(fn, (node) => (node.type === "NewExpression" && node.callee.type === "Identifier" && STREAM_CONSTRUCTOR.test(node.callee.name)) ||
      (node.type === "CallExpression" && calledName(node.callee) === "getUserMedia"));
  if (hasCallbackOrStream) return true;
  for (const store of file.stores.values()) {
    if (!contains(fn, store.call)) continue;
    const val = unwrapExpression(store.value);
    const hasFailureStore = HOOK_FAILURE_NAME.test(words(store.state.name)) ||
      (val.type === "Literal" && typeof val.value === "string" && FAILURE_LITERAL.test(val.value)) ||
      (val.type === "ObjectExpression" && val.properties.some((prop) => prop.type === "Property" && HOOK_FAILURE_NAME.test(words(getPropertyName(prop) ?? ""))));
    if (hasFailureStore) return true;
  }
  return ownReturnValues(fn, file).some((expr) => expr.type === "ObjectExpression" &&
    expr.properties.some((prop) => prop.type === "Property" && HOOK_FAILURE_NAME.test(words(getPropertyName(prop) ?? ""))));
}

function ownReturnValues(fn: FunctionNode, file: LoadFile): readonly Node[] {
  if (fn.body === null) return [];
  if (fn.body.type !== "BlockStatement") return [unwrapMemoValue(fn.body, file)];
  const values: Node[] = [];
  for (const node of file.nodes) {
    if (node.type === "ReturnStatement" && node.argument !== null && contains(fn, node) && enclosingFunction(node) === fn) {
      values.push(unwrapMemoValue(node.argument, file));
    }
  }
  return values;
}

function unwrapMemoValue(input: Node, file: LoadFile): Node {
  const expr = unwrapExpression(input);
  if (expr.type !== "CallExpression" || !reactHook(file.source, expr.callee, "useMemo")) return expr;
  const cb = functionNode(unwrapExpression(expr.arguments[0] ?? expr));
  if (cb?.body === null || cb === null) return expr;
  if (cb.body.type !== "BlockStatement") return unwrapExpression(cb.body);
  const last = cb.body.body.findLast((stmt) => stmt.type === "ReturnStatement" && stmt.argument !== null);
  return last?.type === "ReturnStatement" && last.argument !== null ? unwrapExpression(last.argument) : expr;
}

function isHookStartAllowed(start: Node | undefined, file: LoadFile): boolean {
  if (start === undefined) return true;
  const expr = unwrapExpression(start);
  return isNullish(expr) || file.isEmpty(expr) || zeroPropsOf(expr, file).size > 0;
}

function hookReturnInfo(fn: FunctionNode, aliases: AliasSet, file: LoadFile): { readonly isReturned: boolean; readonly fallsBackToParam: boolean } {
  const params = paramVariables(fn, file);
  let isReturned = false;
  let fallsBackToParam = false;
  let hasParamOnlyReturn = false;
  for (const expr of ownReturnValues(fn, file)) {
    if (referencesAny(expr, aliases.vars, file)) {
      isReturned = true;
      if (exprFallsBackToParam(expr, aliases.vars, params, file)) fallsBackToParam = true;
    } else if (referencesAny(expr, params, file)) {
      hasParamOnlyReturn = true;
    }
  }
  return { isReturned, fallsBackToParam: fallsBackToParam || (isReturned && hasParamOnlyReturn) };
}

function paramVariables(fn: FunctionNode, file: LoadFile): ReadonlySet<TsVariable> {
  const vars = new Set<TsVariable>();
  for (const variable of file.source.getDeclaredVariables(fn) as TsVariable[]) {
    if (fn.params.some((param) => variable.identifiers.some((id) => contains(param, id)))) vars.add(variable);
  }
  for (let pass = 0; pass < MAX_ALIAS_PASSES; pass += 1) {
    const before = vars.size;
    for (const node of file.nodes) {
      if (node.type !== "VariableDeclarator" || node.init === null || !contains(fn, node) || enclosingFunction(node) !== fn || !isParamDerivedExpr(node.init, vars, file)) continue;
      for (const declared of file.source.getDeclaredVariables(node) as TsVariable[]) vars.add(declared);
    }
    if (vars.size === before) break;
  }
  return vars;
}

function isParamDerivedExpr(input: Node, params: ReadonlySet<TsVariable>, file: LoadFile): boolean {
  const expr = unwrapChain(unwrapMemoValue(input, file));
  if (expr.type !== "Identifier" && expr.type !== "MemberExpression") return false;
  const root = rootIdentifier(expr);
  return root !== null && params.has(file.variable(root) as TsVariable);
}

function exprFallsBackToParam(expr: Node, targets: ReadonlySet<TsVariable>, params: ReadonlySet<TsVariable>, file: LoadFile): boolean {
  const node = unwrapExpression(expr);
  if (node.type === "ConditionalExpression") {
    const inConsequent = referencesAny(node.consequent, targets, file);
    const other = inConsequent ? node.alternate : node.consequent;
    return referencesAny(other, params, file);
  }
  if (node.type === "LogicalExpression" && (node.operator === "??" || node.operator === "||")) {
    return referencesAny(node.left, targets, file) && referencesAny(node.right, params, file);
  }
  if (node.type === "ObjectExpression") {
    return node.properties.some((prop) => prop.type === "Property" && exprFallsBackToParam(prop.value, targets, params, file));
  }
  if (node.type === "ArrayExpression") {
    return node.elements.some((el) => el !== null && exprFallsBackToParam(el, targets, params, file));
  }
  return false;
}

function referencesAny(node: Node, targets: ReadonlySet<TsVariable>, file: LoadFile): boolean {
  return someValue(node, (part) => part.type === "Identifier" && targets.has(file.variable(part) as TsVariable));
}

function computeAliases(state: TsVariable, owner: FunctionNode, file: LoadFile): AliasSet {
  const tracked = new Set<TsVariable>([state]);
  const members: MemberAlias[] = [];
  if (hookNameOf(owner) !== null && !drawsElement(owner) && !hookHasFailureChannel(owner, file)) {
    const bound = callerHookBindings(owner, state, file);
    for (const callerVar of bound.vars) tracked.add(callerVar);
    members.push(...bound.members);
  }
  const aliasSet: AliasSet = { vars: tracked, members };
  for (let pass = 0; pass < MAX_ALIAS_PASSES; pass += 1) {
    const before = tracked.size;
    for (const node of file.nodes) {
      if (node.type !== "VariableDeclarator" || node.id.type !== "Identifier" || node.init === null || !preservesNullish(node.init, aliasSet, file)) continue;
      const declared = file.variable(node.id);
      if (declared !== null) tracked.add(declared);
    }
    if (tracked.size === before) break;
  }
  return aliasSet;
}

function matchesAlias(node: Node, aliases: AliasSet, file: LoadFile): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") return aliases.vars.has(file.variable(expr) as TsVariable);
  if (expr.type !== "MemberExpression" || expr.computed) return false;
  const obj = unwrapChain(expr.object);
  const prop = getPropertyName(expr);
  return obj.type === "Identifier" && prop !== null && aliases.members.some((m) => m.object === file.variable(obj) && m.prop === prop);
}

function preservesNullish(input: Node, aliases: AliasSet, file: LoadFile): boolean {
  const init = unwrapExpression(input);
  if (matchesAlias(init, aliases, file)) return true;
  if (init.type === "ConditionalExpression") return conditionalPreservesNull(init, aliases, file);
  if (init.type !== "CallExpression" || !reactHook(file.source, init.callee, "useMemo")) return false;
  const cb = functionNode(unwrapExpression(init.arguments[0] ?? init));
  if (cb?.body === null || cb === null) return false;
  if (cb.body.type !== "BlockStatement") return preservesNullish(cb.body, aliases, file);
  return cb.body.body.some((stmt) => stmt.type === "IfStatement" && returnsNullish(stmt.consequent) && isMissingCheck(stmt.test, aliases, file));
}

function conditionalPreservesNull(node: ESTree.ConditionalExpression, aliases: AliasSet, file: LoadFile): boolean {
  const { isThere, value } = presence(node.test);
  if (!matchesAlias(value, aliases, file)) return false;
  return isThere ? isNullish(node.alternate) : isNullish(node.consequent);
}

function isMissingCheck(test: Node, aliases: AliasSet, file: LoadFile): boolean {
  return operands(test, "||").some((part) => {
    const { isThere, value } = presence(part);
    return !isThere && matchesAlias(value, aliases, file);
  });
}

function returnsNullish(stmt: Node): boolean {
  if (stmt.type === "ReturnStatement") return stmt.argument === null || isNullish(stmt.argument);
  if (stmt.type === "BlockStatement" && stmt.body.length === 1) return returnsNullish(stmt.body[0] as Node);
  return false;
}

function callerHookBindings(hook: FunctionNode, state: TsVariable, file: LoadFile): { readonly vars: readonly TsVariable[]; readonly members: readonly MemberAlias[] } {
  const hookVar = hookVariableOf(hook, file);
  if (hookVar === null) return { vars: [], members: [] };
  const shape = returnShapeOf(hook, state, file);
  const vars: TsVariable[] = [];
  const members: MemberAlias[] = [];
  for (const node of file.nodes) {
    if (node.type !== "VariableDeclarator" || node.init === null) continue;
    const call = unwrapExpression(node.init);
    if (call.type === "CallExpression" && call.callee.type === "Identifier" && file.variable(call.callee) === hookVar) {
      collectPatternBindings(node.id, shape, file, { members, vars });
    }
  }
  return { members, vars };
}

function hookVariableOf(fn: FunctionNode, file: LoadFile): TsVariable | null {
  if (fn.type === "FunctionDeclaration" && fn.id !== null) return file.variable(fn.id) ?? (file.source.getDeclaredVariables(fn)[0] as TsVariable | undefined) ?? null;
  const parent = parentOf(fn);
  return parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" ? file.variable(parent.id) : null;
}

function returnShapeOf(hook: FunctionNode, state: TsVariable, file: LoadFile) {
  const returned = ownReturnValues(hook, file);
  const direct = returned.some((expr) => directReturnOf(expr, state, file));
  const props = new Set<string>();
  const indices = new Set<number>();
  for (const expr of returned) {
    if (expr.type === "ObjectExpression") collectObjectReturnProps(expr, state, file, props);
    else if (expr.type === "ArrayExpression") collectArrayReturnIndices(expr, state, file, indices);
  }
  return { direct, props, indices };
}

function collectObjectReturnProps(expr: ESTree.ObjectExpression, state: TsVariable, file: LoadFile, props: Set<string>): void {
  for (const prop of expr.properties) {
    const key = prop.type === "Property" ? getPropertyName(prop) : null;
    if (prop.type === "Property" && key !== null && directReturnOf(prop.value, state, file)) props.add(key);
  }
}

function collectArrayReturnIndices(expr: ESTree.ArrayExpression, state: TsVariable, file: LoadFile, indices: Set<number>): void {
  expr.elements.forEach((el, idx) => {
    if (el !== null && directReturnOf(el, state, file)) indices.add(idx);
  });
}

function directReturnOf(expr: Node, state: TsVariable, file: LoadFile): boolean {
  const node = unwrapExpression(expr);
  if (node.type === "Identifier") return file.variable(node) === state;
  if (node.type === "ConditionalExpression") {
    return (directReturnOf(node.consequent, state, file) && isNullish(node.alternate)) ||
      (directReturnOf(node.alternate, state, file) && isNullish(node.consequent));
  }
  return false;
}

function collectPatternBindings(
  pattern: Node,
  shape: { readonly direct: boolean; readonly props: ReadonlySet<string>; readonly indices: ReadonlySet<number> },
  file: LoadFile,
  out: { readonly vars: TsVariable[]; readonly members: MemberAlias[] },
): void {
  if (pattern.type === "Identifier") {
    const variable = file.variable(pattern);
    if (variable === null) return;
    if (shape.direct) out.vars.push(variable);
    for (const prop of shape.props) out.members.push({ object: variable, prop });
  } else if (pattern.type === "ObjectPattern") {
    collectObjectPatternBindings(pattern.properties, shape.props, file, out.vars);
  } else if (pattern.type === "ArrayPattern") {
    collectArrayPatternBindings(pattern.elements, shape.indices, file, out.vars);
  }
}

function collectObjectPatternBindings(properties: readonly Node[], props: ReadonlySet<string>, file: LoadFile, vars: TsVariable[]): void {
  for (const prop of properties) {
    if (prop.type !== "Property") continue;
    const target = prop.value.type === "AssignmentPattern" ? prop.value.left : prop.value;
    const key = getPropertyName(prop);
    if (target.type === "Identifier" && key !== null && props.has(key)) {
      const variable = file.variable(target);
      if (variable !== null) vars.push(variable);
    }
  }
}

function collectArrayPatternBindings(elements: readonly (Node | null)[], indices: ReadonlySet<number>, file: LoadFile, vars: TsVariable[]): void {
  elements.forEach((el, idx) => {
    const target = el?.type === "AssignmentPattern" ? el.left : el;
    if (target?.type === "Identifier" && indices.has(idx)) {
      const variable = file.variable(target);
      if (variable !== null) vars.push(variable);
    }
  });
}

function asksAgainForEffect(owner: FunctionNode, effects: readonly ESTree.CallExpression[], reached: ReadonlySet<FunctionNode>, file: LoadFile): boolean {
  const currentEffects = new Set(effects);
  const otherEffects = file.effects.filter((effect) => contains(owner, effect) && !currentEffects.has(effect));
  const effectDeps = new Set(effects.flatMap((effect) => effectDepVariables(effect, file)));
  return file.nodes.some((node) => {
    if (node.type !== "CallExpression" || !contains(owner, node) || !ASKS_AGAIN.test(words(calledName(node.callee) ?? ""))) return false;
    const fn = enclosingFunction(node);
    if (fn !== null && reached.has(fn)) return true;
    const other = otherEffects.find((candidate) => contains(candidate, node));
    if (other === undefined) return true;
    return !startsWithEarlyReturn(other) && file.storesIn([other.range]).some(({ state }) => effectDeps.has(state));
  });
}

function effectDepVariables(effect: ESTree.CallExpression, file: LoadFile): readonly TsVariable[] {
  const deps = effect.arguments[1];
  if (deps?.type !== "ArrayExpression") return [];
  const vars: TsVariable[] = [];
  for (const el of deps.elements) {
    const variable = el?.type === "Identifier" ? file.variable(el) : null;
    if (variable !== null) vars.push(variable);
  }
  return vars;
}

function startsWithEarlyReturn(effect: ESTree.CallExpression): boolean {
  const cb = functionNode(unwrapExpression(effect.arguments[0] ?? effect));
  if (cb?.body?.type !== "BlockStatement") return false;
  const first = cb.body.body[0];
  return first?.type === "IfStatement" && first.alternate === null && unconditionallyTerminates(first.consequent);
}

function hasLoadingFlag(owner: FunctionNode, file: LoadFile): boolean {
  for (const store of file.stores.values()) {
    if (contains(owner, store.call) && booleanOf(store.start) !== null && FLAG.test(words(store.state.name))) return true;
  }
  return false;
}

function isEmptyOrNullStart(start: Node | undefined, file: LoadFile): boolean {
  return start !== undefined && (file.isEmpty(start) || isNullish(start) || zeroPropsOf(start, file).size > 0);
}

// Properties initialized to numeric zero on a zero/empty-only state object (inline or same-file const).
function zeroPropsOf(start: Node | undefined, file: LoadFile): ReadonlySet<string> {
  if (start === undefined) return new Set();
  const expr = unwrapExpression(start);
  const resolved = expr.type === "Identifier" ? initOf(file.variable(expr)) : expr;
  if (resolved?.type !== "ObjectExpression" || resolved.properties.length === 0) return new Set();
  const zeros = new Set<string>();
  for (const entry of resolved.properties) {
    if (entry.type !== "Property") return new Set();
    const key = getPropertyName(entry);
    if (key === null || HOOK_FAILURE_NAME.test(words(key))) return new Set();
    const val = unwrapExpression(entry.value);
    if (isZeroLiteral(val)) zeros.add(key);
    else if (!isEmptyObjectField(val, file)) return new Set();
  }
  return zeros;
}

function isEmptyObjectField(val: Node, file: LoadFile): boolean {
  return isNullish(val) || file.isEmpty(val) || (val.type === "Literal" && (val.value === "" || val.value === false));
}

function drawsZeroPropsInJsx(
  aliases: AliasSet,
  zeroProps: ReadonlySet<string>,
  successFlags: ReadonlySet<TsVariable>,
  file: LoadFile,
): boolean {
  const flags = presenceFlagMap(aliases, successFlags, file);
  return file.nodes.some((node) => {
    if (node.type !== "MemberExpression" || node.computed) return false;
    const prop = getPropertyName(node);
    if (prop === null || !zeroProps.has(prop) || !matchesAlias(node.object, aliases, file)) return false;
    return !isGuardedByTruthy(node, aliases, flags, file) && isValueRenderedInJsx(node, normalizedText(node, file), file);
  });
}

function withTryCatchAdvice(branch: ESTree.IfStatement, answer: Answer, file: LoadFile, isHook: boolean): Answer {
  const fn = enclosingFunction(branch);
  const tryStmt = ancestors(branch).find((anc) => anc === fn || (anc.type === "TryStatement" && anc.handler !== null && contains(anc.block, branch)));
  if (tryStmt?.type !== "TryStatement" || tryStmt.handler === null || file.reports([tryStmt.handler.range])) return answer;
  const untested = UNTESTED.test(file.source.getText(tryStmt.block));
  if (!untested && !isHook) return answer;
  const refused = untested ? REFUSED : "";
  return { ...answer, better: (name) => `${answer.better(name)} here and \`${name}(true)\` in the \`catch\`${refused}` };
}

function jsxPlaceholderKind(aliases: AliasSet, successFlags: ReadonlySet<TsVariable>, file: LoadFile): FallbackKind | null {
  const sources = optionalPropSources(aliases, file);
  const flags = presenceFlagMap(aliases, successFlags, file);
  const vars = new Map<TsVariable, FallbackKind>();
  let foundBlank = false;
  for (const node of file.nodes) {
    const kind = placeholderFallbackKind(node, sources, aliases, file);
    if (kind === null || isGuardedByTruthy(node, aliases, flags, file)) continue;
    if (isValueRenderedInJsx(node, normalizedText(node, file), file)) {
      if (kind === "zero") return "zero";
      foundBlank = true;
    } else {
      const declared = declaredVarOf(node, file);
      if (declared !== null) vars.set(declared, kind);
    }
  }
  return renderedPlaceholderVarKind(vars, aliases, flags, file) ?? (foundBlank ? "blank" : null);
}

function renderedPlaceholderVarKind(
  vars: ReadonlyMap<TsVariable, FallbackKind>,
  aliases: AliasSet,
  flags: ReadonlyMap<TsVariable, boolean>,
  file: LoadFile,
): FallbackKind | null {
  let foundBlank = false;
  for (const [variable, kind] of vars) {
    const rendered = variable.references.some((ref) =>
      ref.isRead() && !isGuardedByTruthy(ref.identifier, aliases, flags, file) && isValueRenderedInJsx(ref.identifier, variable.name, file));
    if (!rendered) continue;
    if (kind === "zero") return "zero";
    foundBlank = true;
  }
  return foundBlank ? "blank" : null;
}

function optionalPropSources(aliases: AliasSet, file: LoadFile): ReadonlySet<TsVariable> {
  const sources = new Set<TsVariable>(aliases.vars);
  for (let pass = 0; pass < MAX_ALIAS_PASSES; pass += 1) {
    const before = sources.size;
    for (const node of file.nodes) {
      if (node.type !== "VariableDeclarator" || node.id.type !== "Identifier" || node.init === null || !isOptionalMember(node.init)) continue;
      const root = rootIdentifier(unwrapChain(node.init));
      const declared = root !== null && sources.has(file.variable(root) as TsVariable) ? file.variable(node.id) : null;
      if (declared !== null) sources.add(declared);
    }
    if (sources.size === before) break;
  }
  return sources;
}

function declaredVarOf(node: Node, file: LoadFile): TsVariable | null {
  const parent = parentOf(node);
  return parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" && parent.init === node ? file.variable(parent.id) : null;
}

function isOptionalMember(input: Node): boolean {
  const expr = unwrapExpression(input);
  if (expr.type === "ChainExpression") return true;
  const inner = unwrapChain(expr);
  return (inner.type === "MemberExpression" || inner.type === "CallExpression") && inner.optional === true;
}

function placeholderFallbackKind(node: Node, sources: ReadonlySet<TsVariable>, aliases: AliasSet, file: LoadFile): FallbackKind | null {
  if (node.type === "LogicalExpression" && (node.operator === "??" || node.operator === "||")) {
    const kind = placeholderLiteralKind(node.right);
    return kind !== null && matchesPlaceholderSource(node.left, sources, aliases, file) ? kind : null;
  }
  if (node.type === "ConditionalExpression") {
    const { isThere, value } = presence(node.test);
    if (!sources.has(file.variable(value) as TsVariable) && !matchesAlias(value, aliases, file)) return null;
    return placeholderLiteralKind(isThere ? node.alternate : node.consequent);
  }
  return null;
}

function matchesPlaceholderSource(leftNode: Node, sources: ReadonlySet<TsVariable>, aliases: AliasSet, file: LoadFile): boolean {
  const left = unwrapChain(leftNode);
  if (left.type === "LogicalExpression") return false;
  if (left.type === "Identifier" && sources.has(file.variable(left) as TsVariable)) return true;
  if (!isOptionalMember(leftNode)) return false;
  const root = rootIdentifier(left);
  return (root !== null && sources.has(file.variable(root) as TsVariable)) || matchesAlias(left, aliases, file);
}

function placeholderLiteralKind(node: Node): FallbackKind | null {
  const expr = unwrapExpression(node);
  if (expr.type !== "Literal") return null;
  if (expr.value === 0) return "zero";
  if (typeof expr.value !== "string") return null;
  if (ZERO_TEXT.test(expr.value)) return "zero";
  return BLANK_TEXT.test(expr.value) ? "blank" : null;
}

// Whether a value is actually rendered in JSX (not only tested in a condition, passed to a non-rendering method, or gated behind a positivity check or zero exit).
function isValueRenderedInJsx(node: Node, selfKey: string, file: LoadFile): boolean {
  const path = ancestors(node);
  let inJsx = false;
  for (let i = 1; i < path.length; i += 1) {
    const anc = path[i] as Node;
    const child = path[i - 1] as Node;
    if (functionNode(anc) !== null) break;
    const gated = isConditionTestChild(anc, child) || isNonRenderingCallArg(anc, child) ||
      isGuardedPositive(anc, child, selfKey, file) || (anc.type === "BlockStatement" && hasEarlierZeroExit(anc, child, selfKey, file));
    if (gated) return false;
    if (anc.type === "JSXExpressionContainer") inJsx = true;
  }
  return inJsx;
}

function isNonRenderingCallArg(parent: Node, child: Node): boolean {
  return parent.type === "CallExpression" && parent.arguments.some((arg) => arg === child) &&
    NON_RENDERING_CALL.test(calledName(parent.callee) ?? "");
}

function isConditionTestChild(parent: Node, child: Node): boolean {
  return (parent.type === "LogicalExpression" && parent.left === child) ||
    (parent.type === "ConditionalExpression" && parent.test === child) ||
    (parent.type === "BinaryExpression" && COMPARISON_OP.test(parent.operator)) ||
    (parent.type === "UnaryExpression" && parent.operator === "!");
}

function isGuardedPositive(parent: Node, child: Node, selfKey: string, file: LoadFile): boolean {
  if (parent.type === "LogicalExpression" && parent.operator === "&&" && parent.right === child) return testsPositive(parent.left, selfKey, file);
  if (parent.type === "ConditionalExpression") {
    if (parent.consequent === child) return testsPositive(parent.test, selfKey, file);
    if (parent.alternate === child) return testsZeroOrFalsy(parent.test, selfKey, file);
  }
  return false;
}

function testsPositive(test: Node, selfKey: string, file: LoadFile): boolean {
  return operands(test, "&&").some((part) => {
    const expr = unwrapExpression(part);
    if (matchesSelfKey(expr, selfKey, file)) return true;
    if (expr.type === "CallExpression" && calledName(expr.callee) === "Boolean" && expr.arguments[0] !== undefined) {
      return matchesSelfKey(expr.arguments[0], selfKey, file);
    }
    return expr.type === "BinaryExpression" && isPositiveComparison(expr, selfKey, file);
  });
}

function isPositiveComparison(expr: { readonly left: Node; readonly operator: string; readonly right: Node }, selfKey: string, file: LoadFile): boolean {
  if (matchesSelfKey(expr.left, selfKey, file)) {
    return ((expr.operator === ">" || expr.operator.startsWith("!=")) && isZeroLiteral(expr.right)) ||
      (expr.operator === ">=" && expr.right.type === "Literal" && typeof expr.right.value === "number" && expr.right.value > 0);
  }
  return matchesSelfKey(expr.right, selfKey, file) && (expr.operator === "<" || expr.operator.startsWith("!=")) && isZeroLiteral(expr.left);
}

function hasEarlierZeroExit(block: ESTree.BlockStatement, child: Node, selfKey: string, file: LoadFile): boolean {
  for (const stmt of block.body) {
    if (stmt === child) return false;
    if (stmt.type === "IfStatement" && unconditionallyTerminates(stmt.consequent) && testsZeroOrFalsy(stmt.test, selfKey, file)) return true;
  }
  return false;
}

function testsZeroOrFalsy(test: Node, selfKey: string, file: LoadFile): boolean {
  return operands(test, "||").some((part) => {
    const expr = unwrapExpression(part);
    if (expr.type === "UnaryExpression" && expr.operator === "!" && matchesSelfKey(expr.argument, selfKey, file)) return true;
    return expr.type === "BinaryExpression" && isZeroOrNonPositiveComparison(expr, selfKey, file);
  });
}

function isZeroOrNonPositiveComparison(expr: { readonly left: Node; readonly operator: string; readonly right: Node }, selfKey: string, file: LoadFile): boolean {
  if (matchesSelfKey(expr.left, selfKey, file)) {
    return ((expr.operator.startsWith("=") || expr.operator === "<=") && isZeroLiteral(expr.right)) ||
      (expr.operator === "<" && expr.right.type === "Literal" && typeof expr.right.value === "number" && expr.right.value <= 1);
  }
  return matchesSelfKey(expr.right, selfKey, file) && (expr.operator.startsWith("=") || expr.operator === ">=") && isZeroLiteral(expr.left);
}

function matchesSelfKey(node: Node, selfKey: string, file: LoadFile): boolean {
  return normalizedText(node, file) === normalizeKeyText(selfKey);
}

function normalizedText(node: Node, file: LoadFile): string {
  return normalizeKeyText(file.source.getText(unwrapChain(node)));
}

function normalizeKeyText(text: string): string {
  return text.replace(/^\((.*)\)$/su, "$1").trim();
}

// Whether a node is only reached when one of `aliases` is already truthy (guarded by `data &&`, `data ? ... :`, or early `if (!data) return`), walking through inline render callbacks.
function isGuardedByTruthy(node: Node, aliases: AliasSet, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean {
  const path = ancestors(node);
  for (let i = 1; i < path.length; i += 1) {
    const anc = path[i] as Node;
    const child = path[i - 1] as Node;
    if (functionNode(anc) !== null && enclosingFunction(anc) === null) return false;
    if (ancGuardsTruthy(anc, child, aliases, flags, file) || (anc.type === "BlockStatement" && hasEarlierMissingExit(anc, child, aliases, flags, file))) return true;
  }
  return false;
}

function ancGuardsTruthy(anc: Node, child: Node, aliases: AliasSet, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean {
  if (anc.type === "LogicalExpression" && anc.operator === "&&" && anc.right === child) return hasPresence(anc.left, true, aliases, flags, file);
  if (anc.type === "ConditionalExpression" || anc.type === "IfStatement") {
    if (anc.consequent === child) return hasPresence(anc.test, true, aliases, flags, file);
    if (anc.alternate === child) return hasMissingOr(anc.test, aliases, flags, file);
  }
  return false;
}

function hasEarlierMissingExit(block: ESTree.BlockStatement, child: Node, aliases: AliasSet, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean {
  for (const stmt of block.body) {
    if (stmt === child) return false;
    if (stmt.type === "IfStatement" && unconditionallyTerminates(stmt.consequent) && hasMissingOr(stmt.test, aliases, flags, file)) return true;
  }
  return false;
}

function hasPresence(test: Node, wanted: boolean, aliases: AliasSet, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean {
  return operands(test, "&&").some((part) => presenceOfAlias(part, aliases, flags, file) === wanted);
}

function hasMissingOr(test: Node, aliases: AliasSet, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean {
  return operands(test, "||").some((part) => !hasPositiveLoadingFlag(part, flags, file) && operands(part, "&&").some((conj) => presenceOfAlias(conj, aliases, flags, file) === false));
}

function hasPositiveLoadingFlag(expr: Node, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean {
  return operands(expr, "&&").some((part) => {
    const { isThere, value } = presence(part);
    return isThere && value.type === "Identifier" && FLAG.test(words(value.name)) && !flags.has(file.variable(value) as TsVariable);
  });
}

function presenceOfAlias(part: Node, aliases: AliasSet, flags: ReadonlyMap<TsVariable, boolean>, file: LoadFile): boolean | null {
  const { isThere: says, value } = presence(part);
  if (matchesAlias(value, aliases, file)) return says;
  const variable = file.variable(value);
  const polarity = variable === null ? undefined : flags.get(variable);
  return polarity === undefined ? null : polarity ? says : !says;
}

// Derived boolean flags (`notLoaded = !loading && data === null` -> false; `hasData = data !== null` -> true) plus success-only flags.
function presenceFlagMap(aliases: AliasSet, successFlags: ReadonlySet<TsVariable>, file: LoadFile): ReadonlyMap<TsVariable, boolean> {
  const flags = new Map<TsVariable, boolean>();
  for (const flag of successFlags) flags.set(flag, true);
  for (const node of file.nodes) {
    if (node.type !== "VariableDeclarator" || node.id.type !== "Identifier" || node.init === null || hasPositiveLoadingFlag(node.init, flags, file)) continue;
    const polarity = derivedFlagPolarity(node.init, aliases, file);
    if (polarity === null) continue;
    const variable = file.variable(node.id);
    if (variable !== null) flags.set(variable, polarity);
  }
  return flags;
}

function derivedFlagPolarity(init: Node, aliases: AliasSet, file: LoadFile): boolean | null {
  const parts = operands(init, "&&");
  for (const part of parts) {
    const expr = unwrapExpression(part);
    if (expr.type === "CallExpression" && calledName(expr.callee) === "Boolean" && expr.arguments[0] !== undefined && matchesAlias(expr.arguments[0], aliases, file)) return true;
    const { isThere, value } = presence(part);
    if (matchesAlias(value, aliases, file)) return isThere;
  }
  return null;
}

// Whether null is handled by a non-loading JSX branch or passed directly to a child/function.
function isNullTold(aliases: AliasSet, refs: readonly { readonly identifier: Node }[], file: LoadFile): boolean {
  const passedDirectly = refs.some(({ identifier }) => {
    const outer = outerExpression(identifier);
    const parent = parentOf(outer);
    return parent?.type === "JSXExpressionContainer" || (parent?.type === "CallExpression" && parent.arguments.some((arg) => arg === outer));
  });
  if (passedDirectly) return true;
  const flags = presenceFlagMap(aliases, new Set(), file);
  return file.conditions.some((node) => {
    const { no, test, yes } = branches(node);
    const saysAnd = operands(test, "&&").map((part) => presenceOfAlias(part, aliases, flags, file));
    const toldByAnd = (!hasPositiveLoadingFlag(test, flags, file) && saysAnd.includes(false) && drawsElement(yes) && !saysLoading(yes)) ||
      (saysAnd.includes(true) && drawsElement(no) && !saysLoading(no));
    if (toldByAnd) return true;
    const orParts = operands(test, "||");
    return orParts.length > 1 && orParts.some((part) => presenceOfAlias(part, aliases, flags, file) === false) && !isEmptyOrZeroLength(test) && drawsElement(yes) && !saysLoading(yes);
  });
}

function isEmptyOrZeroLength(test: Node): boolean {
  return test.type === "LogicalExpression" && test.operator === "||" && test.right.type === "BinaryExpression" &&
    test.right.operator.startsWith("=") && isZeroLiteral(test.right.right) &&
    /^(?:length|total)$/u.test(getPropertyName(unwrapChain(test.right.left)) ?? "");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Give a load that fails a state of its own, so the screen doesn't keep loading or look empty", url: docsUrl(NAME) },
    schema: [],
    messages: {
      droppedFailure: "If this load fails, `{{state}}` is empty and the screen {{shown}}. After any check for a cancelled load, store {{better}}, or the same in an existing failure state. Show it with a retry while there is no data.",
      hiddenFailure: "`{{helper}}` answers a failure with {{answer}}, so `{{state}}` is empty and the screen {{shown}}. {{repair}} {{better}} here after any check for a cancelled load, or the same in an existing failure state. Show it with a retry, and keep loaded data.",
      hookDroppedFailure: "If this load fails, `{{state}}` has no failure state of its own, so callers cannot tell a failed load from loading or empty data. After any check for a cancelled load, store {{better}}, or the same in an existing failure state, and return it from the hook.",
      hookHiddenFailure: "`{{helper}}` answers a failure with {{answer}}, so `{{state}}` has no failure state of its own and callers cannot tell a failed load from loading or empty data. {{repair}} {{better}} here after any check for a cancelled load, or the same in an existing failure state, and return it from the hook.",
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
