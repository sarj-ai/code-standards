/** @fileoverview _deadline-ends-before-body — Find abort timers that are cleared before the response body is read. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { globalReceiver } from "../utils/native-fetch-reference.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const BODY_READS: ReadonlySet<string | null> = new Set(["arrayBuffer", "blob", "bytes", "formData", "json", "text"]);
const HEADER_READS: ReadonlySet<string | null> = new Set(["headers", "ok", "redirected", "status", "statusText", "url"]);

/** `signal` is `controller.signal`, and the timer that aborts it is cleared between the headers and the body. */
export function deadlineEndsBeforeBody(fetchCall: ESTree.CallExpression, signal: Node, source: SourceCode): boolean {
  const clears = abortTimer(signal, source)?.references.flatMap(({ identifier }) => {
    const call = directArgumentCall(identifier);
    return call !== null && isGlobalCall(call, "clearTimeout", source) ? [call] : [];
  }) ?? [];
  const settled = finallyCall(fetchCall);
  const uses = bodyUses(settled ?? fetchCall, source);
  return clears.some((clear) => {
    const owner = enclosingFunction(clear);
    if (settled?.arguments[0] === owner) return uses.length > 0;
    const statement = parentOf(clear);
    const block = statement && parentOf(statement);
    if (!isPresent(block) || owner !== enclosingFunction(fetchCall)) return false;
    const attempt = parentOf(block);
    const cleanup = attempt?.type === "TryStatement" && attempt.finalizer === block ? attempt : null;
    return (cleanup ?? block).range[0] <= fetchCall.range[0] && fetchCall.range[1] <= clear.range[0] &&
      uses.some((use) => use.range[0] > clear.range[1] || (cleanup !== null && use.type === "ReturnStatement"));
  });
}

/** `fetch(…).finally(…)`, which settles with the same response. */
function finallyCall(fetchCall: ESTree.CallExpression): ESTree.CallExpression | null {
  const member = parentOf(fetchCall);
  const call = member?.type === "MemberExpression" && getPropertyName(member) === "finally" ? parentOf(member) : null;
  return call?.type === "CallExpression" ? call : null;
}

/** The const timer whose callback makes the controller's only abort. */
function abortTimer(signal: Node, source: SourceCode): TsVariable | null {
  const member = unwrapExpression(signal);
  if (member.type !== "MemberExpression" || getPropertyName(member) !== "signal" || member.object.type !== "Identifier") return null;
  const controller = stableConstInitializer(source, member.object);
  if (controller?.value.type !== "NewExpression" || controller.value.callee.type !== "Identifier" ||
    controller.value.callee.name !== "AbortController") return null;
  const [use, extra] = controller.variable.references.filter(({ identifier, init }) => init !== true && identifier !== member.object);
  const abort = use !== undefined && extra === undefined ? parentOf(use.identifier) : null;
  const callback = abort?.type === "MemberExpression" && getPropertyName(abort) === "abort" ? enclosingFunction(abort) : null;
  const timer = callback && directArgumentCall(callback);
  const declarator = timer && isGlobalCall(timer, "setTimeout", source) ? parentOf(outerExpression(timer)) : null;
  return declarator?.type === "VariableDeclarator" && declarator.id.type === "Identifier"
    ? findVariable(source.getScope(declarator), declarator.id.name) : null;
}

function isGlobalCall(call: ESTree.CallExpression, name: string, source: SourceCode): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "MemberExpression") return getPropertyName(callee) === name && globalReceiver(callee.object, source);
  return callee.type === "Identifier" && callee.name === name && !findVariable(source.getScope(callee), name)?.defs.length;
}

/** Where the body is read or the response returned; none when it may be a stream or goes anywhere else. */
function bodyUses(request: ESTree.CallExpression, source: SourceCode): readonly Node[] {
  if (/stream|upgrade/i.test(source.getText(enclosingFunction(request) ?? source.ast))) return [];
  const waited = parentOf(request);
  const target = parentOf(waited?.type === "AwaitExpression" ? outerExpression(waited) : request);
  if (target?.type === "ReturnStatement") return [target];
  const name = target?.type === "VariableDeclarator" ? target.id : target?.type === "AssignmentExpression" ? target.left : null;
  if (waited?.type !== "AwaitExpression" || name?.type !== "Identifier") return [];
  const reads = findVariable(source.getScope(name), name.name)?.references.filter(({ identifier }) => identifier !== name) ?? [];
  const uses = reads.map(({ identifier }) => parentOf(identifier)).filter(isPresent);
  return uses.every((use) => usesBody(use) || readsField(use, HEADER_READS)) ? uses.filter(usesBody) : [];
}

/** `race(response.json(), ms)` and `[response.json(), timeout]` may bound the read themselves. */
function usesBody(use: Node): boolean {
  if (use.type === "ReturnStatement") return true;
  const read = readsField(use, BODY_READS) ? parentOf(use) : null;
  return read !== null && directArgumentCall(read) === null && parentOf(read)?.type !== "ArrayExpression";
}

function readsField(use: Node, fields: ReadonlySet<string | null>): boolean {
  return use.type === "MemberExpression" && fields.has(getPropertyName(use));
}
