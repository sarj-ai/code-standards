/** @fileoverview route-declares-access — Require a visible access decision on a locally proven Hono route. */

import { defineRule, type Node } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { isHonoRouter } from "./_http-hono-bindings.js";

const NAME = "route-declares-access";
const VERBS: ReadonlySet<string> = new Set(["delete", "get", "head", "patch", "post", "put"]);
const DEFAULT_MARKERS = ["publicRoute", "requireAccessUser", "requireAdmin"] as const;
const BUILTIN_MARKERS: ReadonlyMap<string, string> = new Map([
  ["hono/basic-auth", "basicAuth"],
  ["hono/bearer-auth", "bearerAuth"],
  ["hono/jwt", "jwt"],
]);

interface Options {
  readonly markers?: readonly string[];
}

function coversPath(middleware: string, route: string): boolean {
  if (middleware === "*" || middleware === "/*" || middleware === route) return true;
  return middleware.endsWith("/*") && route.startsWith(middleware.slice(0, -1));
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
          if (middleware !== null && (path === null ? first !== undefined && isAccessMarker(first) :
            node.arguments.slice(1).some(isAccessMarker))) middleware.push(path ?? "*");
        } else if (path?.startsWith("/") === true && !path.includes("*") && node.arguments.length >= 2 &&
          !node.arguments.slice(1, -1).some(isAccessMarker) && middleware?.some(pattern => coversPath(pattern, path)) !== true) {
          context.report({ node, messageId: "missingAccess" });
        }
      },
    };
  },
});
