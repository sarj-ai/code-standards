/** @fileoverview _discarded-response — find a changing `fetch` whose Response nobody looks at. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { isFunction, isWrittenOrDeleted, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeFetchReference } from "../utils/native-fetch-reference.js";
import { type FilePath, isTestFile, scopedFilename } from "../utils/paths.js";
import { localValue, stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";

type Callable = ESTree.Function | ESTree.ArrowFunctionExpression;
/** A call to a helper in this file, so the helper's parameters can be read as the caller's arguments. */
interface HelperCall { readonly helper: Callable; readonly call: ESTree.CallExpression; }

export const MUTATING_METHODS: ReadonlySet<string> = new Set(["DELETE", "PATCH", "POST", "PUT"]);
const MAX_INIT_OBJECTS = 16;
/** Uses that can neither change a value nor give it another name. */
const READING_PARENTS: ReadonlySet<string> = new Set(["BinaryExpression", "Property", "SpreadElement", "TemplateLiteral"]);
const untouched = new WeakMap<TsVariable, boolean>();
/** An imported handler that says it does nothing, such as `noop` or `_.noop`. */
const NO_OP_NAME = /(?:^|[._])(?:no_?op|ignore|swallow)\w*$/i;
const E2E_TOOL = /(?:^|\/)e2e[-._][^/]*$/;

/** Tests and end-to-end tools assert the effect of a request somewhere else. */
export function isRequestTest(file: FilePath): boolean {
  return isTestFile(file) || E2E_TOOL.test(scopedFilename(file));
}

/** `await fetch(...)` or `await fetch(...).catch(report)` as a whole statement, unless an empty handler declares it best effort. */
export function unreadRequest(statement: ESTree.ExpressionStatement, awaited: Node, source: SourceCode): boolean {
  return !isBestEffort(statement) && isMutatingRequest(caughtRequest(awaited, source) ?? awaited, source);
}

/** The request in `fetch(...).catch(report)`: the handler hears of a network failure, but never of a refusal. */
export function caughtRequest(awaited: Node, source: SourceCode): Node | null {
  if (awaited.type !== "CallExpression" || awaited.optional || awaited.arguments.length !== 1) return null;
  const callee = unwrapExpression(awaited.callee);
  const [onError] = awaited.arguments;
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "catch" || onError === undefined || onError.type === "SpreadElement") return null;
  const handler = localFunction(onError, source);
  const dropsError = handler === null ? NO_OP_NAME.test(source.getText(onError)) : isEmptyStep(handler) || onlyGivesLiteral(handler);
  return dropsError ? null : callee.object;
}

/** The request in `fetch(...).then(next)` when `next` takes no Response. */
export function unseenRequest(node: ESTree.CallExpression, source: SourceCode): Node | null {
  const callee = unwrapExpression(node.callee);
  const [next, onError] = node.arguments;
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "then" || next === undefined || (onError !== undefined && source.getText(onError) === source.getText(next))) return null;
  const handler = localFunction(next, source);
  return handler !== null && !isErrorDropped(node, source) && ignoresResponse(handler, source) && !isEmptyStep(handler) && isMutatingRequest(callee.object, source) ? callee.object : null;
}

/** `.then(next).catch(() => {})`: the chain declares the request best effort, as an empty `catch` does. */
function isErrorDropped(step: ESTree.CallExpression, source: SourceCode): boolean {
  if (step.arguments.length > 1) return false;
  let call = step;
  for (;;) {
    const member = parentOf(call);
    const following = member?.type === "MemberExpression" && member.object === call ? parentOf(member) : null;
    if (member?.type !== "MemberExpression" || following?.type !== "CallExpression" || following.callee !== member) return false;
    const [onError] = following.arguments;
    if (getPropertyName(member) === "catch" && onError !== undefined) {
      const handler = localFunction(onError, source);
      return handler !== null && isEmptyStep(handler);
    }
    if (following.arguments.length > 1) return false;
    call = following;
  }
}

