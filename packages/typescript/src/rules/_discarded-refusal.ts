/** @fileoverview _discarded-refusal — find an awaited request helper whose answer, its only sign of a refusal, nobody looks at. */

import { dirname } from "node:path";

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { forEachOwnAstChild, isErasedExpression, isFunction, parentOf, rootIdentifier, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { enclosingFunction, localValue } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { caughtRequest, isBestEffort, MUTATING_METHODS } from "./_discarded-response.js";
import { importBinding } from "./_import-binding.js";
import { memberValue, type ModuleBindings, moduleBindings, type ModuleValue, moduleValue } from "./_module-bindings.js";
import { contains, localValues } from "./_settling-helper.js";
import { findPackageRoot } from "./_shadcn-project.js";
import { type FunctionNode, patternNames } from "./_syntax-shape.js";

const NATIVE_FETCH = /^(?:(?:globalThis|self|window)\.)?fetch(?:\.bind\(\w+\))?$/u;
const MAX_NAMES = 6;
const VERDICT = /^(?:ok|success)$/u;
/** Calls that tell the user nothing. */
const SILENT_ROOTS: ReadonlySet<string> = new Set(["Array", "Boolean", "JSON", "Number", "String", "clearInterval", "clearTimeout", "console", "log", "logger"]);
const SILENT_CLASSES: ReadonlySet<string> = new Set(["AbortController", "Blob", "Date", "Error", "FormData", "Headers", "Map", "Request", "Set", "TextDecoder", "TextEncoder", "URL", "URLSearchParams"]);

const SCHEMA_READ = /^(?:parse|safeParse)$/u;
const BODY_READ = /^(?:arrayBuffer|blob|bytes|formData|json|text)$/u;
const PURE_READ = /^(?:at|endsWith|entries|every|exec|filter|find|findIndex|get|has|includes|indexOf|join|keys|map|match|slice|some|split|startsWith|test|toLowerCase|toUpperCase|trim|values)$/u;
const EMPTY_COLLECTION = /^(?:Map|Set)$/u;
const PURE_CONTAINERS = /^(?:Map|RegExp|Set)$/u;
const FAILURE_KEY = /^(?:ok|reason|success)$|(?:code|err|fail|status)/iu;
const NOT_FOUND_TEXT = /\b(?:404|not[_ ]?found)\b/iu;
const NOT_FOUND_NAME = /not_?found/iu;
/** The refusals that look like no data, the empty-collection ones, and the falsy ones. */
const NO_DATA = /^(?:`(?:null|\[\]|\{\})`|an object)/u;
const EMPTY_REFUSAL = /^(?:`(?:\[\]|\{\})`|an object)/u;
const FALSY = /^`[fnu]/u;

/** What a name stands for: null when that can't be told, undefined when nothing declares it. */
type Find = (name: Identifier) => Found | null | undefined;
/** A value with the lookup for the names in it, when that isn't just its module. */
interface Found extends ModuleValue { readonly find?: Find; }
/** What a place in a helper knows about the change. */
type Stage = "refused" | "saved" | null;
interface Helper { readonly node: FunctionNode; readonly module: ModuleBindings; readonly find: Find; }

/** `await deleteCall(id);` with more work after it, when `deleteCall` sends a change and only returns whether it was refused. */
export function discardedRefusal(statement: ESTree.ExpressionStatement, awaited: ESTree.CallExpression, filename: string, source: SourceCode) {
  const call = unwrapExpression(caughtRequest(awaited, source) ?? awaited);
  if (call.type !== "CallExpression" || call.optional || enclosingFunction(statement) === null || !goesOn(statement) || isBestEffort(statement)) return null;
  const find = namesIn(filename, source);
  const client = calledClient(call.callee, find, new Map());
  return client === null || EMPTY_REFUSAL.test(client.refusal ?? "") || !sendsChange(client, call, find) ? null : {
    messageId: client.testsStatus ? "discardedRefusal" as const : "discardedUntestedAnswer" as const,
    data: { helper: source.getText(call.callee), refusal: client.refusal ?? "" },
  };
}

/** Reads what a request helper answers for a failure that it tells nobody: null, or a value without data. */
export function failureReader(filename: string, source: SourceCode) {
  const find = namesIn(filename, source);
  const clients = new Map<FunctionNode, Client | null>();
  return (request: Node): { readonly answer: string; readonly helper: string } | null => {
    const call = plain(request);
    const client = call.type === "CallExpression" ? calledClient(call.callee, find, clients) : null;
    return call.type !== "CallExpression" || client?.refusal == null || client.knowsMissing || !NO_DATA.test(client.refusal) ? null
      : { answer: client.refusal, helper: source.getText(call.callee) };
  };
}

function namesIn(filename: string, source: SourceCode): Find {
  const packageRoot = findPackageRoot(dirname(filename)) ?? dirname(filename);
  const module = moduleBindings({ path: filename, packageRoot, program: source.ast, text: source.text });
  const find: Find = (name) => {
    if (importBinding(source, name) !== null) return moduleValue(module, name.name);
    const node = localValue(source, name);
    return node !== null ? { node, module, find } : (findVariable(source.getScope(name), name.name)?.defs.length ?? 0) > 0 ? null : undefined;
  };
  return find;
}

function goesOn(statement: Node): boolean {
  const calls = (node: Node) => contains(node, ({ type }) => type === "CallExpression");
  let child = statement;
  for (let parent = parentOf(child); parent !== null && !isFunction(parent); parent = parentOf(child)) {
    if (parent.type === "TryStatement" && parent.finalizer !== null && parent.finalizer !== child && calls(parent.finalizer)) return true;
    const list: readonly Node[] = parent.type === "BlockStatement" ? parent.body : parent.type === "SwitchCase" ? parent.consequent : [];
    const next = list.slice(list.indexOf(child) + 1).find((node) => calls(node) || unconditionallyTerminates(node));
    if (next !== undefined) return calls(next);
    child = parent;
  }
  return false;
}

// A `.catch` after a request doesn't change what the request answers to a refusal.
function plain(input: Node): Node {
  const node = unwrapChain(input);
  if (node.type === "AwaitExpression") return plain(node.argument);
  const callee = node.type === "CallExpression" ? unwrapExpression(node.callee) : null;
  return callee?.type === "MemberExpression" && getPropertyName(callee) === "catch" ? plain(callee.object) : node;
}

function namesOf(value: Found): Find {
  return value.find ?? ((name) => value.module.byName.has(name.name) ? moduleValue(value.module, name.name) : undefined);
}

// Reads `save`, `api.save` of a namespace or const object, and a `useCallback`.
function calledFunction(input: Node, find: Find): Helper | null {
  const callee = plain(input);
  const owner = callee.type === "MemberExpression" ? plain(callee.object) : callee;
  const found = owner.type === "Identifier" ? find(owner) : null;
  const value = found != null && callee.type === "MemberExpression" ? memberValue(found, getPropertyName(callee) ?? "") : found;
  if (found == null || value == null) return null;
  const hook = unwrapExpression(value.node);
  const node = hook.type === "CallExpression" && (getPropertyName(hook.callee) ?? rootIdentifier(hook.callee)?.name) === "useCallback" ? hook.arguments[0] : hook;
  return node !== undefined && isFunction(node) ? { node, module: value.module, find: value.module === found.module ? namesOf(found) : namesOf(value) } : null;
}

// Each helper is judged once; one that is still being read, as in a cycle, is no client.
function calledClient(callee: Node, find: Find, clients: Map<FunctionNode, Client | null>): Client | null {
  const helper = calledFunction(callee, find);
  if (helper === null) return null;
  const known = clients.get(helper.node);
  if (known !== undefined) return known;
  clients.set(helper.node, null);
  const client = new Client(helper, clients);
  const result = client.isReadable() ? client : null;
  clients.set(helper.node, result);
  return result;
}

/** A helper that sends one request, through `inner` or with `fetch`, and only gives a refusal back as a value. */
class Client {
  readonly helper: Helper;
  request: ESTree.CallExpression | null = null;
  inner: Client | null = null;
  refusal: string | null = null;
  testsStatus = false;
  readonly #clients: Map<FunctionNode, Client | null>;
  readonly #locals: ReadonlyMap<string, readonly Node[]>;
  /** Something else happens, which may be how somebody hears of a refusal. */
  #mayTell = false;
  #hasOtherAnswer = false;
  /** The inner helper answers with a plain value, which is falsy when the change was refused. */
  #isVerdict = false;
  #givesVerdict = false;
  readonly #answered = new Map<Node, number>();
  readonly #proofs = new Map<Node, number>();
  readonly #tainted = new Map<Node, boolean>();

  constructor(helper: Helper, clients: Map<FunctionNode, Client | null>) {
    this.helper = helper;
    this.#clients = clients;
    this.#locals = localValues(helper.node);
  }

  isReadable(): boolean {
    const { body, generator } = this.helper.node;
    if (body === null || generator || canThrow(body)) return false;
    contains(body, (node) => node.type === "CallExpression" && this.#send(node));
    if (this.request === null) return false;
    if (body.type !== "BlockStatement") this.#answer(body, null);
    this.#walk(body, null);
    const reads = (wanted: RegExp) => contains(body, (node) => node.type === "MemberExpression" && wanted.test(getPropertyName(node) ?? "") && this.#isAnswer(node.object));
    const isTested = this.testsStatus || this.#isVerdict || reads(VERDICT) || (this.#givesVerdict && !contains(body, (node) => node.type === "CallExpression" && getPropertyName(node.callee) === "safeParse"));
    this.testsStatus = isTested && this.inner?.testsStatus !== false;
    // A helper that reads `status` may test it in a way this reader doesn't know.
    return !this.#mayTell && this.refusal !== null && this.#hasOtherAnswer && (isTested || !reads(/^status/u));
  }

  /** Whether it may answer that there is nothing, such as a missing resource. */
  get knowsMissing(): boolean {
    if (!NO_DATA.test(this.refusal ?? "")) return false;
    return hasMissingSignal(this.helper.node) || this.inner?.knowsMissing === true;
  }

  readonly find: Find = (name) => {
    const node = this.#local(name.name);
    return node !== null ? { node, module: this.helper.module, find: this.find } : this.#locals.has(name.name) ? null : this.helper.find(name);
  };

  /** The value of a name that gets only one. */
  #local(name: string): Node | null {
    const [only, second] = this.#locals.get(name) ?? [];
    return only === undefined || second !== undefined || only.type.endsWith("Pattern") || (only.type === "Identifier" && only.name === name) ? null : only;
  }

  /** Remembers a call that is the request. Always false, so the search goes on and finds a second one. */
  #send(node: ESTree.CallExpression): boolean {
    const callee = plain(node.callee);
    const named = callee.type === "Identifier" ? this.find(callee) : undefined;
    const transport = named === undefined ? { node: callee, module: this.helper.module } : named;
    const inner = calledClient(callee, this.find, this.#clients);
    if (inner === null && (transport === null || !NATIVE_FETCH.test(transport.module.text.slice(transport.node.start, transport.node.end)))) return false;
    this.#mayTell ||= this.request !== null;
    this.request = node;
    this.inner = inner;
    this.#isVerdict = FALSY.test(inner?.refusal ?? "");
    return false;
  }

  /** Visits everything that the helper does, with what is known at that place. */
  #walk(node: Node, stage: Stage): void {
    if (node === this.request || (node.type === "CallExpression" && SILENT_ROOTS.has(rootIdentifier(node.callee)?.name ?? ""))) return;
    if (stage !== "saved") this.#mayTell ||= isFunction(node) ? contains(node, (child) => this.#tells(child), "all-functions") : this.#tells(node);
    if (isFunction(node)) return;
    if (node.type === "ReturnStatement") this.#answer(node.argument, stage);
    forEachOwnAstChild(node, (child) => { this.#walk(child, this.#stageOf(child, node, stage)); });
  }

  /** What is known inside one part of a node, after the tests that lead there. */
  #stageOf(child: Node, parent: Node, stage: Stage): Stage {
    if (parent.type === "BlockStatement") {
      for (const earlier of parent.body) {
        if (earlier === child) return stage;
        if (earlier.type === "IfStatement" && earlier.alternate === null && unconditionallyTerminates(earlier.consequent)) stage = this.#stageAfter(earlier.test, false, stage);
      }
    }
    if ((parent.type === "ConditionalExpression" || parent.type === "IfStatement") && child !== parent.test) return this.#stageAfter(parent.test, child === parent.consequent, stage);
    if (parent.type === "LogicalExpression" && parent.operator === "&&" && child === parent.right) return this.#stageAfter(parent.left, true, stage);
    return parent.type === "TryStatement" && child === parent.handler && this.#holdsRequest(parent.block) ? stage ?? "refused" : stage;
  }

  #stageAfter(test: Node, isTrue: boolean, stage: Stage): Stage {
    const proof = stage === "saved" ? 0 : this.#proof(test);
    return proof === 0 ? stage : proof > 0 === isTrue ? "saved" : "refused";
  }

  /** Whether a step may be the real work, a message, or a test that this reader can't follow. One before the request tells nobody of its answer, unless it is awaited. */
  #tells(node: Node): boolean {
    if (this.request !== null && node.end <= this.request.start) return node.type === "AwaitExpression";
    if (node.type === "VariableDeclarator") return node.id.type !== "Identifier" && node.init !== null && this.#isAnswer(node.init);
    if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
      const target = node.type === "UpdateExpression" ? node.argument : node.left;
      return target.type !== "Identifier" || !this.#locals.has(target.name);
    }
    if (node.type === "NewExpression") return !isSilentClass(node);
    if (node.type !== "CallExpression") return false;
    // `response.json()`, `schema.safeParse(body)`, `String(error)`, or `codeOf(body)` when that function is made of values only.
    const callee = plain(node.callee);
    if (SILENT_ROOTS.has(rootIdentifier(callee)?.name ?? "") || SCHEMA_READ.test(getPropertyName(callee) ?? "")) return false;
    if (this.#isTainted(callee)) return /^(?:catch|then)$/u.test(getPropertyName(callee) ?? "") && !node.arguments.every(isFunction);
    const reader = callee.type === "Identifier" && node.arguments.some((argument) => this.#isTainted(argument)) ? calledFunction(callee, this.find) : null;
    return reader === null || !onlyReads(reader);
  }

  #answer(input: Node | null, stage: Stage): void {
    const node = input === null ? null : this.#value(input);
    if (node !== null && !this.#markAnswered(node, stage)) return;
    if (node?.type === "ConditionalExpression") {
      for (const branch of [node.consequent, node.alternate]) this.#answer(branch, this.#stageOf(branch, node, stage));
      return;
    }
    const failure = failureValue(node);
    // `data?.rows ?? []` gives the empty value for the falsy answer of the inner helper.
    if (stage !== "saved" && node?.type === "LogicalExpression" && node.operator !== "&&" && this.#proof(rootIdentifier(unwrapChain(node.left)) ?? node.left) === 1) this.refusal ??= failureValue(node.right);
    if (stage === "refused") this.refusal ??= failure;
    if (node === null || failure !== null) return;
    this.#hasOtherAnswer = true;
    if (stage === "saved") return;
    if (this.#isAnswer(node)) {
      this.testsStatus = true;
      this.refusal = this.inner?.refusal ?? "a `Response` whose `ok` is `false`";
      return;
    }
    const verdict = failureValue(node, (value) => this.#proof(value) === 1) ??
      (this.inner !== null && isTruthyChainCheck(node, (root) => this.#proof(root) === 1) ? "`false`" : null);
    this.refusal ??= verdict;
    this.#givesVerdict ||= verdict !== null;
    // Another value for a refusal, such as `{ error }`, isn't one that the message can name.
    this.#mayTell ||= verdict === null && stage === "refused";
  }

  #markAnswered(node: Node, stage: Stage): boolean {
    const bit = stage === "saved" ? 4 : stage === "refused" ? 2 : 1;
    const seen = this.#answered.get(node) ?? 0;
    if ((seen & bit) !== 0) return false;
    this.#answered.set(node, seen | bit);
    return true;
  }

  /** 1 when a truthy value means that the change was saved, -1 when it means the opposite, 0 when it means neither. */
  #proof(input: Node): number {
    const node = this.#value(input);
    const known = this.#proofs.get(node);
    if (known !== undefined) return known;
    // A name such as `ok = ok && response.ok` reads itself: until it is judged, it proves nothing.
    this.#proofs.set(node, 0);
    const proof = this.#judge(node);
    this.#proofs.set(node, proof);
    return proof;
  }

  #judge(node: Node): number {
    if (node === this.request) return this.#isVerdict ? 1 : 0;
    if (node.type === "UnaryExpression" && node.operator === "!") return -this.#proof(node.argument);
    if (node.type === "LogicalExpression") {
      const sides = [this.#proof(node.left), this.#proof(node.right)];
      return node.operator === "&&" ? Math.max(0, ...sides) : Math.min(0, ...sides);
    }
    if (node.type === "BinaryExpression" && /^[!=]==?$/u.test(node.operator)) {
      const isTrue = node.right.type === "Literal" && node.right.value === true;
      if (isTrue || failureValue(node.right) !== null) return isTrue === node.operator.startsWith("=") ? this.#proof(node.left) : -this.#proof(node.left);
    }
    return node.type === "MemberExpression" && VERDICT.test(getPropertyName(node) ?? "") && this.#isTainted(node.object) ? 1 : 0;
  }

  /** What a name in the helper stands for. */
  #value(input: Node): Node {
    let node = plain(input);
    for (let hops = 0; hops < MAX_NAMES && node.type === "Identifier"; hops++) {
      const next = this.#local(node.name);
      if (next === null) break;
      node = plain(next);
    }
    return node;
  }

  #isAnswer(node: Node): boolean {
    return this.#value(node) === this.request;
  }

  #holdsRequest(node: Node): boolean {
    return this.request !== null && node.start <= this.request.start && this.request.end <= node.end;
  }

  /** Whether a value was read from the answer. */
  #isTainted(node: Node): boolean {
    const known = this.#tainted.get(node);
    if (known !== undefined) return known;
    this.#tainted.set(node, false);
    const isTainted = this.#holdsRequest(node) || contains(node, (child) => {
      const init = child.type === "Identifier" ? this.#local(child.name) : null;
      return init !== null && this.#isTainted(init);
    });
    this.#tainted.set(node, isTainted);
    return isTainted;
  }
}

function isSilentClass({ callee }: ESTree.NewExpression): boolean {
  return callee.type === "Identifier" && SILENT_CLASSES.has(callee.name);
}

// A function made of values has no effect, and calls nothing but silent roots, read-only methods on its locals, or a module constant lookup/schema.
function onlyReads({ node, module, find }: Helper): boolean {
  const names = localValues(node);
  const isBodyRead = (input: Node): boolean => {
    const call = unwrapChain(input);
    const callee = call.type === "CallExpression" ? unwrapChain(call.callee) : null;
    const root = callee?.type === "MemberExpression" ? rootIdentifier(callee) : null;
    return callee?.type === "MemberExpression" && root !== null && names.has(root.name) && BODY_READ.test(getPropertyName(callee) ?? "");
  };
  const isQuietCall = (call: ESTree.CallExpression): boolean => {
    const callee = unwrapChain(call.callee);
    const root = rootIdentifier(callee);
    if (root === null) return false;
    if (SILENT_ROOTS.has(root.name)) return true;
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee) ?? "";
    if (names.has(root.name)) return BODY_READ.test(method) || PURE_READ.test(method);
    const binding = module.byName.get(root.name);
    if (binding?.kind !== "constant" || find(root)?.node !== binding.node) return false;
    return SCHEMA_READ.test(method) || (PURE_READ.test(method) && isPureContainer(binding.node));
  };
  return node.body !== null && !canThrow(node.body) && !contains(node.body, (child) => /^(?:AssignmentExpression|UpdateExpression)$/u.test(child.type) ||
    (child.type === "AwaitExpression" && !isBodyRead(child.argument)) ||
    (child.type === "ExpressionStatement" && !SILENT_ROOTS.has(rootIdentifier(child.expression)?.name ?? "")) ||
    (child.type === "NewExpression" && !isSilentClass(child)) || (child.type === "CallExpression" && !isQuietCall(child)), "all-functions");
}

function isPureContainer(input: Node): boolean {
  const node = unwrapExpression(input);
  return node.type === "ArrayExpression" || (node.type === "Literal" && (typeof node.value === "string" || "regex" in node)) ||
    (node.type === "NewExpression" && node.callee.type === "Identifier" && PURE_CONTAINERS.test(node.callee.name));
}

function hasMissingSignal(node: Node): boolean {
  return contains(node, (child) =>
    (child.type === "Literal" && (child.value === 404 || (typeof child.value === "string" && NOT_FOUND_TEXT.test(child.value)))) ||
    (child.type === "Identifier" && NOT_FOUND_NAME.test(child.name)), "all-functions");
}

// A `throw` in a `try` stops at its `catch`.
function canThrow(node: Node): boolean {
  if (node.type === "TryStatement" && node.handler !== null) return canThrow(node.handler.body) || (node.finalizer !== null && canThrow(node.finalizer));
  return node.type === "ThrowStatement" || forEachOwnAstChild(node, (child) => !isFunction(child) && canThrow(child));
}

// Nothing, `false`, an empty value, or an object whose `ok` is false. `isFalse` judges the boolean.
function failureValue(input: Node | null, isFalse = (value: Node) => value.type === "Literal" && value.value === false): string | null {
  const node = input === null ? null : unwrapExpression(input);
  if (node === null || (node.type === "Identifier" && node.name === "undefined")) return "`undefined`";
  if (node.type === "Literal" && node.raw === "null") return "`null`";
  if (isFalse(node)) return "`false`";
  if (isEmptyValue(node)) return node.type === "ArrayExpression" ? "`[]`" : "properties" in node && node.properties.length > 0 ? "an object without data" : "`{}`";
  const verdict = node.type === "ObjectExpression" ? node.properties.find((entry) => VERDICT.test(getPropertyName(entry) ?? "")) : undefined;
  return verdict?.type === "Property" && isFalse(unwrapExpression(verdict.value)) ? `\`{ ${getPropertyName(verdict) ?? ""}: false }\`` : null;
}

