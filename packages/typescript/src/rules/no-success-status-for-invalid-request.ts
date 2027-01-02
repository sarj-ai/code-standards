/** @fileoverview no-success-status-for-invalid-request — a request that fails validation is answered with an error status, not as a success. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { behindConstants, enclosingFunction, isChangedLater } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticValue } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";
import { importBinding } from "./_import-binding.js";
import { safeParseInput } from "./_zod-schema.js";

const NAME = "no-success-status-for-invalid-request";
const REQUEST_TYPE = /^(?:Next)?Request$/u;
/** Callers such as a voice agent read the body only, and may drop it when the status is an error. */
const BODY_ONLY_CALLER = /(?:^|[/[])(?:agents?|mcp|tools?|voice|webhooks?)(?=[\]/.])/iu;
/** A helper that reads the request, such as `readBody(request)`. Others, such as `loadSession(request)`, return server data. */
const REQUEST_READER = /body|form|json|param|query/iu;
const SUCCESS_FLAGS: ReadonlySet<string | null> = new Set(["ok", "success"]);
/** These return what their argument holds. */
const KEEPS_DATA: ReadonlySet<string> = new Set(["JSON.parse", "Object.fromEntries", "String"]);
const FIRST_ERROR_STATUS = 300;

type Known = Map<Node | TsVariable, boolean>;
type IsClient = (part: Node | null | undefined) => boolean;

function isClientData(input: Node, source: SourceCode, known: Known = new Map()): boolean {
  // Whether the client chose the value: the request, a part of it, or an object made of such parts.
  const node = unwrapChain(input);
  const earlier = known.get(node);
  if (earlier !== undefined) return earlier;
  known.set(node, false);
  const result = comesFromClient(node, source, known);
  known.set(node, result);
  return result;
}

function comesFromClient(node: Node, source: SourceCode, known: Known): boolean {
  const isClient: IsClient = (part) => part != null && isClientData(part, source, known);
  switch (node.type) {
    case "Identifier": return isRequest(node, source) || isPathParameters(node, source) || clientVariable(node, source, known);
    case "AwaitExpression": return isClient(node.argument);
    case "MemberExpression": return isClient(node.object) || isRequestMember(node, source);
    case "ConditionalExpression": return isClient(node.consequent) || isClient(node.alternate);
    case "LogicalExpression": return isClient(node.left) || isClient(node.right);
    case "ObjectExpression": return isClientObject(node, isClient);
    case "NewExpression": return node.callee.type === "Identifier" && node.callee.name === "URL" && isClient(node.arguments[0]);
    case "CallExpression": return isClientCall(node, source, isClient);
    default: return false;
  }
}

function isFixed(node: Node): boolean {
  return staticValue(node) !== null || node.type === "ObjectExpression" && node.properties.length === 0;
}

function isClientObject(node: ESTree.ObjectExpression, isClient: IsClient): boolean {
  const values = node.properties.map((property) => property.type === "Property" ? property.value : property.argument).filter((value) => !isFixed(value));
  return values.length > 0 && values.every(isClient);
}

function isClientCall(node: ESTree.CallExpression, source: SourceCode, isClient: IsClient): boolean {
  // `request.json()`, `readBody(request)`, `JSON.parse(text)` or `Schema.safeParse(body)`.
  const callee = unwrapChain(node.callee);
  const [first] = node.arguments;
  const argument = first === undefined ? null : unwrapChain(first);
  if (argument?.type === "Identifier" && (isRequest(argument, source) || isContext(argument, source))) {
    return callee.type === "Identifier" && REQUEST_READER.test(callee.name);
  }
  // A synchronous function of the whole body decodes it; one that is awaited may load something else.
  const decodesBody = argument?.type === "AwaitExpression" && argument.argument.type === "CallExpression" &&
    callee.type === "Identifier" && parentOf(node)?.type !== "AwaitExpression";
  if (decodesBody || KEEPS_DATA.has(source.getText(callee)) || safeParseInput(node, source) !== null) return isClient(argument);
  return callee.type === "MemberExpression" && getPropertyName(callee) !== "then" && isClient(callee.object);
}

function isContext(identifier: Identifier, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && isHonoContext(variable, source);
}

function isRequestMember(node: ESTree.MemberExpression, source: SourceCode): boolean {
  // `c.req` of a Hono context, or `context.params` of a route handler.
  const object = unwrapChain(node.object);
  if (object.type !== "Identifier") return false;
  const name = getPropertyName(node);
  return name === "req" && isContext(object, source) || name === "params" && handlerParameter(object, source) === 1;
}

function isRequest(identifier: Identifier, source: SourceCode): boolean {
  return handlerParameter(identifier, source) === 0;
}

function handlerParameter(identifier: Identifier, source: SourceCode): number | null {
  // The position of a whole parameter in a function whose first parameter is typed `Request`.
  const definition = findVariable(source.getScope(identifier), identifier.name)?.defs[0];
  if (definition?.type !== "Parameter") return null;
  return routeParameters(definition.node, source).findIndex((parameter) => parameter === definition.name);
}

function routeParameters(handler: Node, source: SourceCode): readonly Node[] {
  if (!isFunction(handler)) return [];
  const [request] = handler.params;
  const type = request?.type === "Identifier" ? request.typeAnnotation?.typeAnnotation : undefined;
  return type?.type === "TSTypeReference" && REQUEST_TYPE.test(source.getText(type.typeName)) ? handler.params : [];
}