export function isBestEffort(statement: ESTree.ExpressionStatement): boolean {
  let child: Node = statement;
  for (let parent = parentOf(child); parent !== null && !isFunction(parent); parent = parentOf(child)) {
    if (parent.type === "TryStatement" && parent.block === child && parent.handler !== null) return parent.handler.body.body.length === 0;
    child = parent;
  }
  return false;
}

/** `() => {}`, `() => undefined`, `() => null` or `() => void 0`: no step follows that takes the request for done. */
function isEmptyStep({ body }: Callable): boolean {
  if (body?.type === "BlockStatement") return body.body.every((statement) => statement.type === "ReturnStatement" && statement.argument === null);
  return body?.type === "Identifier" ? body.name === "undefined"
    : (body?.type === "Literal" && body.value === null) || (body?.type === "UnaryExpression" && body.operator === "void" && body.argument.type === "Literal");
}

/** `() => false` or `() => { return false; }` */
function onlyGivesLiteral({ body }: Callable): boolean {
  const [only] = body?.type === "BlockStatement" && body.body.length === 1 ? body.body : [];
  return (only?.type === "ReturnStatement" ? only.argument : body)?.type === "Literal";
}

function ignoresResponse(handler: Callable, source: SourceCode): boolean {
  return handler.params.length === 0 && (handler.type === "ArrowFunctionExpression" ||
    !source.scopeManager.acquire(handler)?.set.get("arguments")?.references.length);
}

function localFunction(input: Node, source: SourceCode): Callable | null {
  const node = unwrapExpression(input);
  const value = node.type === "Identifier" ? localValue(source, node) : node;
  const fn = value === null ? null : unwrapExpression(value);
  return fn !== null && isFunction(fn) ? fn : null;
}

function isMutatingRequest(input: Node, source: SourceCode): boolean {
  const call = unwrapExpression(input);
  if (call.type !== "CallExpression" || call.optional) return false;
  if (nativeFetchReference(unwrapExpression(call.callee), source)) return changesData(call, null, source);
  const helper = localFunction(call.callee, source);
  const forwarded = helper === null ? null : forwardedRequest(helper, source);
  return helper !== null && forwarded !== null && changesData(forwarded, { helper, call }, source);
}

/** The `fetch` a helper returns untouched. A branch, check or second return makes it more than a forwarder. */
function forwardedRequest(helper: Callable, source: SourceCode): ESTree.CallExpression | null {
  if (helper.generator || helper.body === null) return null;
  let result: Node | null | undefined = helper.body;
  if (result.type === "BlockStatement") {
    const last = result.body.at(-1);
    const setup = result.body.slice(0, -1);
    if (last?.type !== "ReturnStatement" ||
      !setup.every(({ type }) => type === "VariableDeclaration" || type === "ExpressionStatement")) return null;
    result = last.argument;
  }
  let call = result === null ? null : unwrapExpression(result);
  if (call?.type === "AwaitExpression") call = unwrapExpression(call.argument);
  return call?.type === "CallExpression" && nativeFetchReference(unwrapExpression(call.callee), source) ? call : null;
}

/** A visible changing method. A `no-cors` reply shows no status, and `keepalive` means that the page is leaving. */
function changesData(request: ESTree.CallExpression, via: HelperCall | null, source: SourceCode): boolean {
  const init = request.arguments[1];
  if (init === undefined || request.arguments[0]?.type === "SpreadElement") return false;
  const fields = new Map<string, Node>();
  readInit(init, { via, source, fields, seen: new Set() });
  const method = fields.get("method");
  const keepalive = fields.get("keepalive");
  const mode = fields.get("mode");
  return method !== undefined && isMutatingMethod(method, source) &&
    (mode === undefined || !["no-cors", undefined, null].includes(scopedStaticString(mode, source))) &&
    (keepalive === undefined || staticValue(keepalive)?.value === false);
}