// `[]`, `{}`, or an object of these with perhaps a zero, such as `{ rows: [], total: 0 }`.
function isEmptyValue(input: Node): boolean {
  const node = unwrapExpression(input);
  if (node.type !== "ObjectExpression") return node.type === "ArrayExpression" && node.elements.length === 0;
  if (node.properties.length === 0) return true;
  let hasEmpty = false;
  for (const entry of node.properties) {
    if (entry.type !== "Property" || FAILURE_KEY.test(getPropertyName(entry) ?? "")) return false;
    const value = unwrapExpression(entry.value);
    if (isEmptyValue(value)) hasEmpty = true;
    else if (!isZeroOrEmpty(value)) return false;
  }
  return hasEmpty;
}

function isZeroOrEmpty(value: Node): boolean {
  return (value.type === "Literal" && (value.value === 0 || value.value === null)) ||
    (value.type === "NewExpression" && value.arguments.length === 0 && value.callee.type === "Identifier" && EMPTY_COLLECTION.test(value.callee.name));
}

function isTruthyChainCheck(node: Node, isInnerAnswer: (root: Node) => boolean): boolean {
  if (node.type !== "BinaryExpression" || !/^===?$/u.test(node.operator) ||
    node.right.type !== "Literal" || node.right.value !== true) return false;
  let member = unwrapExpression(node.left);
  if (member.type === "ChainExpression") member = unwrapExpression(member.expression);
  let rootOptional = false;
  while (member.type === "MemberExpression") {
    rootOptional = member.optional;
    member = unwrapExpression(member.object);
  }
  return rootOptional && isInnerAnswer(member);
}