function isPathParameters(identifier: Identifier, source: SourceCode): boolean {
  // `params` taken from the second parameter: `(request, { params })`.
  const definition = findVariable(source.getScope(identifier), identifier.name)?.defs[0];
  if (definition?.type !== "Parameter") return false;
  const [, context] = routeParameters(definition.node, source);
  return context?.type === "ObjectPattern" && context.properties.some((property) =>
    property.type === "Property" && getPropertyName(property) === "params" && property.value === definition.name);
}

function clientVariable(identifier: Identifier, source: SourceCode, known: Known): boolean {
  // A local that only ever holds client data or a fixed value, such as `null` before a `try`.
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable?.defs.length !== 1 || variable.defs[0]?.type !== "Variable") return false;
  const earlier = known.get(variable);
  if (earlier !== undefined) return earlier;
  known.set(variable, false);
  const values = variable.references.flatMap((reference) => reference.isWrite() && reference.writeExpr != null ? [reference.writeExpr] : []);
  const unknown = values.filter((value) => !isFixed(value));
  const result = unknown.length > 0 && unknown.every((value) => isClientData(value, source, known));
  known.set(variable, result);
  return result;
}

function failedParses(test: Node, source: SourceCode): readonly ESTree.CallExpression[] {
  // The `safeParse` calls whose failure the condition tests: `!parsed.success` or `parsed.success === false`.
  const node = unwrapChain(test);
  if (node.type === "LogicalExpression" && node.operator === "||") return [...failedParses(node.left, source), ...failedParses(node.right, source)];
  const tested = node.type === "UnaryExpression" && node.operator === "!" ? node.argument
    : node.type === "BinaryExpression" && node.operator === "===" && staticValue(node.right)?.value === false ? node.left : null;
  if (tested === null) return [];
  const member = unwrapChain(tested);
  if (member.type !== "MemberExpression" || getPropertyName(member) !== "success") return [];
  const value = behindConstants(member.object, source);
  const call = value.type === "AwaitExpression" ? unwrapChain(value.argument) : value;
  return call.type === "CallExpression" ? [call] : [];
}

function successBody(answer: ESTree.CallExpression, source: SourceCode): Node | null {
  // The body of `NextResponse.json(body)`, `Response.json(body)` or Hono's `c.json(body)` when nothing gives it an error status.
  const callee = unwrapChain(answer.callee);
  const [body, init] = answer.arguments;
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "json" || body === undefined) return null;
  const responder = unwrapChain(callee.object);
  if (responder.type !== "Identifier") return null;
  const isHono = isContext(responder, source);
  const handler = enclosingFunction(answer);
  if (isHono && handler !== null && source.getText(handler).includes(`${responder.name}.status(`)) return null;
  const binding = importBinding(source, responder);
  const isResponse = binding?.source === "next/server" && binding.imported === "NextResponse" ||
    responder.name === "Response" && isUnshadowedGlobal(source, responder);
  return (isHono || isResponse) && (init === undefined || isSuccessInit(init, source)) ? behindConstants(body, source) : null;
}

function isSuccessInit(init: Node, source: SourceCode): boolean {
  const value = behindConstants(init, source);
  if (value.type !== "ObjectExpression") return isSuccessStatus(value);
  if (isChangedLater(source, unwrapChain(init)) || value.properties.some((property) => property.type !== "Property" || property.computed)) return false;
  const status = value.properties.find((property) => property.type === "Property" && getPropertyName(property) === "status");
  return status?.type !== "Property" || isSuccessStatus(status.value);
}

function isSuccessStatus(node: Node): boolean {
  const status = staticValue(node)?.value;
  return typeof status === "number" && status < FIRST_ERROR_STATUS;
}

function reportsFailure(body: Node, source: SourceCode): boolean {
  // `ok: false`, or an `error` that is not empty. JSON-RPC sends its errors as successful answers.
  if (body.type !== "ObjectExpression") return false;
  const fields = new Map(body.properties.flatMap((property) => property.type === "Property" ? [[getPropertyName(property), property.value] as const] : []));
  const flags = [...SUCCESS_FLAGS].flatMap((name) => fields.get(name) ?? []).map((value) => staticValue(value)?.value);
  if (fields.has("jsonrpc") || flags.includes(true)) return false;
  const error = fields.get("error");
  if (flags.includes(false)) return true;
  if (error === undefined || source.getText(error) === "undefined") return false;
  const value = staticValue(error);
  return value === null || Boolean(value.value);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Answer a request that fails validation with an error status.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      successStatus:
        "This answer says that the request is invalid, but its status is a success, 200 by default. Pass an error status, such as 400, so that `response.ok`, logs and alerts see the failure.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return context.sourceCode.text.includes(".success") && !BODY_ONLY_CALLER.test(scopedFilename(file)) &&
          !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ReturnStatement(node) {
        const source = context.sourceCode;
        const answer = node.argument === null ? null : unwrapChain(node.argument);
        const parent = parentOf(node);
        const branch = parent?.type === "BlockStatement" ? parent : node;
        const condition = parentOf(branch);
        if (answer?.type !== "CallExpression" || condition?.type !== "IfStatement" || condition.consequent !== branch) return;
        const body = successBody(answer, source);
        if (body === null || !reportsFailure(body, source)) return;
        const inputs = failedParses(condition.test, source).map((parse) => safeParseInput(parse, source));
        if (!inputs.some((input) => input !== null && isClientData(input, source))) return;
        context.report({ node: answer, messageId: "successStatus" });
      },
    };
  },
});
