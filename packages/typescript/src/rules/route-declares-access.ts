/** @fileoverview route-declares-access — Require a visible access decision on a locally proven Hono route. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { localValue, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString, staticValue } from "../utils/static-string.js";
import { isHonoContext, isHonoRouter } from "./_http-hono-bindings.js";

const NAME = "route-declares-access";
const OPENAPI_MODULE = "@hono/zod-openapi";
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
const MAX_MARKER_ALIAS_DEPTH = 2;

interface Options {
  readonly markers?: readonly string[];
}

interface RouteConfig {
  method: string | null;
  path: string | null;
  middleware: Node[];
  hasOpaqueSpread: boolean;
}

interface OpenApiRoute {
  readonly method: string;
  readonly path: string;
  readonly middleware: readonly Node[];
  readonly hasOpaqueSpread: boolean;
}

interface LoopRoutes {
  readonly block: Node;
  readonly paths: readonly string[];
}

interface LoopTarget {
  readonly identifier: Identifier;
  readonly readsPathProperty: boolean;
}

interface EnclosingLoop {
  readonly block: Node;
  readonly loop: ESTree.ForOfStatement;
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

function isImportedBinding(
  node: Node,
  source: SourceCode,
  matches: (moduleName: string, imported: string) => boolean,
): boolean {
  if (node.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(node), node.name);
  const def = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (def?.type !== "ImportBinding" || def.node.type !== "ImportSpecifier" || def.node.importKind === "type" ||
    def.parent?.type !== "ImportDeclaration" || def.parent.importKind === "type") return false;
  const name = importSpecifierName(def.node);
  return name !== null && matches(def.parent.source.value, name);
}

function routerKey(receiver: Node, source: SourceCode): Node | null {
  if (receiver.type === "Identifier") {
    return findVariable(source.getScope(receiver), receiver.name)?.defs[0]?.node ?? null;
  }
  if (receiver.type !== "MemberExpression" || receiver.object.type !== "ThisExpression") return null;
  const name = memberKey(receiver);
  if (name === null) return null;
  for (let owner = parentOf(receiver); owner !== null; owner = parentOf(owner)) {
    if (owner.type === "FunctionDeclaration" || owner.type === "FunctionExpression" &&
      parentOf(owner)?.type !== "MethodDefinition") return null;
    if (owner.type !== "ClassDeclaration" && owner.type !== "ClassExpression") continue;
    return owner.body.body.find(member => member.type === "PropertyDefinition" && !member.static &&
      member.readonly && memberKey(member) === name) ?? null;
  }
  return null;
}

function memberKey(node: ESTree.MemberExpression | ESTree.PropertyDefinition): string | null {
  const property = node.type === "MemberExpression" ? node.property : node.key;
  return property.type === "PrivateIdentifier" ? `#${property.name}` : getPropertyName(node);
}

function routePathExpression(arg: Node, source: SourceCode): string | null {
  const literal = staticString(arg);
  if (literal !== null) return literal;
  const value = unwrapExpression(arg);
  if (value.type === "MemberExpression" && !value.optional && getPropertyName(value) === "path") {
    return openApiRoute(value.object, source)?.path ?? null;
  }
  return null;
}

function openApiRoute(input: Node, source: SourceCode): OpenApiRoute | null {
  const unwrapped = unwrapExpression(input);
  const resolved = unwrapped.type === "Identifier" ? localValue(source, unwrapped) : unwrapped;
  if (resolved === null) return null;
  const call = unwrapExpression(resolved);
  if (call.type !== "CallExpression" || call.optional ||
    !isImportedBinding(unwrapExpression(call.callee), source, (mod, name) => mod === OPENAPI_MODULE && name === "createRoute")) {
    return null;
  }
  const first = call.arguments[0];
  const config = first === undefined ? null : unwrapExpression(first);
  if (config?.type !== "ObjectExpression") return null;
  const collected = collectRouteConfig(config, source, 0);
  if (collected.method === null || collected.path === null) return null;
  return {
    method: collected.method,
    path: collected.path,
    middleware: collected.middleware,
    hasOpaqueSpread: collected.hasOpaqueSpread,
  };
}

function collectRouteConfig(config: ESTree.ObjectExpression, source: SourceCode, depth: number): RouteConfig {
  const result: RouteConfig = { method: null, path: null, middleware: [], hasOpaqueSpread: false };
  for (const property of config.properties) {
    if (property.type === "SpreadElement") {
      mergeSpreadConfig(result, property.argument, source, depth);
      continue;
    }
    applyRouteProperty(result, property);
  }
  return result;
}

function mergeSpreadConfig(target: RouteConfig, argument: Node, source: SourceCode, depth: number): void {
  const spread = depth < 2 ? resolveSpreadObject(argument, source) : null;
  if (spread === null) {
    target.hasOpaqueSpread = true;
    return;
  }
  const nested = collectRouteConfig(spread, source, depth + 1);
  if (nested.method !== null) target.method = nested.method;
  if (nested.path !== null) target.path = nested.path;
  if (nested.middleware.length > 0) target.middleware = nested.middleware;
  if (nested.hasOpaqueSpread) target.hasOpaqueSpread = true;
}

function resolveSpreadObject(argument: Node, source: SourceCode): ESTree.ObjectExpression | null {
  const value = unwrapExpression(argument);
  if (value.type === "ObjectExpression") return value;
  if (value.type === "Identifier") {
    const local = localValue(source, value);
    const resolved = local === null ? null : unwrapExpression(local);
    return resolved?.type === "ObjectExpression" ? resolved : null;
  }
  if (value.type === "CallExpression" && !value.optional) {
    const callee = unwrapExpression(value.callee);
    const local = callee.type === "Identifier" ? localValue(source, callee) : null;
    return local === null ? null : returnedObject(unwrapExpression(local));
  }
  return null;
}

function returnedObject(fn: Node): ESTree.ObjectExpression | null {
  if (fn.type === "ArrowFunctionExpression" && fn.body.type !== "BlockStatement") {
    const body = unwrapExpression(fn.body);
    return body.type === "ObjectExpression" ? body : null;
  }
  if (fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression" && fn.type !== "FunctionDeclaration" ||
    fn.body?.type !== "BlockStatement" || fn.body.body.length !== 1) return null;
  const [only] = fn.body.body;
  const argument = only?.type === "ReturnStatement" && only.argument !== null ? unwrapExpression(only.argument) : null;
  return argument?.type === "ObjectExpression" ? argument : null;
}

function applyRouteProperty(
  target: RouteConfig,
  property: Extract<ESTree.ObjectExpression["properties"][number], { type: "Property" }>,
): void {
  switch (getPropertyName(property)) {
    case "method":
      target.method = staticString(property.value)?.toLowerCase() ?? null;
      return;
    case "path":
      target.path = staticString(property.value);
      return;
    case "middleware":
      applyMiddlewareProperty(target, property.value);
      return;
    default:
      return;
  }
}

function applyMiddlewareProperty(target: RouteConfig, expression: Node): void {
  const value = unwrapExpression(expression);
  if (value.type !== "ArrayExpression") {
    target.middleware = [value];
    return;
  }
  const items: Node[] = [];
  for (const element of value.elements) {
    if (element === null || element.type === "SpreadElement") {
      target.hasOpaqueSpread = true;
      return;
    }
    items.push(element);
  }
  target.middleware = items;
}

function loopRoutePaths(call: Node, arg: Node, source: SourceCode): LoopRoutes | null {
  const statement = parentOf(outerExpression(call));
  if (statement?.type !== "ExpressionStatement") return null;
  const enclosing = enclosingForOf(statement);
  if (enclosing === null) return null;
  const loopVar = constLoopVariable(enclosing.loop, source);
  const target = loopVar === null ? null : loopPathTarget(arg);
  if (target === null || findVariable(source.getScope(target.identifier), target.identifier.name) !== loopVar) {
    return null;
  }
  const paths = resolveLoopArray(enclosing.loop.right, target.readsPathProperty, source);
  return paths === null ? null : { block: enclosing.block, paths };
}

function enclosingForOf(statement: Node): EnclosingLoop | null {
  const parent = parentOf(statement);
  const loop = parent?.type === "ForOfStatement" && parent.body === statement
    ? parent
    : loopForBlockStatement(parent, statement);
  if (loop === null) return null;
  const block = parentOf(loop);
  return block?.type === "Program" || block?.type === "BlockStatement" ? { block, loop } : null;
}

function loopForBlockStatement(parent: Node | null, statement: Node): ESTree.ForOfStatement | null {
  if (parent?.type !== "BlockStatement") return null;
  const candidate = parentOf(parent);
  if (candidate?.type !== "ForOfStatement" || candidate.body !== parent) return null;
  const index = parent.body.indexOf(statement as ESTree.Statement);
  if (index < 0 || !parent.body.slice(0, index).every(item => item.type === "ExpressionStatement")) return null;
  return candidate;
}

function constLoopVariable(loop: ESTree.ForOfStatement, source: SourceCode): TsVariable | null {
  if (loop.left.type !== "VariableDeclaration" || loop.left.kind !== "const" || loop.left.declarations.length !== 1) {
    return null;
  }
  const declarator = loop.left.declarations[0];
  return declarator?.id.type === "Identifier" ? findVariable(source.getScope(loop.body), declarator.id.name) : null;
}

function loopPathTarget(arg: Node): LoopTarget | null {
  const unwrapped = unwrapExpression(arg);
  if (unwrapped.type === "Identifier") return { identifier: unwrapped, readsPathProperty: false };
  if (unwrapped.type === "MemberExpression" && !unwrapped.optional &&
    getPropertyName(unwrapped) === "path" && unwrapped.object.type === "Identifier") {
    return { identifier: unwrapped.object, readsPathProperty: true };
  }
  return null;
}

function resolveLoopArray(right: Node, readsPathProperty: boolean, source: SourceCode): string[] | null {
  const array = unwrapExpression(right);
  if (array.type !== "ArrayExpression" || array.elements.length === 0) return null;
  const paths: string[] = [];
  for (const element of array.elements) {
    if (element === null || element.type === "SpreadElement") return null;
    const resolved = readsPathProperty
      ? openApiRoute(element, source)?.path ?? null
      : routePathExpression(element, source);
    if (resolved === null) return null;
    paths.push(resolved);
  }
  return paths;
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

    function isAccessMarker(input: Node, depth = 0): boolean {
      const value = unwrapExpression(input);
      const callee = value.type === "CallExpression" ? unwrapExpression(value.callee) : value;
      if (isImportedBinding(callee, context.sourceCode, (mod, name) =>
        markerNames.has(name) || BUILTIN_MARKERS.get(mod) === name)) {
        return true;
      }
      if (depth >= MAX_MARKER_ALIAS_DEPTH) return false;
      const target = value.type === "Identifier" ? value : value.type === "CallExpression" && callee.type === "Identifier" ? callee : null;
      const resolved = target === null ? null : localValue(context.sourceCode, target);
      return resolved !== null && isAccessMarker(resolved, depth + 1);
    }

    function isAccessMiddleware(input: Node): boolean {
      return isDeclaredAccess(input) || isGate(input, context.sourceCode, false);
    }

    function patternsFor(block: Node, router: Node): string[] {
      const byRouter = middlewareByBlock.get(block) ?? new Map<Node, string[]>();
      middlewareByBlock.set(block, byRouter);
      const patterns = byRouter.get(router) ?? [];
      byRouter.set(router, patterns);
      return patterns;
    }

    function earlierMiddleware(call: Node, receiver: Node): string[] | null {
      const statement = parentOf(outerExpression(call));
      const block = statement?.type === "ExpressionStatement" ? parentOf(statement) : null;
      if (block?.type !== "Program" && block?.type !== "BlockStatement") return null;
      const router = routerKey(receiver, context.sourceCode);
      return router === null ? null : patternsFor(block, router);
    }

    function recordUse(node: ESTree.CallExpression, receiver: Node): void {
      const [first] = node.arguments;
      if (first === undefined) return;
      const source = context.sourceCode;
      const path = routePathExpression(first, source);
      if (path === null && recordLoopedUse(node, first, receiver)) return;
      const middleware = earlierMiddleware(node, receiver);
      if (middleware === null) return;
      const hasAccess = path === null ? isAccessMiddleware(first) : node.arguments.slice(1).some(isAccessMiddleware);
      if (hasAccess) middleware.push(path ?? "*");
    }

    function recordLoopedUse(node: ESTree.CallExpression, first: Node, receiver: Node): boolean {
      const source = context.sourceCode;
      const looped = loopRoutePaths(node, first, source);
      const router = looped === null ? null : routerKey(receiver, source);
      if (looped === null || router === null) return false;
      if (node.arguments.slice(1).some(isAccessMiddleware)) {
        patternsFor(looped.block, router).push(...looped.paths);
      }
      return true;
    }

    function checkOpenApiRoute(node: ESTree.CallExpression, receiver: Node): void {
      const [first] = node.arguments;
      if (first === undefined) return;
      const route = openApiRoute(first, context.sourceCode);
      if (route === null || !VERBS.has(route.method) || !route.path.startsWith("/") || route.path.includes("*")) return;
      const middleware = earlierMiddleware(node, receiver);
      if (!route.middleware.some(isDeclaredAccess) && !route.hasOpaqueSpread &&
        middleware?.some(pattern => coversPath(pattern, route.path)) !== true) {
        context.report({ node, messageId: "missingAccess" });
      }
    }

    function checkVerbRoute(node: ESTree.CallExpression, receiver: Node): void {
      const [first] = node.arguments;
      if (first === undefined) return;
      const path = routePathExpression(first, context.sourceCode);
      const middleware = earlierMiddleware(node, receiver);
      if (path?.startsWith("/") === true && !path.includes("*") &&
        !node.arguments.slice(1, -1).some(isDeclaredAccess) &&
        middleware?.some(pattern => coversPath(pattern, path)) !== true) {
        context.report({ node, messageId: "missingAccess" });
      }
    }

    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, source.text)) return false;
        markerNames = new Set((context.options[0] as Options | undefined)?.markers ?? DEFAULT_MARKERS);
        middlewareByBlock = new WeakMap();
        return source.ast.body.some(statement => statement.type === "ImportDeclaration" &&
          (statement.source.value === "hono" || statement.source.value === OPENAPI_MODULE));
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        if (method === null) return;
        const isUse = method === "use";
        if (!isUse && (method !== "openapi" && !VERBS.has(method) || node.arguments.length < 2) ||
          node.arguments.some(argument => argument.type === "SpreadElement") ||
          !isHonoRouter(callee.object, context.sourceCode)) return;
        const receiver = unwrapExpression(callee.object);
        if (isUse) recordUse(node, receiver);
        else if (method === "openapi") checkOpenApiRoute(node, receiver);
        else checkVerbRoute(node, receiver);
      },
    };
  },
});