interface CallFrame {
  readonly find: Find;
  readonly params: readonly Node[];
  readonly body: FunctionNode["body"] | null;
  readonly call: Node | null;
  readonly args: readonly Node[];
  readonly caller: CallFrame | null;
}

interface ResolvedValue {
  readonly node: Node;
  readonly frame: CallFrame;
}

interface ResolveState {
  readonly seen: Set<Node>;
  budget: number;
  exhausted: boolean;
}

// `keepalive` means that the page is leaving, so nobody is there to hear of a refusal.
function sendsChange(client: Client, call: ESTree.CallExpression, find: Find): boolean {
  let frame: CallFrame = { find, params: [], body: enclosingFunction(call)?.body ?? null, call, args: [], caller: null };
  let leaf: Client = client;
  for (let step: Client | null = client, current = call; step !== null; step = step.inner) {
    frame = { find: step.find, params: step.helper.node.params, body: step.helper.node.body, call: step.request, args: current.arguments, caller: frame };
    leaf = step;
    if (step.request === null) return false;
    current = step.request;
  }
  const init = fetchInit(leaf.request, frame);
  if (init === null) return false;
  const leafFrame: CallFrame = { ...frame, call: init.owner };
  const state: ResolveState = { seen: new Set(), budget: 128, exhausted: false };
  return isMutatingInit(init.node, leafFrame, state) && !state.exhausted;
}

