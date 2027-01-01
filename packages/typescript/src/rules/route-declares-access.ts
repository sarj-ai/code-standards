/** @fileoverview route-declares-access — Require a visible access decision on a locally proven Hono route. */

import { defineRule, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString, staticValue } from "../utils/static-string.js";
import { isHonoContext, isHonoRouter } from "./_http-hono-bindings.js";

const NAME = "route-declares-access";
const VERBS: ReadonlySet<string> = new Set(["delete", "get", "head", "patch", "post", "put"]);
const DEFAULT_MARKERS = ["publicRoute", "requireAccessUser", "requireAdmin"] as const;
const BUILTIN_MARKERS: ReadonlyMap<string, string> = new Map([
  ["hono/basic-auth", "basicAuth"],
  ["hono/bearer-auth", "bearerAuth"],
  ["hono/jwt", "jwt"],
]);
const CONTEXT_RESPONSES: ReadonlySet<string> = new Set(["body", "html", "json", "newResponse", "notFound", "redirect", "text"]);
const STATIC_RESPONSES: ReadonlySet<string> = new Set(["error", "json", "redirect"]);
const DENIED_STATUSES: ReadonlySet<unknown> = new Set([401, 403]);

interface Options {
  readonly markers?: readonly string[];
}

function coversPath(middleware: string, route: string): boolean {
  if (middleware === "*" || middleware === "/*" || middleware === route) return true;
  return middleware.endsWith("/*") && route.startsWith(middleware.slice(0, -1));
}

function returnsResponse(node: Node, source: SourceCode, context: TsVariable | null): boolean {
  if (node.type === "NewExpression") return isNativeResponse(unwrapExpression(node.callee), source);
  if (node.type !== "CallExpression" || node.optional) return false;
  const member = unwrapExpression(node.callee);
  if (member.type !== "MemberExpression" || member.optional) return false;
  const receiver = unwrapExpression(member.object);
  const name = getPropertyName(member);
  if (receiver.type !== "Identifier" || name === null) return false;
  if (STATIC_RESPONSES.has(name) && isNativeResponse(receiver, source)) return true;
  const binding = findVariable(source.getScope(receiver), receiver.name);
  return CONTEXT_RESPONSES.has(name) && binding !== null && (binding === context || isHonoContext(binding, source));
}

function isNativeResponse(receiver: Node, source: SourceCode): boolean {
  return receiver.type === "Identifier" && receiver.name === "Response" &&
    !findVariable(source.getScope(receiver), receiver.name)?.defs.length;
}

function deniesCaller(node: Node): boolean {
  if (node.type !== "CallExpression" && node.type !== "NewExpression") return false;
  const init = node.arguments[1];
  if (init === undefined) return false;
  const value = unwrapExpression(init);
  if (value.type !== "ObjectExpression") return DENIED_STATUSES.has(staticValue(value)?.value);
  return value.properties.some(property => property.type === "Property" && getPropertyName(property) === "status" &&
    DENIED_STATUSES.has(staticValue(property.value)?.value));
}

function namedGate(input: Node, source: SourceCode): boolean {
  const name = unwrapExpression(input);
  const value = name.type === "Identifier" ? localValue(source, name) : null;
  return value !== null && isGate(value, source, true);
}

type GateFlow = "response" | "continues" | "stops";

