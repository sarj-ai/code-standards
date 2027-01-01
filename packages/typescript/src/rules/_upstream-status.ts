/** @fileoverview _upstream-status — Find error answers that repeat the status a provider gave to this server's own key. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { isFunction, isWrittenOrDeleted, outerExpression, parentOf, unconditionallyTerminates, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { calleeName, createLogMatcher } from "../utils/logging.js";
import { nativeFetchReference } from "../utils/native-fetch-reference.js";
import { isSecretName } from "../utils/secret-names.js";
import { enclosingFunction, localValue, stableConstInitializer } from "../utils/stable-value-binding.js";
import { binary, findVariable, getPropertyName, scopedStaticString } from "../utils/static-string.js";

type Call = ESTree.CallExpression | ESTree.NewExpression;
interface StatusRead { readonly member: Node; readonly upstream: TsVariable; }

const OK_STATUS = 200;
const REFUSED_STATUS = 401;
const MIN_ERROR_STATUS = 400;
const BODY_MEMBERS: ReadonlySet<string | null> = new Set(["arrayBuffer", "blob", "body", "bytes", "formData", "json", "text"]);
const OTHER_CREDENTIAL = /cookie/i;
/** `?key=` in the text before a template value. */
const QUERY_NAME = /[?&]([\w.-]+)=$/;
const ENV_NAME = /^[A-Z][A-Z0-9_]*$/;
const SERVER_WORDS: ReadonlySet<string> = new Set(["config", "key", "secret", "secrets", "settings"]);
const CALLER_WORDS: ReadonlySet<string> = new Set(["auth", "cookie", "cookies", "header", "headers", "req", "request", "session", "user"]);
const TEXT_METHODS: ReadonlySet<string | null> = new Set(["replace", "slice", "toString", "trim"]);
const HEADER_WRITES: ReadonlySet<string | null> = new Set(["append", "delete", "set"]);
const ENCODERS: ReadonlySet<string> = new Set(["Buffer.from", "btoa", "encodeURIComponent"]);
const LOGS = createLogMatcher();

/** The response whose status `status` repeats, when `answer` is this route's own error for a refusal of this server's key. */
export function upstreamStatus(answer: Call, status: Node, source: SourceCode): TsVariable | null {
  const read = statusRead(status, source);
  if (read === null || !isOwnBody(answer.arguments[0], source)) return null;
  const { member, upstream } = read;
  const [, end] = answer.range;
  return isServerFetch(upstream, answer, source) &&
    (followsFailure(answer, upstream, source) || followsFailure(member, upstream, source)) &&
    !upstream.references.some(({ identifier }) => identifier.range[0] < end && inspectsResponse(identifier, end, source))
    ? upstream : null;
}

/** An expression, or the initializer of the const that it names. */
function resolved(node: Node, source: SourceCode): Node {
  const value = unwrapChain(node);
  const constant = value.type === "Identifier" ? stableConstInitializer(source, value) : null;
  return constant === null ? value : resolved(constant.value, source);
}

/** `response.status`, also with a fallback, in a branch or behind a const. */
function statusRead(node: Node, source: SourceCode, seen = new Set<Node>()): StatusRead | null {
  const value = resolved(node, source);
  if (seen.has(value)) return null;
  seen.add(value);
  if (value.type === "LogicalExpression") return value.operator === "&&" ? null : statusRead(value.left, source, seen);
  if (value.type === "ConditionalExpression") return statusRead(value.consequent, source, seen) ?? statusRead(value.alternate, source, seen);
  if (value.type !== "MemberExpression" || getPropertyName(value) !== "status") return null;
  const object = unwrapExpression(value.object);
  const upstream = object.type === "Identifier" ? findVariable(source.getScope(object), object.name) : null;
  return upstream === null ? null : { member: value, upstream };
}

/** An object literal with a field of its own, so not a copy of the provider's body. */
function isOwnBody(node: Node | undefined, source: SourceCode): boolean {
  if (node === undefined) return false;
  const body = resolved(node, source);
  if (body.type === "CallExpression") return source.getText(body.callee) === "JSON.stringify" && isOwnBody(body.arguments[0], source);
  return body.type === "ObjectExpression" && body.properties.some((property) => property.type === "Property");
}