function fetchInit(request: ESTree.CallExpression | null, frame: CallFrame): { readonly node: Node; readonly owner: Node } | null {
  if (request === null || request.arguments[0]?.type === "SpreadElement") return null;
  if (request.arguments[1] !== undefined) return { node: request.arguments[1], owner: request };
  const first = request.arguments[0] === undefined ? null : unwrapExpression(request.arguments[0]);
  if (first?.type === "NewExpression" && first.callee.type === "Identifier" && first.callee.name === "Request" &&
    frame.find(first.callee) === undefined && first.arguments[0]?.type !== "SpreadElement" && first.arguments[1] !== undefined) {
    return { node: first.arguments[1], owner: first };
  }
  return null;
}

function isMutatingInit(input: Node, frame: CallFrame, state: ResolveState): boolean {
  const resolved = resolveExpr(input, frame, state);
  if (resolved == null) return false;
  if (resolved.node.type === "ConditionalExpression") {
    return isMutatingInit(resolved.node.consequent, resolved.frame, state) &&
      isMutatingInit(resolved.node.alternate, resolved.frame, state);
  }
  if (resolved.node.type !== "ObjectExpression") return false;
  const method = lookupProperty(resolved, "method", state);
  return method != null && isMutatingMethodNode(method, state) &&
    !hasOpaqueMode(resolved, state) && !hasKeepalive(resolved, state);
}

