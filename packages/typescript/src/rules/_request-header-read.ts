/** @fileoverview _request-header-read — Recognize a call that reads one named header of an incoming Hono or Fetch request. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { isFetchRequestType } from "../utils/is-fetch-request-type.js";
import { findVariable, getPropertyName, scopedStaticString } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";

interface RequestHeaderRead {
  /** The request, or the Hono context that holds it. */
  readonly request: TsVariable;
  /** The header name in lower case. */
  readonly header: string;
  /** What the call returns for a missing header: `null` from `Headers`, `undefined` from Hono. */
  readonly missing: null | undefined;
}

export function requestHeaderRead(call: ESTree.CallExpression, source: SourceCode): RequestHeaderRead | null {
  const [name] = call.arguments;
  const header = name === undefined ? undefined : scopedStaticString(name, source)?.toLowerCase();
  const target = header === undefined ? null : memberPath(call.callee, source);
  if (header === undefined || target === null) return null;
  const { path, root: request } = target;
  if (path === "headers.get" && isFetchRequest(request, source) || path === "req.raw.headers.get" && isHonoContext(request, source)) return { request, header, missing: null };
  return path === "req.header" && isHonoContext(request, source) ? { request, header, missing: undefined } : null;
}

export function memberPath(node: Node, source: SourceCode): { readonly root: TsVariable; readonly path: string } | null {
  const names: string[] = [];
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression") {
    const name = getPropertyName(current);
    if (name === null) return null;
    names.unshift(name);
    current = unwrapExpression(current.object);
  }
  const root = current.type === "Identifier" ? findVariable(source.getScope(current), current.name) : null;
  return root === null ? null : { root, path: names.join(".") };
}

export function isFetchRequest(variable: TsVariable, source: SourceCode): boolean {
  const definition = variable.defs.length === 1 ? variable.defs[0] : undefined;
  const type = definition?.type === "Parameter" && definition.name.type === "Identifier"
    ? definition.name.typeAnnotation?.typeAnnotation : undefined;
  return type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && isFetchRequestType(type.typeName, source);
}