/** Every value of the variable is an awaited global `fetch` with this server's credential. */
function isServerFetch(upstream: TsVariable, answer: Node, source: SourceCode): boolean {
  if (upstream.defs.length !== 1 || upstream.defs[0]?.type !== "Variable") return false;
  const values = upstream.references.flatMap((reference) => {
    if (!reference.isWrite()) return [];
    const target = parentOf(reference.identifier);
    const isWhole = (target?.type === "VariableDeclarator" && target.id === reference.identifier) ||
      (target?.type === "AssignmentExpression" && target.left === reference.identifier && target.operator === "=");
    const value = isWhole && reference.writeExpr != null ? unwrapExpression(reference.writeExpr) : null;
    return value?.type === "Literal" && value.value === null ? [] : [value];
  });
  return values.length > 0 && values.every((value) => {
    const call = value?.type === "AwaitExpression" ? unwrapExpression(value.argument) : null;
    return call?.type === "CallExpression" && enclosingFunction(call) === enclosingFunction(answer) &&
      nativeFetchReference(call.callee, source) && sendsServerCredential(call, source);
  });
}

function sendsServerCredential({ arguments: [url, options] }: ESTree.CallExpression, source: SourceCode): boolean {
  const init = options === undefined ? null : constObject(options, source);
  const headers = init?.type === "ObjectExpression"
    ? init.properties.findLast((property) => property.type === "Property" && getPropertyName(property) === "headers") : undefined;
  const sent: SentHeaders = { credentials: url === undefined ? [] : [...urlCredentials(resolved(url, source))], unread: [], seen: new Set() };
  if (headers?.type === "Property") readHeaders(headers.value, sent, source);
  const seen = new Set<Node | TsVariable>();
  return sent.credentials.length > 0 && [...sent.credentials, ...sent.unread].every((value) => isServerValue(value, source, seen));
}

/** Like `resolved`, but a const object whose credential can change later stays unread. */
function constObject(node: Node, source: SourceCode): Node {
  const value = unwrapChain(node);
  const variable = value.type === "Identifier" ? findVariable(source.getScope(value), value.name) : null;
  return variable?.references.some(({ identifier }) => changesCredential(identifier, source)) === true ? value : resolved(value, source);
}

/** `headers.authorization = …`, `headers.set("authorization", …)` or `Object.assign(headers, …)`. */
function changesCredential(reference: Node, source: SourceCode): boolean {
  const object = outerExpression(reference);
  const use = parentOf(object);
  if (use?.type === "CallExpression") return use.arguments[0] === object && source.getText(use.callee) === "Object.assign";
  if (use?.type !== "MemberExpression" || use.object !== object) return false;
  if (isWrittenOrDeleted(use)) return mayNameCredential(getPropertyName(use));
  if (getPropertyName(use) === "headers") return changesCredential(use, source);
  const call = parentOf(use);
  return call?.type === "CallExpression" && call.callee === use && HEADER_WRITES.has(getPropertyName(use)) &&
    mayNameCredential(call.arguments[0] === undefined ? null : scopedStaticString(call.arguments[0], source));
}

/** A name that can't be read may be any name. */
function mayNameCredential(name: string | null | undefined): boolean {
  return name == null || name === "headers" || isCredentialHeader(name);
}

function isCredentialHeader(name: string): boolean {
  return isSecretName(name) || OTHER_CREDENTIAL.test(name);
}

function urlCredentials(url: Node): readonly Node[] {
  if (url.type !== "TemplateLiteral") return [];
  return url.expressions.filter((_, index) => {
    const name = QUERY_NAME.exec(url.quasis[index]?.value.cooked ?? "")?.[1];
    return name?.toLowerCase() === "key" || (name !== undefined && isSecretName(name));
  });
}

interface SentHeaders {
  readonly credentials: Node[];
  /** Parts that can't be read, and so could replace a credential. */
  readonly unread: Node[];
  readonly seen: Set<Node>;
}