function hasOpaqueMode(object: ResolvedValue, state: ResolveState): boolean {
  const mode = lookupProperty(object, "mode", state);
  const resolved = mode == null ? mode : resolveExpr(mode.node, mode.frame, state);
  if (resolved === null) return false;
  const value = resolved === undefined ? undefined : staticValue(resolved.node)?.value;
  return typeof value !== "string" || value === "no-cors";
}

function hasKeepalive(object: ResolvedValue, state: ResolveState): boolean {
  const keepalive = lookupProperty(object, "keepalive", state);
  const resolved = keepalive == null ? keepalive : resolveExpr(keepalive.node, keepalive.frame, state);
  return resolved === undefined || (resolved !== null && staticValue(resolved.node)?.value !== false);
}

function isMutatingMethodNode(entry: ResolvedValue, state: ResolveState): boolean {
  const resolved = resolveExpr(entry.node, entry.frame, state);
  if (resolved == null) return false;
  if (resolved.node.type === "ConditionalExpression") {
    return isMutatingMethodNode({ node: resolved.node.consequent, frame: resolved.frame }, state) &&
      isMutatingMethodNode({ node: resolved.node.alternate, frame: resolved.frame }, state);
  }
  const value = staticValue(resolved.node)?.value;
  return typeof value === "string" && MUTATING_METHODS.has(value.toUpperCase());
}

