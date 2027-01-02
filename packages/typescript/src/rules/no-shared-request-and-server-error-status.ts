/**
 * @fileoverview no-shared-request-and-server-error-status — Answer a broken request body and a server failure with different statuses.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { behindConstants } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";
import { importBinding } from "./_import-binding.js";
import { isFetchRequest, memberPath } from "./_request-header-read.js";
import { callSettles, contains, rethrows } from "./_settling-helper.js";

const NAME = "no-shared-request-and-server-error-status";
const FETCH_READS: ReadonlySet<string> = new Set(["formData", "json"]);
const HONO_READS: ReadonlySet<string> = new Set(["req.formData", "req.json", "req.parseBody", "req.raw.formData", "req.raw.json"]);
/** Bindings that configure a check, such as the key that `verify(token, c.env.JWT_SECRET)` gets. */
const SETTING = /(?:secret|key|token|password|limit|max|min|url|host|origin|issuer|audience)/iu;
/** These pass on the rejection of a promise they are given. */
const REJECTING: ReadonlySet<string> = new Set(["Promise.all", "Promise.any", "Promise.race"]);
const RESPONSE_METHODS: ReadonlySet<string | null> = new Set(["body", "html", "json", "text"]);
const RESPONSE_HELPER = /error|json|response/iu;
const FIRST_CLIENT_ERROR = 400;
const FIRST_SERVER_ERROR = 500;
const LAST_SERVER_ERROR = 599;

interface BodyRead {
  readonly call: ESTree.CallExpression;
  readonly request: TsVariable;
  readonly text: string;
}

interface FixedStatus {
  readonly node: Node;
  readonly value: number;
}

function bodyRead(node: Node, source: SourceCode): BodyRead | null {
  if (node.type !== "CallExpression") return null;
  const target = memberPath(node.callee, source);
  if (target === null) return null;
  const { path, root } = target;
  const isRead = FETCH_READS.has(path) && isFetchRequest(root, source) || HONO_READS.has(path) && isHonoContext(root, source);
  return isRead ? { call: node, request: root, text: `${root.name}.${path}()` } : null;
}

function settlesItself(node: Node): boolean {
  // `work().catch(...)`, `work().then(..., ...)` or `Promise.allSettled(...)`.
  if (node.type !== "CallExpression") return false;
  const callee = unwrapChain(node.callee);
  const name = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return name === "catch" || name === "allSettled" || name === "then" && node.arguments.length > 1;
}

function reachesCatch(node: Node, statement: ESTree.TryStatement, source: SourceCode): boolean {
  // Whether a rejection of `node` reaches the `catch` of `statement`.
  let isAwaited = false;
  for (let child = node, parent = parentOf(child); parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent === statement) return isAwaited;
    if (parent.type === "TryStatement" && parent.handler !== null && parent.block === child) return false;
    if (!isAwaited && parent.type === "CallExpression") {
      const isArgument = parent.callee !== child;
      if (isArgument ? !REJECTING.has(source.getText(parent.callee)) : settlesItself(parent)) return false;
    }
    isAwaited ||= parent.type === "AwaitExpression";
  }
  return false;
}

function awaitedWork(statement: ESTree.TryStatement, source: SourceCode): { readonly read: BodyRead | null; readonly calls: readonly Node[] } {
  // The body reads and the other awaited calls of a `try` whose failures its `catch` receives.
  const calls: Node[] = [];
  let read: BodyRead | null = null;
  contains(statement.block, (child) => {
    const found = read === null ? bodyRead(child, source) : null;
    if (found !== null && reachesCatch(found.call, statement, source)) read = found;
    if (child.type === "AwaitExpression") {
      const call = unwrapChain(child.argument);
      if ((call.type === "CallExpression" || call.type === "TaggedTemplateExpression") &&
        !settlesItself(call) && reachesCatch(call, statement, source)) calls.push(call);
    }
    return false;
  });
  return { read, calls };
}

function isServerWork(call: Node, request: TsVariable, source: SourceCode): boolean {
  // Whether a call can fail for a reason of the server: a query, or a call that works with the bindings of the Worker.
  if (call.type === "TaggedTemplateExpression") return true;
  if (call.type !== "CallExpression" || importBinding(source, unwrapChain(call.callee))?.source.startsWith("hono/") === true) return false;
  return usesBindings(call, request, source, new Set());
}