function readHeaders(node: Node, sent: SentHeaders, source: SourceCode): void {
  const headers = constObject(node, source);
  if (sent.seen.has(headers)) return;
  sent.seen.add(headers);
  switch (headers.type) {
    case "ObjectExpression":
      for (const property of headers.properties) {
        if (property.type === "SpreadElement") {
          readHeaders(property.argument, sent, source);
          continue;
        }
        const name = getPropertyName(property) ?? "";
        if (isCredentialHeader(name)) sent.credentials.push(property.value);
      }
      return;
    case "ConditionalExpression":
      readHeaders(headers.consequent, sent, source);
      readHeaders(headers.alternate, sent, source);
      return;
    case "LogicalExpression":
      if (headers.operator !== "&&") readHeaders(headers.left, sent, source);
      readHeaders(headers.right, sent, source);
      return;
    case "NewExpression":
      if (calleeName(headers.callee) === "Headers" && headers.arguments[0] !== undefined) readHeaders(headers.arguments[0], sent, source);
      else sent.unread.push(headers);
      return;
    default:
      sent.unread.push(headers);
  }
}

/** Text, settings and secrets of this server. Anything that can come from the caller, or that is unclear, is not. */
function isServerValue(node: Node, source: SourceCode, seen: Set<Node | TsVariable>): boolean {
  const every = (...parts: readonly Node[]): boolean => parts.every((part) => isServerValue(part, source, seen));
  const value = unwrapChain(node);
  // Every part must be a server value, so a part that was read before has passed.
  if (seen.has(value)) return true;
  seen.add(value);
  switch (value.type) {
    case "Literal":
      return true;
    case "TemplateLiteral":
      return every(...value.expressions);
    case "BinaryExpression":
      return every(value.left, value.right);
    case "LogicalExpression":
      return value.operator === "&&" ? every(value.right) : every(value.left, value.right);
    case "ConditionalExpression":
      return every(value.consequent, value.alternate);
    case "AwaitExpression":
      return every(value.argument);
    case "MemberExpression":
      return (!value.computed || every(value.property)) && (chainNames(value).includes("env") || every(value.object));
    case "CallExpression":
      return isServerCall(value, source, every);
    case "Identifier":
      return value.name === "env" || isServerVariable(findVariable(source.getScope(value), value.name), source, seen);
    default:
      return false;
  }
}

/** An import, a module variable, or a local that only holds server values. */
function isServerVariable(variable: TsVariable | null, source: SourceCode, seen: Set<Node | TsVariable>): boolean {
  const definition = variable?.defs[0];
  if (variable === null) return false;
  if (seen.has(variable)) return true;
  seen.add(variable);
  if (definition?.type !== "Variable") return definition?.type === "ImportBinding";
  if (enclosingFunction(definition.node) === null) return true;
  const writes = variable.references.flatMap(({ writeExpr }) => writeExpr == null ? [] : [writeExpr as Node]);
  return writes.length > 0 && writes.every((written) => isServerValue(written, source, seen));
}

/** `getEnv("API_KEY")`, `loadSettings()` or an encoding of such a value; never a lookup by something of the caller. */
function isServerCall(call: ESTree.CallExpression, source: SourceCode, every: (...parts: readonly Node[]) => boolean): boolean {
  const callee = unwrapExpression(call.callee);
  if (!every(...call.arguments)) return false;
  if (ENCODERS.has(source.getText(callee))) return true;
  if (callee.type === "MemberExpression" && TEXT_METHODS.has(getPropertyName(callee))) return every(callee.object);
  const words = chainNames(callee).flatMap(splitIdentifier);
  const [name] = call.arguments;
  return !words.some((word) => CALLER_WORDS.has(word)) && (words.includes("env") || words.some((word) => SERVER_WORDS.has(word)) ||
    (callee.type === "Identifier" && name !== undefined && ENV_NAME.test(scopedStaticString(name, source) ?? "")));
}

/** The names in `a.b.c`. */
function chainNames(node: Node): readonly string[] {
  const value = unwrapChain(node);
  if (value.type === "Identifier") return [value.name];
  return value.type === "MemberExpression" ? [...chainNames(value.object), getPropertyName(value) ?? ""] : [];
}