function resolveExpr(input: Node, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined {
  const node = unwrapChain(input);
  if (state.budget <= 0) {
    state.exhausted = true;
    return undefined;
  }
  if (state.seen.has(node)) return undefined;
  state.budget -= 1;
  state.seen.add(node);
  try {
    switch (node.type) {
      case "Identifier":
        return resolveIdentifier(node, frame, state);
      case "MemberExpression":
        return resolveMember(node, frame, state);
      case "LogicalExpression":
        return node.operator === "??" || node.operator === "||" ? resolveLogical(node, frame, state) : { node, frame };
      case "CallExpression":
        return resolveCall(node, frame, state);
      default:
        return { node, frame };
    }
  } finally {
    state.seen.delete(node);
  }
}

function resolveMember(node: ESTree.MemberExpression, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined {
  const key = getPropertyName(node);
  if (key === null) return undefined;
  const prop = lookupProperty(resolveExpr(node.object, frame, state), key, state);
  return prop == null ? prop : resolveExpr(prop.node, prop.frame, state);
}

function resolveLogical(node: ESTree.LogicalExpression, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined {
  const left = resolveExpr(node.left, frame, state);
  if (left === undefined) return undefined;
  if (left === null) return resolveExpr(node.right, frame, state);
  const folded = staticValue(left.node);
  const fallsThrough = folded !== null && (node.operator === "??" ? folded.value == null : !folded.value);
  return fallsThrough ? resolveExpr(node.right, frame, state) : left;
}

const NOT_FOUND = Symbol("not-found");

function resolveIdentifier(node: Identifier, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined {
  if (node.name === "undefined") return null;
  const lexical = resolveLexicalLocal(node, frame, state);
  if (lexical !== NOT_FOUND) return lexical;
  const param = resolveParameter(node.name, frame, state);
  if (param !== NOT_FOUND) return param;
  const found = frame.find(node);
  if (found == null) return undefined;
  const nextFrame: CallFrame = found.find === frame.find ? frame : { find: namesOf(found), params: [], body: null, call: null, args: [], caller: null };
  return isMutatedObject(found.module.program, node.name, found.node, frame.call) ? undefined : resolveExpr(found.node, nextFrame, state);
}

function resolveLexicalLocal(node: Identifier, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined | typeof NOT_FOUND {
  for (const scope of enclosingScopes(frame.body, node)) {
    if (scope.type !== "BlockStatement") return undefined;
    const binding = findBlockBinding(scope, node.name);
    if (binding === NOT_FOUND) continue;
    if (binding === null) return undefined;
    if (binding.id.type === "Identifier") {
      return isMutatedObject(scope, node.name, binding.init, frame.call, binding.id) ? undefined : resolveExpr(binding.init, frame, state);
    }
    if (binding.id.type === "ObjectPattern") {
      const resolved = resolveFromObjectPattern(binding.id, node.name, resolveExpr(binding.init, frame, state), frame, state);
      return resolved != null && isMutatedObject(scope, node.name, resolved.node, frame.call, binding.id) ? undefined : resolved;
    }
    return undefined;
  }
  return NOT_FOUND;
}

function enclosingScopes(root: Node | null, target: Identifier): Node[] {
  if (root === null || target.start < root.start || target.end > root.end) return [];
  const scopes: Node[] = [];
  const visit = (node: Node): boolean => {
    if (target.start < node.start || target.end > node.end) return false;
    if (node.type === "BlockStatement" || bindsLoopOrCatch(node, target.name)) scopes.push(node);
    return (node === root || !isFunction(node)) && forEachOwnAstChild(node, visit);
  };
  visit(root);
  return scopes.toReversed();
}

function bindsLoopOrCatch(node: Node, name: string): boolean {
  if (node.type === "CatchClause") return node.param !== null && patternNames(node.param).includes(name);
  if (node.type === "ForOfStatement" || node.type === "ForInStatement") {
    return node.left.type === "VariableDeclaration" && node.left.declarations.some((entry) => patternNames(entry.id).includes(name));
  }
  if (node.type === "ForStatement") {
    return node.init?.type === "VariableDeclaration" && node.init.declarations.some((entry) => patternNames(entry.id).includes(name));
  }
  return false;
}

function findBlockBinding(block: ESTree.BlockStatement, name: string): { readonly id: Node; readonly init: Node } | null | typeof NOT_FOUND {
  for (const statement of block.body) {
    if (statement.type === "FunctionDeclaration" && statement.id?.name === name) return null;
    if (statement.type !== "VariableDeclaration") continue;
    const declarator = statement.declarations.find((entry) => patternNames(entry.id).includes(name));
    if (declarator !== undefined) {
      return statement.kind === "const" && declarator.init !== null ? { id: declarator.id, init: declarator.init } : null;
    }
  }
  return NOT_FOUND;
}

function isMutatedObject(scope: Node, name: string, init: Node, allowedCall: Node | null, declId: Node | null = null): boolean {
  if (staticValue(init) !== null) return false;
  const visit = (node: Node, parent: Node | null, inWrite: boolean): boolean => {
    if (node.type.startsWith("TS") && !isErasedExpression(node)) return false;
    if (node.type === "Identifier" && node.name === name) return isUnsafeObjectUse(node, parent, init, allowedCall, declId, inWrite);
    const effectiveParent = isErasedExpression(node) ? parent : node;
    const nextWrite = (child: Node) => inWrite ||
      (node.type === "AssignmentExpression" && child === node.left) ||
      node.type === "UpdateExpression" ||
      (node.type === "UnaryExpression" && node.operator === "delete");
    return forEachOwnAstChild(node, (child) => visit(child, effectiveParent, nextWrite(child)));
  };
  return visit(scope, null, false);
}

function isUnsafeObjectUse(node: Identifier, parent: Node | null, init: Node, allowedCall: Node | null, declId: Node | null, inWrite: boolean): boolean {
  if (parent === null ||
    (declId !== null && node.start >= declId.start && node.end <= declId.end) ||
    (parent.type === "VariableDeclarator" && parent.id === node && parent.init === init) ||
    (parent.type === "Property" && parent.key === node && !parent.computed) ||
    (parent.type === "MemberExpression" && parent.property === node && !parent.computed)) return false;
  if (inWrite) return true;
  if ((parent === allowedCall && (parent.type === "CallExpression" || parent.type === "NewExpression")) ||
    (parent.type === "VariableDeclarator" && parent.id.type === "ObjectPattern" && parent.init === node) ||
    (parent.type === "MemberExpression" && parent.object === node)) return false;
  return !/^(?:BinaryExpression|ChainExpression|ConditionalExpression|LogicalExpression|ReturnStatement|SpreadElement)$/u.test(parent.type);
}

function resolveParameter(name: string, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined | typeof NOT_FOUND {
  for (const [index, parameter] of frame.params.entries()) {
    const resolved = matchParameter(parameter, index, name, frame, state);
    if (resolved === NOT_FOUND) continue;
    if (isReassigned(frame.body, name)) return undefined;
    return resolved != null && frame.body !== null && isMutatedObject(frame.body, name, resolved.node, frame.call) ? undefined : resolved;
  }
  return NOT_FOUND;
}

function matchParameter(parameter: Node, index: number, name: string, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined | typeof NOT_FOUND {
  const param = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  const paramDefault = parameter.type === "AssignmentPattern" ? parameter.right : null;
  if (param.type === "Identifier" && param.name === name) return resolveArgAt(index, paramDefault, frame, state);
  if (param.type === "ObjectPattern" && objectPatternProperty(param, name) !== null) {
    return resolveFromObjectPattern(param, name, resolveArgAt(index, paramDefault, frame, state), frame, state);
  }
  return NOT_FOUND;
}

function isReassigned(body: FunctionNode["body"] | null, name: string): boolean {
  return body !== null && contains(body, (node) =>
    (node.type === "AssignmentExpression" && patternNames(node.left).includes(name)) ||
    (node.type === "UpdateExpression" && node.argument.type === "Identifier" && node.argument.name === name));
}

function resolveArgAt(index: number, paramDefault: Node | null, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined {
  if (frame.args.some(({ type }) => type === "SpreadElement")) return undefined;
  const arg = frame.args[index];
  const resolved = arg === undefined ? null : frame.caller === null ? undefined : resolveExpr(arg, frame.caller, state);
  return resolved === null && paramDefault !== null ? resolveExpr(paramDefault, frame, state) : resolved;
}

type ObjectPatternNode = Extract<Node, { type: "ObjectPattern" }>;
type ObjectPatternPropertyNode = Extract<ObjectPatternNode["properties"][number], { type: "Property" }>;

function objectPatternProperty(pattern: ObjectPatternNode, name: string): ObjectPatternPropertyNode | null {
  for (const entry of pattern.properties) {
    if (entry.type !== "Property") continue;
    const target = entry.value.type === "AssignmentPattern" ? entry.value.left : entry.value;
    if (target.type === "Identifier" && target.name === name) return entry;
  }
  return null;
}

function resolveFromObjectPattern(
  pattern: ObjectPatternNode,
  name: string,
  object: ResolvedValue | null | undefined,
  frame: CallFrame,
  state: ResolveState,
): ResolvedValue | null | undefined {
  const match = objectPatternProperty(pattern, name);
  const propKey = match === null ? null : getPropertyName(match);
  if (match === null || propKey === null) return undefined;
  const prop = lookupProperty(object, propKey, state);
  const resolved = prop == null ? prop : resolveExpr(prop.node, prop.frame, state);
  return resolved === null && match.value.type === "AssignmentPattern" ? resolveExpr(match.value.right, frame, state) : resolved;
}

function resolveCall(node: ESTree.CallExpression, frame: CallFrame, state: ResolveState): ResolvedValue | null | undefined {
  const helper = calledFunction(node.callee, frame.find);
  if (helper === null || helper.node.body === null) return undefined;
  const helperFrame: CallFrame = { find: helper.find, params: helper.node.params, body: helper.node.body, call: null, args: node.arguments, caller: frame };
  const { body } = helper.node;
  if (body.type !== "BlockStatement") return resolveExpr(body, helperFrame, state);
  const last = body.body.at(-1);
  if (last?.type !== "ReturnStatement" || last.argument === null ||
    body.body.slice(0, -1).some((statement) => contains(statement, (child) => child.type === "ReturnStatement"))) return undefined;
  return resolveExpr(last.argument, helperFrame, state);
}

function lookupProperty(object: ResolvedValue | null | undefined, key: string, state: ResolveState): ResolvedValue | null | undefined {
  if (object === null) return null;
  if (object === undefined) return undefined;
  if (object.node.type === "ConditionalExpression") {
    const left = lookupProperty(resolveExpr(object.node.consequent, object.frame, state), key, state);
    const right = lookupProperty(resolveExpr(object.node.alternate, object.frame, state), key, state);
    return left === null && right === null ? null : undefined;
  }
  if (object.node.type !== "ObjectExpression") return undefined;
  let found: ResolvedValue | null | undefined = null;
  for (const entry of object.node.properties) {
    found = mergePropertyEntry(entry, object.frame, key, found, state);
  }
  return found;
}

function mergePropertyEntry(
  entry: ESTree.ObjectExpression["properties"][number],
  frame: CallFrame,
  key: string,
  current: ResolvedValue | null | undefined,
  state: ResolveState,
): ResolvedValue | null | undefined {
  if (entry.type === "SpreadElement") {
    const spread = resolveExpr(entry.argument, frame, state);
    if (spread === null) return current;
    const fromSpread = lookupProperty(spread, key, state);
    return fromSpread === null ? current : fromSpread;
  }
  const propName = getPropertyName(entry);
  if (propName === null) return undefined;
  return propName === key ? { node: entry.value, frame } : current;
}
