/**
 * @fileoverview fastify-error-handler-keeps-status — keep the status of Fastify's own request errors in a custom error handler.
 *
 * `setErrorHandler` replaces the default handler, which answers a malformed, oversized or unsupported body with the
 * error's own `statusCode`. A handler that knows only the application's error classes turns those replies into 500.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsReference, type TsVariable } from "../types.js";
import { isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { calleeName, createLogMatcher } from "../utils/logging.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, localValue, stableConstInitializer, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticPropertyName, staticValue } from "../utils/static-string.js";
import { importsFastify, isFastifyReceiver } from "./_fastify.js";
import { importBinding } from "./_import-binding.js";

const NAME = "fastify-error-handler-keeps-status";
const STATUS_METHODS: ReadonlySet<string> = new Set(["code", "status"]);
const REPORT_METHODS: ReadonlySet<string> = new Set(["captureException", "recordException"]);
const TEXT_MEMBERS: ReadonlySet<string> = new Set(["message", "stack"]);
/** Uses of an instance that add no route with a body and no code that could. */
const BODYLESS_METHODS: ReadonlySet<string> = new Set(["addHook", "close", "get", "head", "listen", "ready", "setErrorHandler", "setNotFoundHandler"]);
const LOGS = createLogMatcher();

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

function handlerFunction(argument: Node | undefined, source: SourceCode): FunctionNode | null {
  const value = argument === undefined ? null : unwrapExpression(argument);
  const resolved = value?.type === "Identifier" ? localValue(source, value) : value;
  const target = resolved === null ? null : unwrapExpression(resolved);
  return target !== null && isFunction(target) ? target : null;
}

function parameterVariable(target: FunctionNode, index: number, source: SourceCode): TsVariable | null {
  const parameter = target.params[index];
  return parameter?.type === "Identifier" ? declaredVariable(parameter, source) : null;
}

function declaredVariable(name: Identifier, source: SourceCode): TsVariable | null {
  return findVariable(source.getScope(name), name.name);
}

/** Whether `expression` names an error class of the application or of a library other than Fastify. */
function isForeignErrorClass(expression: Node, source: SourceCode): boolean {
  let root = unwrapExpression(expression);
  while (root.type === "MemberExpression") root = unwrapExpression(root.object);
  if (root.type !== "Identifier") return false;
  const imported = importBinding(source, root);
  if (imported !== null) return imported.source !== "fastify" && !imported.source.startsWith("@fastify/");
  const definitions = findVariable(source.getScope(root), root.name)?.defs ?? [];
  return root === unwrapExpression(expression) && definitions.length === 1 && definitions[0]?.type === "ClassName";
}

/** Whether `test` being `outcome` proves that an error is one of the foreign classes. `subject` limits which error. */
function provesForeign(test: Node, outcome: boolean, subject: TsVariable | null, source: SourceCode): boolean {
  const value = unwrapExpression(test);
  if (value.type === "UnaryExpression" && value.operator === "!") return provesForeign(value.argument, !outcome, subject, source);
  if (value.type === "LogicalExpression" && value.operator !== "??") {
    const left = provesForeign(value.left, outcome, subject, source);
    const right = provesForeign(value.right, outcome, subject, source);
    return (value.operator === "&&") === outcome ? left || right : left && right;
  }
  if (!outcome || value.type !== "BinaryExpression" || value.operator !== "instanceof") return false;
  const error = unwrapExpression(value.left);
  return error.type === "Identifier" && isForeignErrorClass(value.right, source) &&
    (subject === null || findVariable(source.getScope(error), error.name) === subject);
}

/** Whether `node` runs only for an error of a foreign class. */
function runsForForeignOnly(node: Node, subject: TsVariable | null, source: SourceCode): boolean {
  let child = node;
  for (let parent = parentOf(child); parent !== null; child = parent, parent = parentOf(child)) {
    if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") {
      if (child !== parent.test && provesForeign(parent.test, child === parent.consequent, subject, source)) return true;
    } else if (parent.type === "LogicalExpression" && child === parent.right && parent.operator !== "??") {
      if (provesForeign(parent.left, parent.operator === "&&", subject, source)) return true;
    } else if (parent.type === "BlockStatement") {
      const earlier = parent.body.slice(0, parent.body.findIndex((statement) => statement === child));
      if (earlier.some((statement) => statement.type === "IfStatement" && unconditionallyTerminates(statement.consequent) &&
        provesForeign(statement.test, false, subject, source))) return true;
    }
  }
  return false;
}

/** Whether no read of the error can tell a Fastify error apart or pass it to code that could. */
function ignoresFastifyErrors(error: TsVariable, source: SourceCode, followed: Set<TsVariable>, mayReturn: boolean): boolean {
  if (followed.has(error)) return true;
  followed.add(error);
  return error.references.every((reference) => isHarmlessRead(reference, error, source, followed, mayReturn));
}

function isHarmlessRead(reference: TsReference, error: TsVariable, source: SourceCode, followed: Set<TsVariable>, mayReturn: boolean): boolean {
  if (reference.isWrite()) return reference.init === true;
  const node = outerExpression(reference.identifier);
  const parent = parentOf(node);
  if (parent === null) return false;
  if (typeOnlyReference(reference) || isOnlyDescribed(node) || runsForForeignOnly(node, error, source)) return true;
  if (parent.type === "BinaryExpression" && parent.operator === "instanceof" && parent.left === node) {
    const type = unwrapExpression(parent.right);
    return isForeignErrorClass(type, source) || (type.type === "Identifier" && type.name === "Error" && isUnshadowedGlobal(source, type));
  }
  if (parent.type === "ReturnStatement") return mayReturn;
  if (parent.type === "CallExpression" && parent.callee !== node) return isHarmlessHelper(parent, node, source, followed);
  return isHarmlessCopy(node, source, followed, mayReturn);
}

