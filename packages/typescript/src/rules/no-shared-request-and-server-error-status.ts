/**
 * @fileoverview no-shared-request-and-server-error-status — Answer a broken request body and a server failure with different statuses.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { behindConstants, isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";
import { importBinding } from "./_import-binding.js";
import { isFetchRequest, memberPath } from "./_request-header-read.js";
import { callSettles, contains, rethrows } from "./_settling-helper.js";

const NAME = "no-shared-request-and-server-error-status";
const FETCH_READS: ReadonlySet<string> = new Set(["formData", "json"]);
const HONO_READS: ReadonlySet<string> = new Set(["req.formData", "req.json", "req.parseBody", "req.raw.formData", "req.raw.json"]);
/** Bindings that configure a check, such as the key that `verify(token, c.env.JWT_SECRET)` gets. */
const SETTING = /(?:^|_)(?:secret|key|token|password|limit|max|min|url|host|origin|issuer|audience|env|environment|stage|mode)(?:_|$)/iu;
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
  // A query, or a call that works with a binding of the Worker and fails when that does.
  if (call.type === "TaggedTemplateExpression") return true;
  if (call.type !== "CallExpression" || importBinding(source, unwrapChain(call.callee))?.source.startsWith("hono/") === true) return false;
  return call.arguments.some((argument) => isBinding(argument, request, source)) || isBinding(receiver(call), request, source);
}

function receiver(call: ESTree.CallExpression): Node {
  // The object at the start of `env.DB.prepare(text).bind(id).run()`, unless a part of the chain settles.
  let node: Node = call;
  while (node.type === "CallExpression" && !settlesItself(node)) {
    const callee = unwrapChain(node.callee);
    if (callee.type !== "MemberExpression") break;
    node = unwrapChain(callee.object);
  }
  return node;
}

function isBinding(input: Node, request: TsVariable, source: SourceCode): boolean {
  // `c.env`, `c.env.DB`, a constant that holds one of them, or a client such as `drizzle(c.env.DB)` in a constant.
  const node = unwrapChain(input);
  if (isEnvironment(node, request, source)) return true;
  if (node.type === "MemberExpression") return isEnvironment(unwrapChain(node.object), request, source) && !isSetting(getPropertyName(node));
  const definition = variableOf(node, source)?.defs[0];
  const declarator = definition?.type === "Variable" && isConstDeclaration(definition.parent ?? null) ? definition.node : null;
  if (declarator?.type !== "VariableDeclarator" || declarator.init === null) return false;
  const value = unwrapChain(declarator.init);
  if (declarator.id.type === "ObjectPattern") {
    return isEnvironment(value, request, source) && declarator.id.properties.some((property) =>
      property.type === "Property" && property.value === definition?.name && !isSetting(getPropertyName(property)));
  }
  if (value.type === "CallExpression" || value.type === "NewExpression") {
    return value.arguments.some((argument) => !isEnvironment(unwrapChain(argument), request, source) && isBinding(argument, request, source));
  }
  return value.type === "MemberExpression" && isBinding(value, request, source);
}

function isEnvironment(node: Node, request: TsVariable, source: SourceCode): boolean {
  const value = behindConstants(node, source);
  if (value.type === "MemberExpression") return getPropertyName(value) === "env" && variableOf(unwrapChain(value.object), source) === request;
  const variable = variableOf(value, source);
  return variable?.name === "env" && variable.defs[0]?.type === "Parameter";
}

function isSetting(name: string | null): boolean {
  return name !== null && SETTING.test(name.replaceAll(/(?<=[a-z])(?=[A-Z])/gu, "_"));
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
  // The status after the body, in `c.json(body, status)`, `Response.json(body, { status })` or `jsonError(message, status)`.
  const call = unwrapChain(answer);
  if (call.type !== "CallExpression" && call.type !== "NewExpression") return null;
  const callee = unwrapChain(call.callee);
  const isResponse = call.type === "NewExpression" || callee.type === "MemberExpression" && RESPONSE_METHODS.has(getPropertyName(callee));
  if (!isResponse && (callee.type !== "Identifier" || !RESPONSE_HELPER.test(callee.name))) return null;
  // The body may name a status too, so only the argument after it counts.
  const init = isResponse || call.arguments.length < 2 ? call.arguments[1] : call.arguments.at(-1);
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