function usesBindings(node: Node, request: TsVariable, source: SourceCode, seen: Set<TsVariable>): boolean {
  // Whether an expression holds `c.env`, the `env` of a Worker, or a client made from it.
  return contains(node, (child) => {
    if (child.type === "MemberExpression") return getPropertyName(child) === "env" && variableOf(child.object, source) === request && !isSetting(child);
    const variable = variableOf(child, source);
    if (variable === null || variable === request || seen.has(variable)) return false;
    seen.add(variable);
    const definition = variable.defs[0];
    if (definition?.type === "Parameter") return variable.name === "env" && !isSetting(child);
    return definition?.type === "Variable" && !SETTING.test(variable.name) && variable.references.some(({ writeExpr }) =>
      writeExpr != null && writeExpr.type !== "AwaitExpression" && usesBindings(writeExpr, request, source, seen));
  });
}

function isSetting(bindings: Node): boolean {
  const member = parentOf(bindings);
  return member?.type === "MemberExpression" && member.object === bindings && SETTING.test(getPropertyName(member) ?? "");
}

function variableOf(node: Node, source: SourceCode): TsVariable | null {
  return node.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
}

function onlyStatus(handler: ESTree.CatchClause, source: SourceCode): FixedStatus | null {
  // The one error status that every path through the `catch` answers with.
  if (rethrows(handler) || !unconditionallyTerminates(handler.body)) return null;
  const answers: (FixedStatus | null)[] = [];
  contains(handler.body, (child) => {
    if (child.type === "ReturnStatement") answers.push(child.argument === null ? null : fixedStatus(child.argument, source));
    return false;
  });
  const [first] = answers;
  return first != null && answers.every((answer) => answer?.value === first.value) ? first : null;
}

function fixedStatus(answer: Node, source: SourceCode): FixedStatus | null {
  // The status in `c.json(body, 500)`, `Response.json(body, { status: 500 })` or `jsonError(message, 500)`.
  const call = unwrapChain(answer);
  if (call.type !== "CallExpression" && call.type !== "NewExpression") return null;
  const callee = unwrapChain(call.callee);
  const isResponse = call.type === "NewExpression" || callee.type === "MemberExpression" && RESPONSE_METHODS.has(getPropertyName(callee));
  if (!isResponse && (callee.type !== "Identifier" || !RESPONSE_HELPER.test(callee.name))) return null;
  // The body may name a status too, so only the argument after it counts.
  const init = isResponse ? call.arguments[1] : call.arguments.at(-1);
  if (init === undefined) return null;
  const value = unwrapChain(init);
  if (value.type !== "ObjectExpression") return errorStatus(value, source);
  const status = value.properties.find((property) => property.type === "Property" && getPropertyName(property) === "status");
  return status?.type === "Property" ? errorStatus(status.value, source) : null;
}

function errorStatus(node: Node, source: SourceCode): FixedStatus | null {
  const value = staticValue(behindConstants(node, source))?.value;
  return typeof value === "number" && value >= FIRST_CLIENT_ERROR && value <= LAST_SERVER_ERROR ? { node, value } : null;
}

function callText(node: Node, source: SourceCode): string {
  const called = node.type === "CallExpression" ? `${source.getText(node.callee)}()` : "a query";
  return /^[\w.$#]+\(\)$/u.test(called) ? called : "other awaited calls";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Answer a broken request body and a server failure with different statuses.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      bodyAsServerError:
        "`{{read}}` throws when the client sends a broken body, and this `catch` answers that with {{status}}, as if the server had failed. Handle a failed read on its own and answer 400.",
      serverErrorAsRequestError:
        "This `catch` also receives failures of `{{work}}` and answers them with {{status}}, as if the request were wrong. Answer {{status}} only for errors that you recognize as the client's, and 500 for the rest.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return /\.(?:formData|json|parseBody)\s*(?:<[^()]*>)?\(/u.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      TryStatement(node) {
        if (node.handler === null) return;
        const source = context.sourceCode;
        const status = onlyStatus(node.handler, source);
        if (status === null) return;
        const { read, calls } = awaitedWork(node, source);
        if (read === null) return;
        const { request, text } = read;
        if (status.value >= FIRST_SERVER_ERROR) {
          context.report({ node: status.node, messageId: "bodyAsServerError", data: { read: text, status: String(status.value) } });
          return;
        }
        const work = calls.find((candidate) => isServerWork(candidate, request, source) &&
          (candidate.type !== "CallExpression" || !callSettles(candidate, context.filename, source)));
        if (work === undefined) return;
        context.report({ node: status.node, messageId: "serverErrorAsRequestError", data: { work: callText(work, source), status: String(status.value) } });
      },
    };
  },
});
