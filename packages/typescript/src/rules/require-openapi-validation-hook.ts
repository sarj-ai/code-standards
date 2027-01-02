/**
 * @fileoverview require-openapi-validation-hook — Answer invalid requests to an OpenAPI route in the error shape the contract documents.
 */

import { dirname } from "node:path";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, isFunction, outerExpression, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { HONO_ZOD_OPENAPI } from "../utils/module-names.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, scopedStaticString, staticString } from "../utils/static-string.js";
import { candidatePaths, declarationIndex } from "./_declaration-index.js";
import { isHonoRouter, isOpenApiRouterParameter } from "./_http-hono-bindings.js";
import { objectRefusesText } from "./_object-refuses-text.js";
import { openApiRoute, propertyObject, propertyValue } from "./_openapi-route.js";
import { findPackageRoot } from "./_shadcn-project.js";

const NAME = "require-openapi-validation-hook";
const DEFAULT_HOOK = "defaultHook";
/** The parts that count without a look at their schema: a repeated query key or a body of the wrong shape fails almost any. */
const FALLIBLE_TARGETS: ReadonlySet<string> = new Set(["form", "json", "query"]);
const OPTIONAL_TEXT_PARTS = ["headers", "cookies"] as const;
/** A path parameter whose pattern in the route may already enforce its schema. */
const PATTERN_PARAMETER = /(?::[^/{}]+|\})\{/u;
/** A bound for constants that are defined through each other. */
const MAX_CHAIN = 200;
/** A contract that documents the library's own answer, by hand or with the helper from `stoker`. The library never sends `error` as text. */
const DOCUMENTS_LIBRARY_ERROR = /\bsuccess["']?\s*:\s*z\s*\.\s*literal\(\s*false\s*\)(?!\s*,\s*["']?error["']?\s*:\s*z\s*\.\s*string\b)|\bcreateErrorSchema\b/u;

const CREATES_ROUTER = /\b(?:new|extends)\s+(?:\w+\.)?OpenAPIHono\b|\bOpenAPIHono\s+as\s/u;

interface PackageRouters {
  readonly hooked: boolean;
  /** False if every router of the package is made by another package, which may set the hook. */
  readonly created: boolean;
}

const routersByPackage = new Map<string, PackageRouters>();

function unhookedRegistration(call: ESTree.CallExpression, source: SourceCode): ESTree.CallExpression | null {
  const registration = getPropertyName(unwrapExpression(call.callee)) === "openapi" ? call : readingRegistration(call, source);
  const [route, handler] = registration?.arguments ?? [];
  if (registration?.arguments.length !== 2 || route === undefined || route.type === "SpreadElement" || handler?.type === "SpreadElement") return null;
  const method = unwrapExpression(registration.callee);
  if (method.type !== "MemberExpression" || getPropertyName(method) !== "openapi") return null;
  const router = chainStart(method.object, source);
  if (!isHonoRouter(router, source) && !isOpenApiRouterParameter(router, source)) return null;
  return registration !== call || declaresFallibleText(route, source) ? registration : null;
}

function readingRegistration(call: ESTree.CallExpression, source: SourceCode): ESTree.CallExpression | null {
  // `call` is `c.req.valid("json")` in the handler; the result is the `openapi` call around that handler.
  const callee = unwrapExpression(call.callee);
  const [target] = call.arguments;
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "valid" || target === undefined ||
    !FALLIBLE_TARGETS.has(staticString(target) ?? "")) return null;
  const request = unwrapExpression(callee.object);
  if (request.type !== "MemberExpression" || getPropertyName(request) !== "req") return null;
  const context = unwrapExpression(request.object);
  const binding = context.type === "Identifier" ? findVariable(source.getScope(context), context.name) : null;
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (!binding || definition?.type !== "Parameter" || !stableValueBinding(binding)) return null;
  const handler = definition.node;
  if (!isFunction(handler) || handler.params[0] !== definition.name) return null;
  const registration = directArgumentCall(handler);
  return registration?.arguments[1] === outerExpression(handler) ? registration : null;
}