function isGate(input: Node, source: SourceCode, mustDeny: boolean): boolean {
  const handler = unwrapExpression(input);
  if (handler.type !== "ArrowFunctionExpression" && handler.type !== "FunctionExpression" && handler.type !== "FunctionDeclaration" ||
    handler.body === null || handler.type !== "ArrowFunctionExpression" && handler.generator ||
    handler.params.length > 2 || handler.params[0]?.type === "RestElement") return false;
  const { body } = handler;
  const next = handler.params[1];
  if (next !== undefined && next.type !== "Identifier") return false;
  const scope = source.getScope(body);
  if (handler.type !== "ArrowFunctionExpression" && findVariable(scope, "arguments")?.references.length) return false;
  const first = handler.params[0];
  const binding = first?.type === "Identifier" ? findVariable(scope, first.name) : null;
  const honoContext = binding !== null && stableValueBinding(binding) ? binding : null;
  const nextBinding = next === undefined ? null : findVariable(scope, next.name);
  if (next !== undefined && nextBinding === null) return false;

  function usesNext(node: Node): boolean {
    return nextBinding?.references.some(({ identifier }) =>
      identifier.range[0] >= node.range[0] && identifier.range[1] <= node.range[1]) === true;
  }

  function branch(test: Node, consequent: () => GateFlow, alternate: () => GateFlow): GateFlow {
    if (usesNext(test)) return "stops";
    const known = staticValue(test);
    if (known !== null) return known.value ? consequent() : alternate();
    const yes = consequent();
    if (yes === "response") return yes;
    const no = alternate();
    return no === "stops" ? yes : no;
  }

  function response(expression: Node): GateFlow {
    const value = unwrapExpression(expression);
    if (value.type === "AwaitExpression") return response(value.argument);
    if (value.type === "ConditionalExpression") {
      return branch(value.test, () => response(value.consequent), () => response(value.alternate));
    }
    return !usesNext(value) && returnsResponse(value, source, honoContext) && (!mustDeny || deniesCaller(value)) ? "response" : "stops";
  }

  function flow(node: Node): GateFlow {
    switch (node.type) {
      case "BlockStatement":
        for (const statement of node.body) {
          const result = flow(statement);
          if (result !== "continues") return result;
        }
        return "continues";
      case "IfStatement": {
        const alternate = node.alternate;
        return branch(node.test, () => flow(node.consequent), () => alternate === null ? "continues" : flow(alternate));
      }
      case "ReturnStatement":
        return node.argument === null ? "stops" : response(node.argument);
      case "ExpressionStatement":
      case "VariableDeclaration":
      case "EmptyStatement":
        return usesNext(node) ? "stops" : "continues";
      default:
        return "stops";
    }
  }

  return (body.type === "BlockStatement" ? flow(body) : response(body)) === "response";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Declare the access policy for a Hono HTTP route at the registration boundary.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      properties: { markers: { type: "array", items: { type: "string" }, uniqueItems: true } },
      additionalProperties: false,
    }],
    messages: {
      missingAccess: "Declare the access policy for this Hono route with authentication middleware or an explicit public-route marker.",
    },
  },
  createOnce(context) {
    let markerNames = new Set<string>();
    let middlewareByBlock = new WeakMap<Node, Map<Node, string[]>>();

    function isDeclaredAccess(input: Node): boolean {
      return isAccessMarker(input) || namedGate(input, context.sourceCode);
    }

    function isAccessMarker(input: Node): boolean {
      const value = unwrapExpression(input);
      const callee = value.type === "CallExpression" ? unwrapExpression(value.callee) : value;
      if (callee.type !== "Identifier") return false;
      const binding = findVariable(context.sourceCode.getScope(callee), callee.name);
      const def = binding?.defs.length === 1 ? binding.defs[0] : undefined;
      if (def?.type !== "ImportBinding" || def.node.type !== "ImportSpecifier" || def.node.importKind === "type" ||
        def.parent?.type !== "ImportDeclaration" || def.parent.importKind === "type") return false;
      const name = importSpecifierName(def.node);
      return name !== null && (markerNames.has(name) || BUILTIN_MARKERS.get(def.parent.source.value) === name);
    }

    function isAccessMiddleware(input: Node): boolean {
      return isDeclaredAccess(input) || isGate(input, context.sourceCode, false);
    }

    function earlierMiddleware(call: Node, receiver: Node): string[] | null {
      const statement = parentOf(outerExpression(call));
      const block = statement?.type === "ExpressionStatement" ? parentOf(statement) : null;
      if (block?.type !== "Program" && block?.type !== "BlockStatement" || receiver.type !== "Identifier") return null;
      const router = findVariable(context.sourceCode.getScope(receiver), receiver.name)?.defs[0]?.node;
      if (router === undefined) return null;
      const byRouter = middlewareByBlock.get(block) ?? new Map<Node, string[]>();
      middlewareByBlock.set(block, byRouter);
      const patterns = byRouter.get(router) ?? [];
      byRouter.set(router, patterns);
      return patterns;
    }

    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, source.text)) return false;
        markerNames = new Set((context.options[0] as Options | undefined)?.markers ?? DEFAULT_MARKERS);
        middlewareByBlock = new WeakMap();
        return source.ast.body.some(statement => statement.type === "ImportDeclaration" &&
          (statement.source.value === "hono" || statement.source.value === "@hono/zod-openapi"));
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        if (method === null || method !== "use" && !VERBS.has(method) ||
          !isHonoRouter(callee.object, context.sourceCode) || node.arguments.some(argument => argument.type === "SpreadElement")) return;
        const path = staticString(node.arguments[0]);
        const middleware = earlierMiddleware(node, unwrapExpression(callee.object));
        if (method === "use") {
          const first = node.arguments[0];
          if (middleware !== null && (path === null ? first !== undefined && isAccessMiddleware(first) :
            node.arguments.slice(1).some(isAccessMiddleware))) middleware.push(path ?? "*");
        } else if (path?.startsWith("/") === true && !path.includes("*") && node.arguments.length >= 2 &&
          !node.arguments.slice(1, -1).some(isDeclaredAccess) &&
          middleware?.some(pattern => coversPath(pattern, path)) !== true) {
          context.report({ node, messageId: "missingAccess" });
        }
      },
    };
  },
});