/** Whether the value is only logged, reported or copied into the reply's text. */
function isOnlyDescribed(node: Node): boolean {
  const member = parentOf(node);
  const isText = member?.type === "MemberExpression" && member.object === node && TEXT_MEMBERS.has(getPropertyName(member) ?? "");
  let child = node;
  for (let parent = parentOf(child); parent !== null && !isFunction(parent); child = parent, parent = parentOf(child)) {
    if (parent.type !== "CallExpression" || child === parent.callee) continue;
    const name = calleeName(parent.callee);
    return LOGS.isLoggingCall(parent) || (name !== null && (REPORT_METHODS.has(name) || (isText && name === "send")));
  }
  return false;
}

/** Follow `const copy = value`. */
function isHarmlessCopy(value: Node, source: SourceCode, followed: Set<TsVariable>, mayReturn: boolean): boolean {
  const declarator = parentOf(outerExpression(value));
  if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "Identifier" || !isConstDeclaration(parentOf(declarator))) return false;
  const copy = declaredVariable(declarator.id, source);
  return copy !== null && ignoresFastifyErrors(copy, source, followed, mayReturn);
}

/** Follow an error into a function of the same file, and the error that function gives back. */
function isHarmlessHelper(call: ESTree.CallExpression, argument: Node, source: SourceCode, followed: Set<TsVariable>): boolean {
  const index = call.arguments.findIndex((item) => item === argument);
  const helper = handlerFunction(call.callee, source);
  if (helper === null || call.arguments.slice(0, index).some((item) => item.type === "SpreadElement")) return false;
  const parameter = parameterVariable(helper, index, source);
  if (parameter === null || !ignoresFastifyErrors(parameter, source, followed, true)) return false;
  return parentOf(outerExpression(call))?.type === "ExpressionStatement" || isHarmlessCopy(call, source, followed, false);
}

/** Whether this file only gives the instance GET and HEAD routes without options. Fastify parses and validates nothing for them. */
function receivesNoBody(receiver: Node, source: SourceCode): boolean {
  const app = unwrapExpression(receiver);
  const variable = app.type === "Identifier" ? findVariable(source.getScope(app), app.name) : null;
  if (variable?.defs[0]?.type !== "Variable") return false;
  let readsOnly = false;
  return variable.references.every((reference) => {
    if (reference.isWrite()) return reference.init === true;
    const node = outerExpression(reference.identifier);
    const member = parentOf(node);
    if (member?.type === "ReturnStatement") return true;
    const call = member?.type === "MemberExpression" && member.object === node ? parentOf(outerExpression(member)) : null;
    if (member?.type !== "MemberExpression" || call?.type !== "CallExpression" || call.callee !== outerExpression(member)) return false;
    const method = staticPropertyName(member, source);
    const isRoute = method === "get" || method === "head";
    readsOnly ||= isRoute;
    return method !== null && BODYLESS_METHODS.has(method) && (!isRoute || call.arguments.length === 2);
  }) && readsOnly;
}

/** The literal 5xx in `reply.status(500)` or `reply.header(...).code(500)`. */
function fixedServerError(identifier: Node, source: SourceCode): Node | null {
  let node = outerExpression(identifier);
  for (;;) {
    const member = parentOf(node);
    if (member?.type !== "MemberExpression" || member.object !== node) return null;
    const callee = outerExpression(member);
    const call = parentOf(callee);
    if (call?.type !== "CallExpression" || call.callee !== callee) return null;
    const [status] = call.arguments;
    if (status !== undefined && STATUS_METHODS.has(staticPropertyName(member, source) ?? "")) {
      const named = unwrapExpression(status);
      const value = staticValue(named.type === "Identifier" ? stableConstInitializer(source, named)?.value : named)?.value;
      return typeof value === "number" && value >= 500 && value <= 599 ? status : null;
    }
    node = outerExpression(call);
  }
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Keep the status of Fastify's own request errors in a custom error handler.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      keepStatus: "Fastify also sends its own request errors here: 400 for malformed JSON, 413 for a body that is too large and 415 for an unsupported content type. This handler answers all of them with {{status}}. Check for these errors first and answer with their `statusCode`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return source.text.includes("setErrorHandler") && importsFastify(source) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || staticPropertyName(callee, source) !== "setErrorHandler" ||
          !isFastifyReceiver(callee.object, source) || receivesNoBody(callee.object, source)) return;
        const handler = handlerFunction(node.arguments[0], source);
        if (handler === null) return;
        const error = parameterVariable(handler, 0, source);
        const reply = parameterVariable(handler, 2, source);
        if (error === null || reply === null) return;
        const status = reply.references
          .map((reference) => fixedServerError(reference.identifier, source))
          .find((found) => found !== null && !runsForForeignOnly(found, null, source));
        if (status == null || !ignoresFastifyErrors(error, source, new Set(), false)) return;
        context.report({ node: status, messageId: "keepStatus", data: { status: source.getText(status) } });
      },
    };
  },
});