function declaresFallibleText(registered: Node, source: SourceCode): boolean {
  const route = openApiRoute(registered, source);
  const request = route === null ? null : propertyObject(route, "request", source);
  if (route === null || request === null) return false;
  const pathValue = propertyValue(route, "path", source);
  const path = pathValue === null ? null : scopedStaticString(pathValue, source);
  const params = propertyValue(request, "params", source);
  if (params !== null && path !== null && !PATTERN_PARAMETER.test(path) && objectRefusesText(params, false, source)) return true;
  return OPTIONAL_TEXT_PARTS.some((part) => {
    const schema = propertyValue(request, part, source);
    return schema !== null && objectRefusesText(schema, true, source);
  });
}

function chainStart(node: Node, source: SourceCode): Node {
  // `app.openapi(...).openapi(...)` and `const v1 = app.basePath("/v1")` both keep the hook of `app`.
  let current = unwrapExpression(node);
  for (let step = 0; step < MAX_CHAIN; step += 1) {
    const callee = current.type === "CallExpression" ? unwrapExpression(current.callee) : null;
    const initializer = current.type === "Identifier" ? stableConstInitializer(source, current) : null;
    const previous = callee?.type === "MemberExpression" ? callee.object : initializer?.value;
    if (previous === undefined) break;
    current = unwrapExpression(previous);
  }
  return current;
}

function packageRouters(filename: string): PackageRouters {
  const root = findPackageRoot(dirname(filename));
  if (root === null) return { hooked: false, created: true };
  let routers = routersByPackage.get(root);
  if (routers === undefined) {
    const index = declarationIndex(root, {
      mayDeclare: (text, kind) => kind === "option" ? text.includes(DEFAULT_HOOK) : CREATES_ROUTER.test(text),
      eachDeclaration: () => undefined,
      nestedPackages: false,
    });
    routers = {
      // A parent router in another file hands its hook to the routers it mounts.
      hooked: candidatePaths(index, "option", DEFAULT_HOOK).length > 0,
      created: candidatePaths(index, "constructor", "OpenAPIHono").length > 0,
    };
    routersByPackage.set(root, routers);
  }
  return routers;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Answer invalid requests to an OpenAPI route in the error shape its contract documents.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      passHook:
        "Pass a hook as the third argument, or set `defaultHook` on the router. Without one, an invalid request gets the library's own 400 body, with `success: false` and a `ZodError` object in `error`, which this route's contract may not document.",
    },
  },
  createOnce(context) {
    const registrations = new Set<ESTree.CallExpression>();
    let optionsUnknown = false;
    return {
      before() {
        registrations.clear();
        optionsUnknown = false;
        const { ast, text } = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return ast.body.some((node) => node.type === "ImportDeclaration" && node.source.value === HONO_ZOD_OPENAPI) &&
          !text.includes(DEFAULT_HOOK) && !DOCUMENTS_LIBRARY_ERROR.test(text) && !isTestFile(file) && !isGeneratedFile(file, text);
      },
      NewExpression(node) {
        const [options] = node.arguments;
        if (options === undefined || !isHonoRouter(node, context.sourceCode)) return;
        const literal = unwrapExpression(options);
        optionsUnknown ||= literal.type !== "ObjectExpression" || literal.properties.some((property) => property.type !== "Property");
      },
      CallExpression(node) {
        const registration = unhookedRegistration(node, context.sourceCode);
        if (registration !== null) registrations.add(registration);
      },
      "Program:exit"() {
        if (registrations.size === 0 || optionsUnknown) return;
        const { hooked, created } = packageRouters(context.filename);
        if (hooked || !created && !CREATES_ROUTER.test(context.sourceCode.text)) return;
        for (const registration of registrations) {
          const callee = unwrapExpression(registration.callee);
          context.report({ node: callee.type === "MemberExpression" ? callee.property : callee, messageId: "passHook" });
        }
      },
    };
  },
});