interface InitRead {
  readonly via: HelperCall | null;
  readonly source: SourceCode;
  readonly fields: Map<string, Node>;
  /** Each object is read once, so spreads of spreads stay cheap. */
  readonly seen: Set<Node>;
}

/** Collect an init's fields in source order; a part that can't be read may replace the method before it. */
function readInit(input: Node, read: InitRead): void {
  const { via, source, fields, seen } = read;
  const passed = passedArgument(input, via, source);
  if (passed === null) return;
  if (passed !== undefined) { readInit(passed, { ...read, via: null }); return; }
  const init = unwrapExpression(input);
  const value = init.type === "Identifier" ? untouchedObject(init, source) : init;
  if (value?.type !== "ObjectExpression" || seen.has(value) || seen.size >= MAX_INIT_OBJECTS) { fields.delete("method"); return; }
  seen.add(value);
  for (const property of value.properties) {
    if (property.type === "SpreadElement") {
      readInit(property.argument, read);
      continue;
    }
    const name = staticPropertyName(property, source);
    const field = passedArgument(property.value, via, source);
    if (name === null || field === null) fields.delete("method");
    else fields.set(name, field ?? property.value);
  }
}

/** What the caller passed for a helper's parameter: null for nothing, undefined when `input` is no such parameter. */
function passedArgument(input: Node, via: HelperCall | null, source: SourceCode): Node | null | undefined {
  const node = unwrapExpression(input);
  if (via === null || node.type !== "Identifier") return undefined;
  const variable = findVariable(source.getScope(node), node.name);
  const index = via.helper.params.findIndex((parameter) =>
    (parameter.type === "AssignmentPattern" ? parameter.left : parameter) === variable?.defs[0]?.name);
  const parameter = via.helper.params[index];
  if (variable === null || parameter === undefined || !stableValueBinding(variable) || !isUntouched(variable, source) ||
    via.call.arguments.some(({ type }) => type === "SpreadElement")) return undefined;
  return via.call.arguments[index] ?? (parameter.type === "AssignmentPattern" ? parameter.right : null);
}

/** A const object that nothing changes after it is made. */
function untouchedObject(identifier: Extract<Node, { type: "Identifier" }>, source: SourceCode): Node | null {
  const initializer = stableConstInitializer(source, identifier);
  return initializer === null || !isUntouched(initializer.variable, source) ? null : unwrapExpression(initializer.value);
}

/** A helper whose only statement is the `fetch`, so nothing in it can change the init. */
function isPlainForwarder(callee: Node, source: SourceCode): boolean {
  const helper = localFunction(callee, source);
  return helper !== null && (helper.body?.type !== "BlockStatement" || helper.body.body.length === 1) && forwardedRequest(helper, source) !== null;
}

/** Every use only reads the object: a field, a spread, or `fetch` and helpers that do nothing else with it. */
function isUntouched(variable: TsVariable, source: SourceCode): boolean {
  const known = untouched.get(variable);
  if (known !== undefined) return known;
  const result = variable.references.every((reference) => {
    const value = outerExpression(reference.identifier);
    const use = parentOf(value);
    if (reference.isWrite()) return true;
    if (use?.type === "MemberExpression") return use.object === value && !isWrittenOrDeleted(use);
    if (use?.type === "CallExpression") return nativeFetchReference(unwrapExpression(use.callee), source) || isPlainForwarder(use.callee, source);
    return use !== null && READING_PARENTS.has(use.type);
  });
  untouched.set(variable, result);
  return result;
}

function isMutatingMethod(input: Node, source: SourceCode): boolean {
  const method = unwrapExpression(input);
  if (method.type === "ConditionalExpression") return isMutatingMethod(method.consequent, source) && isMutatingMethod(method.alternate, source);
  return MUTATING_METHODS.has(scopedStaticString(method, source)?.toUpperCase() ?? "");
}
