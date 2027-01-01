/**
 * @fileoverview no-hono-header-before-next — Set response headers in Hono middleware after `next()`.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { isHonoContext } from "./_http-hono-bindings.js";

const NAME = "no-hono-header-before-next";

type Callable = ESTree.Function | ESTree.ArrowFunctionExpression;

function enclosingFunction(node: Node): Callable | null {
  let owner = parentOf(node);
  while (owner !== null && !isFunction(owner)) owner = parentOf(owner);
  return owner;
}

function nextCalls(middleware: Callable, source: SourceCode): readonly Node[] {
  const next = middleware.params[1];
  const binding = next?.type === "Identifier" ? findVariable(source.getScope(next), next.name) : null;
  return (binding?.references ?? []).flatMap(({ identifier }) => {
    const call = parentOf(identifier);
    return call?.type === "CallExpression" && call.callee === identifier && enclosingFunction(call) === middleware ? [call] : [];
  });
}

function followingNext(header: Node, middleware: Callable, calls: readonly Node[]): Node | null {
  // The first `next()` that can run after the header is set, or null when the middleware answers by itself.
  const nextIn = (statement: Node): Node | undefined => calls.find((call) => contains(statement, call));
  for (let child = header, parent = parentOf(header); parent !== null && child !== middleware; child = parent, parent = parentOf(parent)) {
    if (parent.type === "ReturnStatement") return null;
    const end = child.range[1];
    const decisive = statementsOf(parent).find((statement) => statement.range[0] >= end &&
      (nextIn(statement) !== undefined || answers(statement) || statement.type === "BreakStatement" || statement.type === "ContinueStatement"));
    const call = decisive === undefined ? undefined : nextIn(decisive);
    if (call !== undefined) return call;
    if (decisive !== undefined && answers(decisive)) return null;
  }
  return null;
}

function statementsOf(node: Node): readonly Node[] {
  return node.type === "BlockStatement" ? node.body : node.type === "SwitchCase" ? node.consequent : [];
}

function answers(node: Node): boolean {
  // Whether this always leaves the function. Unlike in `unconditionallyTerminates`, `break` does not count.
  switch (node.type) {
    case "ReturnStatement":
    case "ThrowStatement":
      return true;
    case "TryStatement":
      return answers(node.block) && (node.handler === null || answers(node.handler.body));
    case "BlockStatement":
      return node.body.some(answers);
    case "IfStatement":
      return node.alternate !== null && answers(node.consequent) && answers(node.alternate);
    default:
      return false;
  }
}

function isKept(context: TsVariable, header: string | null, next: Node, middleware: Callable, source: SourceCode): boolean {
  // Hono keeps the header when `c.res` was used before. Code after `next()` may set the same header again.
  const after = source.text.slice(next.range[1], middleware.range[1]);
  for (const [, name] of after.matchAll(/\.(?:append|has|header|set)\(\s*["'`]?([^"'`,)]*)/gu)) {
    if (header === null || name?.toLowerCase() === header) return true;
  }
  return context.references.some(({ identifier }) => {
    const member = parentOf(identifier);
    return member?.type === "MemberExpression" && member.object === identifier && identifier.range[0] < next.range[0] &&
      getPropertyName(member) === "res";
  });
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Set response headers in Hono middleware after `next()`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      headerBeforeNext:
        "Move `{{context}}.header(...)` after `await next()`. Hono drops a header that is set before it when the handler returns its own `Response`, such as `Response.json(...)` or a `fetch` result. If a handler may choose its own value, test `{{context}}.res.headers.has(...)` first.",
    },
  },
  createOnce(context) {
    let reported: WeakSet<Node>;
    return {
      before() {
        reported = new WeakSet();
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return /from\s*["'](?:hono|@hono)\b/u.test(source.text) && /\.header\(/u.test(source.text) &&
          !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || callee.object.type !== "Identifier" || getPropertyName(callee) !== "header" ||
          node.arguments.length < 2) return;
        const source = context.sourceCode;
        const binding = findVariable(source.getScope(callee.object), callee.object.name);
        const middleware = enclosingFunction(node);
        if (binding === null || middleware === null || reported.has(middleware) || binding.defs[0]?.node !== middleware ||
          !isHonoContext(binding, source)) return;
        const header = staticString(node.arguments[0])?.toLowerCase() ?? null;
        const next = followingNext(node, middleware, nextCalls(middleware, source));
        // The handler decides the type of its own body.
        if (next === null || header === "content-type" || isKept(binding, header, next, middleware, source)) return;
        reported.add(middleware);
        context.report({ node, messageId: "headerBeforeNext", data: { context: binding.name } });
      },
    };
  },
});