/** Whether `node` runs only after a check has let the failures of `upstream` through. */
function followsFailure(node: Node, upstream: TsVariable, source: SourceCode): boolean {
  let current = node;
  for (let parent = parentOf(current); parent !== null && !isFunction(parent); parent = parentOf(current)) {
    const branch = current;
    const checks = checksBefore(parent, branch).filter(({ test }) => !isReplaced(upstream, test, node));
    const verdict = checks.reduce<boolean | null>((found, { test, outcome }) => failureVerdict(test, outcome, upstream, source) ?? found, null);
    if (verdict !== null) return verdict;
    current = parent;
  }
  return false;
}

interface Check { readonly test: Node; readonly outcome: boolean; }

/** The tests in `parent` that decide whether `branch` runs, each with the outcome that leads there. */
function checksBefore(parent: Node, branch: Node): readonly Check[] {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
    return parent.test === branch ? [] : [{ test: parent.test, outcome: parent.consequent === branch }];
  }
  if (parent.type !== "BlockStatement") return [];
  return parent.body.flatMap((statement) => statement.range[1] <= branch.range[0] && statement.type === "IfStatement" &&
    unconditionallyTerminates(statement.consequent) ? [{ test: statement.test, outcome: false }] : []);
}

function isReplaced(upstream: TsVariable, after: Node, before: Node): boolean {
  return upstream.references.some((reference) => reference.isWrite() &&
    reference.identifier.range[0] > after.range[1] && reference.identifier.range[1] < before.range[0]);
}

/** True when failures go on past `test` with `outcome` and successes don't, false when no failure does, else null. */
function failureVerdict(test: Node, outcome: boolean, upstream: TsVariable, source: SourceCode): boolean | null {
  if (letsFailureThrough(test, outcome, { upstream, source, known: new Map() })) return true;
  return everyFailureGives(test, !outcome, { upstream, source, known: new Map() }) ? false : null;
}

interface Question {
  readonly upstream: TsVariable;
  readonly source: SourceCode;
  /** Answers by node and outcome, so chains of constants stay cheap. */
  readonly known: Map<Node, Map<boolean, boolean>>;
}

function remembered(node: Node, outcome: boolean, { known }: Question, answer: () => boolean): boolean {
  const answers = known.get(node) ?? new Map<boolean, boolean>();
  known.set(node, answers);
  const earlier = answers.get(outcome);
  if (earlier !== undefined) return earlier;
  answers.set(outcome, false);
  const result = answer();
  answers.set(outcome, result);
  return result;
}

/** Whether `test` gives `outcome` for a failure reply, and not for every success reply. */
function letsFailureThrough(test: Node, outcome: boolean, question: Question): boolean {
  const value = resolved(test, question.source);
  return remembered(value, outcome, question, () => {
    if (value.type === "UnaryExpression") return value.operator === "!" && letsFailureThrough(value.argument, !outcome, question);
    if (value.type === "LogicalExpression") return letsFailureThrough(value.left, outcome, question) || letsFailureThrough(value.right, outcome, question);
    return separates(value, outcome, question);
  });
}

/** Whether `test` gives `outcome` for every failure reply. */
function everyFailureGives(test: Node, outcome: boolean, question: Question): boolean {
  const value = resolved(test, question.source);
  return remembered(value, outcome, question, () => {
    if (value.type === "UnaryExpression") return value.operator === "!" && everyFailureGives(value.argument, !outcome, question);
    if (value.type !== "LogicalExpression") return separates(value, outcome, question);
    const [left, right] = [everyFailureGives(value.left, outcome, question), everyFailureGives(value.right, outcome, question)];
    return value.operator === (outcome ? "||" : "&&") ? left || right : left && right;
  });
}

