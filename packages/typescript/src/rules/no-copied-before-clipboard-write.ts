/** @fileoverview no-copied-before-clipboard-write — "Copied" may only appear once the browser has accepted the clipboard write. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { stableFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { isGlobalNavigator } from "./_is-global-navigator.js";
import { calledName, isProductCode, some, someValue, words } from "./_server-reads.js";

const NAME = "no-copied-before-clipboard-write";
const COPIED = /\bcopied\b|(?<!\p{L})تم (?:ال)?نسخ|(?<!\p{L})ن\u064fس\u0650?خ(?:\u064e?ت)?(?!\p{L})/u;
const SUCCESS = /\b(?:done|saved|success(?:ful(?:ly)?)?)\b/u;
const NOT_COPIED =
  /\b(?:before|cannot|could|danger|denied|destructive|errors?|fail(?:ed|ure)?|if|no|not|nothing|un(?:able|successful)|warn(?:ing)?|will)\b|n['’]t\b|(?<!\p{L})(?:ما|لم|لن|لا|ليس|غير|عدم|تعذر|فشل|خطأ)(?!\p{L})/u;
const SETTER = /^set[A-Z]/u;
const TIMER = /^set(?:Timeout|Interval|Immediate)$/u;
const RESET_WORD = /\b(?:clear|copying|errors?|fail(?:ed|ure)?|idle|loading|none|pending|reset)\b/u;
const DIRECT_NOTICE_NAME = /^(?:(?:add|display|enqueue|open|push|show|trigger)(?:Message|Notif(?:ication)?|Snackbar|Toast)|notify|snackbar|toast)$/iu;
const NOTICE_OBJECT = /^(?:message|notif(?:ication|ier)|snackbar|toast)$/iu;
const OTHER_NOTICE = /^(?:clear|close|destroy|dismiss|error|hide|loading|promise|remove|reset|update|warn(?:ing)?)$/u;
const ERROR_NOTICE = /^(?:error|warn(?:ing)?)$/u;
const LOGGING = /^(?:console|log(?:ger)?|Sentry)\.|^(?:capture|log|report)[A-Z]\w*$/u;
// Neither says anything to the user nor does work that a success message could be about.
const BARE_SIDE_CALL = /^(?:clear|set)[A-Z]\w*$/u;
const EVENT_CALL = /^(?:preventDefault|stopPropagation)$/u;
const PURE_HELPER: ReadonlySet<string> = new Set([
  "Boolean",
  "Number",
  "String",
  "concat",
  "encodeURIComponent",
  "entries",
  "filter",
  "flat",
  "flatMap",
  "format",
  "fromEntries",
  "join",
  "keys",
  "map",
  "reduce",
  "replace",
  "replaceAll",
  "slice",
  "split",
  "stringify",
  "t",
  "toFixed",
  "toLocaleLowerCase",
  "toLocaleString",
  "toLocaleUpperCase",
  "toLowerCase",
  "toString",
  "toUpperCase",
  "trim",
  "trimEnd",
  "trimStart",
  "values",
]);

interface UncheckedWrite {
  readonly call: Node;
  // Where a success message would claim that the write worked.
  readonly body: readonly Node[];
  // Whether `body` is the enclosing block where surrounding statements can be other work.
  readonly isOuterBlock: boolean;
  // `finally` legitimately marks work as finished (`setDone(true)`), so only explicit "copied" claims report there.
  readonly copiedOnly?: boolean;
  // Unconditional `finally` without a recovering or error-reporting `catch` fires any non-error notice even on failure.
  readonly anyNotice?: boolean;
  // Extra real work inside `try` before `await write` suppresses generic `SUCCESS`/`anyNotice`, not explicit `COPIED`.
  readonly hasOtherWork?: boolean;
}

interface TryWriteMatch {
  readonly index: number;
  readonly statement: Node;
  readonly awaitedCall: Node | null;
  readonly unawaitedTargets: readonly UncheckedWrite[];
}

interface QuietOptions {
  readonly allowErrorNotice: boolean;
  readonly exitExitsEnclosing: boolean;
}

function expressionOf(node: Node): Node {
  return unwrapChain(node.type === "ExpressionStatement" ? node.expression : node);
}

function bodyOf(fn: Node | undefined): readonly Node[] {
  if (fn === undefined || !isFunction(fn) || fn.body === null) return [];
  return fn.body.type === "BlockStatement" ? fn.body.body : [fn.body];
}

function isDirectWrite(input: Node, source: SourceCode): boolean {
  const node = expressionOf(input);
  if (node.type === "AwaitExpression") return isDirectWrite(node.argument, source);
  if (node.type === "ReturnStatement") return node.argument !== null && isDirectWrite(node.argument, source);
  if (node.type !== "CallExpression") return false;
  const callee = unwrapChain(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const clipboard = unwrapChain(callee.object);
  return /^write(?:Text)?$/u.test(getPropertyName(callee) ?? "") && clipboard.type === "MemberExpression" &&
    getPropertyName(clipboard) === "clipboard" && isGlobalNavigator(clipboard.object, source);
}

function isWrite(input: Node, source: SourceCode): boolean {
  if (isDirectWrite(input, source)) return true;
  const node = expressionOf(input);
  if (node.type === "AwaitExpression") return isWrite(node.argument, source);
  if (node.type !== "CallExpression") return false;
  const wrapper = bodyOf(stableFunction(source, unwrapChain(node.callee)) ?? undefined);
  return wrapper.length === 1 && wrapper.every((statement) => isDirectWrite(statement, source));
}

function noticeCallKind(call: ESTree.CallExpression): "error" | "other" | "success" | null {
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier") return DIRECT_NOTICE_NAME.test(callee.name) ? "success" : null;
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee) ?? "";
  if (DIRECT_NOTICE_NAME.test(method)) return "success";
  const object = unwrapChain(callee.object);
  if (object.type !== "Identifier" || !NOTICE_OBJECT.test(object.name)) return null;
  if (ERROR_NOTICE.test(method)) return "error";
  return OTHER_NOTICE.test(method) ? "other" : "success";
}

// The handler of a refusal does not exit, update state, or run a fallback, so execution falls through as if it worked.
function isQuiet(handler: Node, source: SourceCode, options: QuietOptions): boolean {
  let quiet = true;
  const visit = (node: Node): void => {
    if (!quiet) return;
    if (
      node.type === "AssignmentExpression" ||
      node.type === "UpdateExpression" ||
      node.type === "ThrowStatement" ||
      node.type === "BreakStatement" ||
      node.type === "ContinueStatement"
    ) {
      quiet = false;
      return;
    }
    if (node.type === "ReturnStatement") {
      if (options.exitExitsEnclosing) {
        quiet = false;
        return;
      }
      if (node.argument !== null) visit(node.argument);
      return;
    }
    if (node.type === "CallExpression") {
      if (LOGGING.test(source.getText(node.callee)) || options.allowErrorNotice && noticeCallKind(node) === "error") return;
      quiet = false;
      return;
    }
    forEachAstChild(node, source.visitorKeys, (child) => {
      visit(child);
    });
  };
  visit(handler);
  return quiet;
}

function uncheckedWrites(statement: Node, block: readonly Node[], source: SourceCode): readonly UncheckedWrite[] {
  if (statement.type === "TryStatement") return tryUncheckedWrites(statement, block, source);
  if (statement.type === "ReturnStatement") {
    return statement.argument === null
      ? []
      : expressionUncheckedWrites(statement.argument, [], source).filter((target) => !target.isOuterBlock);
  }
  if (statement.type !== "ExpressionStatement") return [];
  return expressionUncheckedWrites(expressionOf(statement), block, source);
}

function tryUncheckedWrites(statement: ESTree.TryStatement, block: readonly Node[], source: SourceCode): readonly UncheckedWrite[] {
  const tryBody = statement.block.body;
  const match = findTryWrite(tryBody, block, source);
  if (match === null) return [];
  const before = tryBody.slice(0, match.index);
  const after = tryBody.slice(match.index + 1);
  if (after.some((other) => isOtherWork(other, source) || claims(other, source, COPIED) || claims(other, source, SUCCESS))) {
    return [];
  }
  const hasOtherWork = before.some((other) => isOtherWork(other, source));
  if (match.awaitedCall !== null) return awaitedTryTargets(statement, match.awaitedCall, block, hasOtherWork, source);
  const outerTargets = match.unawaitedTargets
    .filter((target) => target.isOuterBlock)
    .map((target) => (hasOtherWork ? { ...target, hasOtherWork: true } : target));
  const [first] = outerTargets;
  if (statement.finalizer === null || first === undefined) return outerTargets;
  const silentCatch = statement.handler === null ||
    isQuiet(statement.handler.body, source, { allowErrorNotice: false, exitExitsEnclosing: true });
  return [
    ...outerTargets,
    {
      call: first.call,
      body: statement.finalizer.body,
      isOuterBlock: false,
      copiedOnly: true,
      anyNotice: silentCatch,
      hasOtherWork,
    },
  ];
}

function findTryWrite(tryBody: readonly Node[], block: readonly Node[], source: SourceCode): TryWriteMatch | null {
  let match: TryWriteMatch | null = null;
  for (const [index, candidate] of tryBody.entries()) {
    const expr = expressionOf(candidate);
    if (expr.type === "AwaitExpression" && isWrite(expr, source)) {
      if (match !== null) return null;
      match = { index, statement: candidate, awaitedCall: expr.argument, unawaitedTargets: [] };
      continue;
    }
    if (candidate.type !== "ExpressionStatement") continue;
    const found = expressionUncheckedWrites(expr, block, source);
    if (found.length === 0) continue;
    if (match !== null) return null;
    match = { index, statement: candidate, awaitedCall: null, unawaitedTargets: found };
  }
  return match;
}

function awaitedTryTargets(
  statement: ESTree.TryStatement,
  awaitedCall: Node,
  block: readonly Node[],
  hasOtherWork: boolean,
  source: SourceCode,
): readonly UncheckedWrite[] {
  if (statement.handler === null) {
    return statement.finalizer === null
      ? []
      : [{ call: awaitedCall, body: statement.finalizer.body, isOuterBlock: false, copiedOnly: true, anyNotice: true, hasOtherWork }];
  }
  if (!isQuiet(statement.handler.body, source, { allowErrorNotice: true, exitExitsEnclosing: true })) return [];
  const silentCatch = isQuiet(statement.handler.body, source, { allowErrorNotice: false, exitExitsEnclosing: true });
  const targets: UncheckedWrite[] = [{ call: awaitedCall, body: block, isOuterBlock: true, hasOtherWork }];
  if (statement.finalizer !== null) {
    targets.push({
      call: awaitedCall,
      body: statement.finalizer.body,
      isOuterBlock: false,
      copiedOnly: true,
      anyNotice: silentCatch,
      hasOtherWork,
    });
  }
  return targets;
}

function expressionUncheckedWrites(input: Node, block: readonly Node[], source: SourceCode): readonly UncheckedWrite[] {
  const unwrapped = unwrapWriteWrapper(unwrapChain(input));
  if (unwrapped === null) return [];
  const { isAwaited } = unwrapped;
  let { node } = unwrapped;
  const outerCatch = promiseStep(node, "catch");
  const innerFinally = outerCatch === null ? null : promiseStep(outerCatch.promise, "finally");
  if (outerCatch !== null && innerFinally !== null) {
    return finallyUncheckedWrites(innerFinally, block, isAwaited, outerCatch.handlers[0], source);
  }
  const settled = promiseStep(node, "finally");
  if (settled !== null) return finallyUncheckedWrites(settled, block, isAwaited, undefined, source);
  let body = block;
  let isOuterBlock = true;
  const then = promiseStep(node, "then");
  if (then !== null) {
    const [next, ...others] = then.handlers;
    // A parameter can carry what the handler of the refusal returned.
    if (next === undefined || others.length > 0 || !isFunction(next) || next.params.length > 0) return [];
    body = bodyOf(next);
    isOuterBlock = false;
    node = then.promise;
  }
  const caught = promiseStep(node, "catch");
  if (caught === null) {
    return then === null && !isAwaited && isWrite(node, source) ? [{ call: node, body, isOuterBlock }] : [];
  }
  const swallowed = isSwallowedHandler(caught.handlers[0], source, { allowErrorNotice: true, exitExitsEnclosing: false });
  return swallowed && isWrite(caught.promise, source) ? [{ call: caught.promise, body, isOuterBlock }] : [];
}

function unwrapWriteWrapper(input: Node): { readonly node: Node; readonly isAwaited: boolean } | null {
  let node = input;
  const isAwaited = node.type === "AwaitExpression";
  if (node.type === "AwaitExpression" || node.type === "UnaryExpression" && node.operator === "void") node = unwrapChain(node.argument);
  if (node.type === "CallExpression" && calledName(node.callee) === "fireAndForget") {
    const [work, ...labels] = node.arguments;
    if (work === undefined || labels.some((label) => label.type !== "Literal" && label.type !== "TemplateLiteral")) return null;
    node = unwrapChain(work);
  }
  return { node, isAwaited };
}

function finallyUncheckedWrites(
  settled: { readonly promise: Node; readonly handlers: readonly Node[] },
  block: readonly Node[],
  isAwaited: boolean,
  outerCatchHandler: Node | undefined,
  source: SourceCode,
): readonly UncheckedWrite[] {
  const [next, ...others] = settled.handlers;
  if (next === undefined || others.length > 0 || !isFunction(next)) return [];
  const caught = promiseStep(settled.promise, "catch");
  const writeCall = caught === null ? settled.promise : caught.promise;
  if (!isWrite(writeCall, source)) return [];
  const catchHandler = caught === null ? outerCatchHandler : caught.handlers[0];
  const outerSwallowed = catchHandler !== undefined &&
    isSwallowedHandler(catchHandler, source, { allowErrorNotice: true, exitExitsEnclosing: false });
  if (caught !== null && !outerSwallowed) return [];
  const silentCatch = catchHandler === undefined ||
    isSwallowedHandler(catchHandler, source, { allowErrorNotice: false, exitExitsEnclosing: false });
  const targets: UncheckedWrite[] = [{ call: writeCall, body: bodyOf(next), isOuterBlock: false, copiedOnly: true, anyNotice: silentCatch }];
  if (block.length > 0 && (!isAwaited && catchHandler === undefined || outerSwallowed)) {
    targets.push({ call: writeCall, body: block, isOuterBlock: true });
  }
  return targets;
}

function isSwallowedHandler(handler: Node | undefined, source: SourceCode, options: QuietOptions): boolean {
  if (handler === undefined) return false;
  return isFunction(handler)
    ? handler.body === null || isQuiet(handler.body, source, options)
    : LOGGING.test(source.getText(handler));
}

function promiseStep(node: Node, method: "catch" | "finally" | "then"): { readonly promise: Node; readonly handlers: readonly Node[] } | null {
  const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : null;
  return node.type === "CallExpression" && callee?.type === "MemberExpression" && getPropertyName(callee) === method
    ? { promise: unwrapChain(callee.object), handlers: node.arguments } : null;
}

function isEmpty(input: Node): boolean {
  const node = unwrapChain(input);
  return node.type === "Literal" && !node.value || node.type === "Identifier" && node.name === "undefined";
}

function isResetValue(input: Node): boolean {
  const node = unwrapChain(input);
  if (node.type === "Literal") {
    return node.value === false || node.value === null || node.value === "" ||
      typeof node.value === "string" && RESET_WORD.test(words(node.value));
  }
  if (node.type === "Identifier") return node.name === "undefined";
  return node.type === "MemberExpression" && RESET_WORD.test(words(getPropertyName(node) ?? ""));
}

function objectClaims(object: ESTree.ObjectExpression, source: SourceCode, text: RegExp, setterSays: boolean): boolean {
  for (const entry of object.properties) {
    if (entry.type !== "Property") continue;
    const key = entry.key.type === "Identifier"
      ? entry.key.name
      : entry.key.type === "Literal" && typeof entry.key.value === "string"
        ? entry.key.value
        : "";
    const keyWords = words(key);
    const val = unwrapChain(entry.value);
    if (isResetValue(val)) continue;
    const valText = words(source.getText(val));
    if (text.test(valText) && !NOT_COPIED.test(valText)) return true;
    const keyMatches = text.test(keyWords) || setterSays && (entry.computed || !RESET_WORD.test(keyWords));
    if (keyMatches && !NOT_COPIED.test(valText)) return true;
  }
  return false;
}

function setterArgClaims(input: Node, source: SourceCode, text: RegExp, setterSays: boolean): boolean {
  const node = unwrapChain(input);
  if (isEmpty(node) || isResetValue(node)) return false;
  if (node.type === "ObjectExpression") return objectClaims(node, source, text, setterSays);
  if (isFunction(node)) {
    if (node.body === null) return false;
    let hasObject = false;
    let objectMatched = false;
    someValue(node.body, (part) => {
      if (part.type !== "ObjectExpression") return false;
      hasObject = true;
      if (objectClaims(part, source, text, setterSays)) objectMatched = true;
      return objectMatched;
    });
    if (hasObject) return objectMatched;
    if (someValue(node.body, isResetValue)) return false;
    const said = words(source.getText(node.body));
    return (setterSays || text.test(said)) && !NOT_COPIED.test(said);
  }
  const said = words(source.getText(node));
  if (RESET_WORD.test(said)) return false;
  return (setterSays || text.test(said)) && !NOT_COPIED.test(said);
}

function claims(statement: Node, source: SourceCode, text: RegExp): boolean {
  const call = expressionOf(statement);
  if (call.type !== "CallExpression") return false;
  const name = calledName(unwrapChain(call.callee)) ?? "";
  if (SETTER.test(name) && !TIMER.test(name)) {
    const nameWords = words(name);
    const setterSays = text.test(nameWords) && !NOT_COPIED.test(nameWords);
    return call.arguments.some((arg) => setterArgClaims(arg, source, text, setterSays));
  }
  if (noticeCallKind(call) !== "success" || call.arguments.every(isEmpty)) return false;
  const said = words(source.getText(call));
  return text.test(said) && !NOT_COPIED.test(said);
}

function claimsNotice(statement: Node, source: SourceCode): boolean {
  const call = expressionOf(statement);
  if (call.type !== "CallExpression") return false;
  const name = calledName(unwrapChain(call.callee)) ?? "";
  if (SETTER.test(name) || noticeCallKind(call) !== "success" || call.arguments.every(isEmpty)) return false;
  return !NOT_COPIED.test(words(source.getText(call)));
}

// Work of its own may be what a word like "done" is about.
function isOtherWork(statement: Node, source: SourceCode): boolean {
  if (statement.type === "VariableDeclaration") {
    return some(statement, (part) =>
      part.type === "AwaitExpression" ||
      part.type === "CallExpression" && !PURE_HELPER.has(calledName(unwrapChain(part.callee)) ?? ""),
    );
  }
  const call = expressionOf(statement);
  return call.type !== "CallExpression" || !isSideCall(call) && !claims(statement, source, SUCCESS);
}

function isSideCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier") return BARE_SIDE_CALL.test(callee.name);
  if (callee.type !== "MemberExpression") return false;
  const name = getPropertyName(callee) ?? "";
  return EVENT_CALL.test(name) || TIMER.test(name);
}

function targetReports(
  write: UncheckedWrite,
  statement: Node | null,
  outerStatements: readonly Node[],
  isFunctionBody: boolean,
  source: SourceCode,
): boolean {
  const others = statement === null ? write.body : write.body.filter((other) => other !== statement);
  const outerOthers = statement === null ? outerStatements : outerStatements.filter((other) => other !== statement);
  const outerHasOtherWork = write.hasOtherWork === true || outerOthers.some((other) => isOtherWork(other, source));
  const isOnlyWork = write.copiedOnly !== true && isFunctionBody && !outerHasOtherWork && !others.some((other) => isOtherWork(other, source));
  const allowAnyNotice = write.anyNotice === true && !outerHasOtherWork;
  return others.some(
    (other) =>
      claims(other, source, COPIED) ||
      isOnlyWork && claims(other, source, SUCCESS) ||
      allowAnyNotice && claimsNotice(other, source),
  );
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Show that something was copied only after the clipboard write succeeded.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      copiedTooEarly:
        "The user is told that this was copied even when the browser refuses the clipboard write, and then pastes something else. Await the write in `try`, show the success inside `try` after `await`, and in `catch` show an error or the text to copy by hand.",
    },
  },
  createOnce(context) {
    const reported = new Set<Node>();
    const reportOnce = (node: Node) => {
      if (reported.has(node)) return;
      reported.add(node);
      context.report({ node, messageId: "copiedTooEarly" });
    };
    const checkStatements = (statements: readonly Node[], isFunctionBody: boolean) => {
      const source = context.sourceCode;
      for (const statement of statements) {
        const targets = uncheckedWrites(statement, statements, source);
        for (const write of targets) {
          if (targetReports(write, statement, statements, isFunctionBody, source)) {
            reportOnce(write.call);
            break;
          }
        }
      }
    };
    return {
      before() {
        reported.clear();
        return context.sourceCode.text.includes("clipboard") && isProductCode(context);
      },
      BlockStatement(node: ESTree.BlockStatement) {
        checkStatements(node.body, isFunction(parentOf(node) ?? node));
      },
      SwitchCase(node: ESTree.SwitchCase) {
        checkStatements(node.consequent, false);
      },
      ArrowFunctionExpression(node: ESTree.ArrowFunctionExpression) {
        if (node.body.type === "BlockStatement") return;
        const source = context.sourceCode;
        for (const write of expressionUncheckedWrites(node.body, [], source)) {
          if (targetReports(write, null, [], true, source)) {
            reportOnce(write.call);
            break;
          }
        }
      },
    };
  },
});
