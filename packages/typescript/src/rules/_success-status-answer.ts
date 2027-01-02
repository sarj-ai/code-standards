/** @fileoverview _success-status-answer — Find answers that say that a request failed, but are sent with a success status. */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { unwrapChain } from "../utils/ast.js";
import { type FilePath, scopedFilename } from "../utils/paths.js";
import { behindConstants, enclosingFunction, isChangedLater } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticValue } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";
import { importBinding } from "./_import-binding.js";

/** Callers such as a voice agent read the body only, and may drop it when the status is an error. */
const BODY_ONLY_CALLER = /(?:^|[/[])(?:agents?|mcp|tools?|voice|webhooks?)(?=[\]/.])/iu;
const SUCCESS_FLAGS: ReadonlySet<string | null> = new Set(["ok", "success"]);
const FIRST_ERROR_STATUS = 300;

/** Whether the callers of the routes in this file may need a success status to read the body or to stop retrying. */
export function hasBodyOnlyCaller(file: FilePath): boolean {
  return BODY_ONLY_CALLER.test(scopedFilename(file));
}

/** Whether `answer` is `NextResponse.json`, `Response.json` or `c.json` with a body that reports a failure and no error status. */
export function isFailureSentAsSuccess(answer: ESTree.CallExpression, source: SourceCode): boolean {
  const body = successBody(answer, source);
  return body !== null && reportsFailure(body, source);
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

/** Whether `identifier` is the context of a Hono handler. */
export function isContext(identifier: Identifier, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && isHonoContext(variable, source);
}
