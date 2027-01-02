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
const SETTING = /(?:^|_)(?:secret|key|token|password|limit|max|min|url|host|origin|issuer|aud|audience|signing|pepper|salt|domain|id|name|version|env|environment|stage|mode)(?:_|$)/iu;
/** Calls whose failure usually means that the request is wrong. */
const VALIDATOR = /^(?:assert|authenticate|check|decode|decrypt|jwtVerify|parse|validate|verify)/u;
/** Enough for a client made from a client; constants that name each other never end. */
const MAX_BINDING_DEPTH = 5;
/** These pass on the rejection of a promise they are given. */
const REJECTING: ReadonlySet<string> = new Set(["Promise.all", "Promise.any", "Promise.race"]);
const RESPONSE_METHODS: ReadonlySet<string | null> = new Set(["body", "html", "json", "text"]);
const RESPONSE_HELPER = /error|json|response/iu;
/** Statuses that say the request itself is wrong. Others, such as a refused session or a conflict, often answer any failure on purpose. */
const WRONG_REQUEST: ReadonlySet<number> = new Set([400, 404, 422]);
const FIRST_CLIENT_ERROR = 400;
const FIRST_SERVER_ERROR = 500;
const LAST_SERVER_ERROR = 599;

interface BodyRead {
  readonly call: ESTree.CallExpression;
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
  return isRead ? { call: node, text: `${root.name}.${path}()` } : null;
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

function isServerWork(call: Node, source: SourceCode): boolean {
  // A query, or a call that works with a binding of the Worker and fails when that does.
  if (call.type === "TaggedTemplateExpression") return true;
  if (call.type !== "CallExpression" || importBinding(source, unwrapChain(call.callee))?.source.startsWith("hono/") === true) return false;
  return call.arguments.some((argument) => isBinding(argument, source)) || isBinding(receiver(call), source);
}

function mayValidateRequest(call: Node, source: SourceCode): boolean {
  // `verifyLink(id, c.env)` or `readEvent(c.req.raw, c.env)`: its failure may be the client's.
  if (call.type !== "CallExpression") return false;
  const callee = unwrapChain(call.callee);
  const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return name !== null && VALIDATOR.test(name) || call.arguments.some((argument) => isWholeRequest(argument, source));
}

function isWholeRequest(argument: Node, source: SourceCode): boolean {
  const value = unwrapChain(argument);
  const variable = variableOf(value, source);
  if (variable !== null) return isFetchRequest(variable, source) || isHonoContext(variable, source);
  const target = memberPath(value, source);
  return target !== null && (target.path === "req" || target.path === "req.raw") && isHonoContext(target.root, source);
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

function isBinding(input: Node, source: SourceCode, depth = 0): boolean {
  // `c.env`, `c.env.DB`, a constant that holds one of them, or a client such as `drizzle(c.env.DB)` in a constant.
  if (depth > MAX_BINDING_DEPTH) return false;
  const node = unwrapChain(input);
  if (isEnvironment(node, source)) return true;
  if (node.type === "MemberExpression") return isEnvironment(unwrapChain(node.object), source) && !isSetting(getPropertyName(node));
  const definition = variableOf(node, source)?.defs[0];
  const declarator = definition?.type === "Variable" && isConstDeclaration(definition.parent ?? null) ? definition.node : null;
  if (declarator?.type !== "VariableDeclarator" || declarator.init === null) return false;
  const value = unwrapChain(declarator.init);
  if (declarator.id.type === "ObjectPattern") {
    return isEnvironment(value, source) && declarator.id.properties.some((property) =>
      property.type === "Property" && property.value === definition?.name && !isSetting(getPropertyName(property)));
  }
  if (value.type === "CallExpression" || value.type === "NewExpression") {
    return value.arguments.some((argument) => !isEnvironment(unwrapChain(argument), source) && isBinding(argument, source, depth + 1));
  }
  return value.type === "MemberExpression" && isBinding(value, source, depth + 1);
}

function isEnvironment(node: Node, source: SourceCode): boolean {
  const value = behindConstants(node, source);
  if (value.type === "MemberExpression") {
    // `c.env` of a Hono context, or `this.env` of a Worker class.
    const owner = unwrapChain(value.object);
    const context = variableOf(owner, source);
    return getPropertyName(value) === "env" && (owner.type === "ThisExpression" || context !== null && isHonoContext(context, source));
  }
  const variable = variableOf(value, source);
  return variable?.name === "env" && variable.defs[0]?.type === "Parameter";
}

function isSetting(name: string | null): boolean {
  return name !== null && SETTING.test(name.replaceAll(/(?<=[a-z])(?=[A-Z])/gu, "_"));
}

function variableOf(node: Node, source: SourceCode): TsVariable | null {
  return node.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
}

function errorStatuses(handler: ESTree.CatchClause, source: SourceCode): readonly FixedStatus[] {
  // The error statuses that the paths through the `catch` answer with, or none when a path does something else.
  if (rethrows(handler) || !unconditionallyTerminates(handler.body)) return [];
  const answers: (readonly FixedStatus[])[] = [];
  contains(handler.body, (child) => {
    if (child.type === "ReturnStatement") answers.push(child.argument === null ? [] : fixedStatuses(child.argument, source));
    return false;
  });
  return answers.some((answer) => answer.length === 0) ? [] : answers.flat();
}

function fixedStatuses(answer: Node, source: SourceCode): readonly FixedStatus[] {
  // The status after the body, in `c.json(body, status)`, `Response.json(body, { status })` or `jsonError(message, status)`.
  const call = unwrapChain(answer);
  if (call.type !== "CallExpression" && call.type !== "NewExpression") return [];
  const callee = unwrapChain(call.callee);
  const isResponse = call.type === "NewExpression" || callee.type === "MemberExpression" && RESPONSE_METHODS.has(getPropertyName(callee));
  if (!isResponse && (callee.type !== "Identifier" || !RESPONSE_HELPER.test(callee.name))) return [];
  // The body may name a status too, so only the argument after it counts.
  const init = isResponse || call.arguments.length < 2 ? call.arguments[1] : call.arguments.at(-1);
  if (init === undefined) return [];
  const value = unwrapChain(init);
  if (value.type !== "ObjectExpression") return possibleStatuses(value, source);
  const status = value.properties.find((property) => property.type === "Property" && getPropertyName(property) === "status");
  return status?.type === "Property" ? possibleStatuses(status.value, source) : [];
}

function possibleStatuses(node: Node, source: SourceCode): readonly FixedStatus[] {
  // One status, or both sides of a conditional.
  const choice = behindConstants(node, source);
  const sides = choice.type === "ConditionalExpression" ? [choice.consequent, choice.alternate] : [choice];
  const statuses = sides.flatMap((side) => {
    const value = staticValue(behindConstants(side, source))?.value;
    return typeof value === "number" && value >= FIRST_CLIENT_ERROR && value <= LAST_SERVER_ERROR ? [{ node, value }] : [];
  });
  return statuses.length === sides.length ? statuses : [];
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
        return source.text.includes("catch") && /\b[45]\d\d\b/u.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      TryStatement(node) {
        if (node.handler === null) return;
        const source = context.sourceCode;
        const statuses = errorStatuses(node.handler, source);
        const fallback = statuses.at(-1);
        if (fallback === undefined) return;
        const reported = statuses.find(({ value }) => value === fallback.value)?.node ?? fallback.node;
        const { read, calls } = awaitedWork(node, source);
        const status = [...new Set(statuses.map(({ value }) => String(value)))].join(" or ");
        if (statuses.every(({ value }) => value >= FIRST_SERVER_ERROR)) {
          if (read !== null) context.report({ node: reported, messageId: "bodyAsServerError", data: { read: read.text, status } });
          return;
        }
        if (statuses.some(({ value }) => value >= FIRST_SERVER_ERROR) || read === null && !WRONG_REQUEST.has(fallback.value)) return;
        const work = calls.find((candidate) => isServerWork(candidate, source) && (read !== null || !mayValidateRequest(candidate, source)) &&
          (candidate.type !== "CallExpression" || !callSettles(candidate, context.filename, source)));
        if (work === undefined) return;
        context.report({ node: reported, messageId: "serverErrorAsRequestError", data: { work: callText(work, source), status } });
      },
    };
  },
});