/** `response.ok` or a comparison of the status that is `outcome` for failures only. */
function separates(value: Node, outcome: boolean, { upstream, source }: Question): boolean {
  if (value.type === "MemberExpression") {
    const object = unwrapExpression(value.object);
    return !outcome && getPropertyName(value) === "ok" && object.type === "Identifier" &&
      findVariable(source.getScope(object), object.name) === upstream;
  }
  if (value.type !== "BinaryExpression") return false;
  const limit = unwrapExpression(value.right);
  return limit.type === "Literal" && statusRead(value.left, source)?.upstream === upstream &&
    binary(value.operator, REFUSED_STATUS, limit.value)?.value === outcome &&
    binary(value.operator, OK_STATUS, limit.value)?.value === !outcome;
}

/** Whether this use of the response, before the offset `end`, can choose an answer by its status. */
function inspectsResponse(use: Node, end: number, source: SourceCode): boolean {
  const value = outerExpression(use);
  const parent = parentOf(value);
  if (parent?.type === "CallExpression" && isBodyReader(parent, value, source)) return false;
  const seen = new Set<Node>();
  if (parent?.type !== "MemberExpression" || parent.object !== value) return inspectsStatus(use, end, source, seen);
  const name = getPropertyName(parent);
  return name === null || (name === "status" && inspectsStatus(parent, end, source, seen));
}

/** A function in this file that only reads the body of the response it gets. */
function isBodyReader(call: ESTree.CallExpression, response: Node, source: SourceCode): boolean {
  const callee = unwrapExpression(call.callee);
  const helper = callee.type === "Identifier" ? localValue(source, callee) : null;
  const parameter = helper !== null && isFunction(helper) ? helper.params[call.arguments.findIndex((argument) => argument === response)] : undefined;
  const received = helper !== null && parameter?.type === "Identifier"
    ? source.getDeclaredVariables(helper).find(({ name }) => name === parameter.name) : undefined;
  return received?.references.every(({ identifier }) => {
    const member = parentOf(identifier);
    return member?.type === "MemberExpression" && member.object === identifier && BODY_MEMBERS.has(getPropertyName(member));
  }) ?? false;
}

function inspectsStatus(use: Node, end: number, source: SourceCode, seen: Set<Node>): boolean {
  if (seen.has(use)) return false;
  seen.add(use);
  const value = outerExpression(use);
  const parent = parentOf(value);
  switch (parent?.type) {
    case "ChainExpression":
    case "LogicalExpression":
    case "ObjectExpression":
    case "Property":
      return inspectsStatus(parent, end, source, seen);
    case "ConditionalExpression":
      return parent.test !== value && inspectsStatus(parent, end, source, seen);
    case "BinaryExpression":
      return parent.operator !== "+" && !separatesFailures(parent);
    case "CallExpression":
    case "NewExpression":
      return passesStatusOn(parent, end, source, seen);
    case "VariableDeclarator": {
      if (parent.id === value) return false;
      const name = parent.id.type === "Identifier" ? findVariable(source.getScope(parent), parent.id.name) : null;
      return name === null || name.references.some((reference) => !reference.isWrite() &&
        reference.identifier.range[0] < end && inspectsStatus(reference.identifier, end, source, seen));
    }
    case "AssignmentExpression":
      return parent.left !== value;
    case "ExpressionStatement":
    case "IfStatement":
    case "ReturnStatement":
    case "TemplateLiteral":
    case "ThrowStatement":
    case "UnaryExpression":
      return false;
    default:
      return true;
  }
}

/** Logs, responses and thrown errors only carry the status; any other function may check it. */
function passesStatusOn(call: Call, end: number, source: SourceCode, seen: Set<Node>): boolean {
  if (LOGS.isLoggingCall(call) || parentOf(call)?.type === "ThrowStatement") return false;
  const name = calleeName(call.callee);
  if (name === "stringify" || name === "String") return inspectsStatus(call, end, source, seen);
  return name !== "json" && name !== "Response" && name !== "NextResponse";
}

/** A comparison that treats every failure alike, so it separates failures from successes only. */
function separatesFailures({ operator, right }: Pick<ESTree.BinaryExpression, "operator" | "right">): boolean {
  const limit = unwrapExpression(right);
  return limit.type === "Literal" && (limit.value === null || (typeof limit.value === "number" &&
    (limit.value < MIN_ERROR_STATUS || (limit.value === MIN_ERROR_STATUS && (operator === ">=" || operator === "<")))));
}
