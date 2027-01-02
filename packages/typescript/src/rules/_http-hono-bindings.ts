/** @fileoverview _http-hono-bindings — Resolve Hono contexts and error handlers through local router bindings. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { directArgumentCall, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const HANDLER_METHODS: ReadonlySet<string> = new Set([
  "all", "delete", "get", "head", "on", "onError", "openapi", "options", "patch", "post", "put", "use",
]);

const HONO_NAMES: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  ["hono", new Set(["Context", "Handler", "Hono", "MiddlewareHandler"])],
  ["hono/factory", new Set(["createMiddleware"])],
  ["hono/handler", new Set(["defineMiddleware"])],
  ["@hono/zod-openapi", new Set(["OpenAPIHono"])],
]);

function honoImport(node: Node, source: SourceCode, valueOnly: boolean): string | null {
  if (node.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(node), node.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type !== "ImportBinding" || definition.node.type !== "ImportSpecifier" ||
    definition.parent?.type !== "ImportDeclaration") return null;
  const specifier = definition.node;
  const declaration = definition.parent;
  if (valueOnly && (specifier.importKind === "type" || declaration.importKind === "type")) return null;
  const imported = importSpecifierName(specifier);
  return imported !== null && HONO_NAMES.get(declaration.source.value)?.has(imported) === true ? imported : null;
}

function isRouterImport(name: string | null): boolean {
  return name === "Hono" || name === "OpenAPIHono";
}

function routerConstructor(node: Node, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  return value.type === "NewExpression" && isRouterImport(honoImport(unwrapExpression(value.callee), source, true));
}

function memberName(node: ESTree.MemberExpression | ESTree.PropertyDefinition): string | null {
  const property = node.type === "MemberExpression" ? node.property : node.key;
  return property.type === "PrivateIdentifier" ? `#${property.name}` : getPropertyName(node);
}

export function isHonoRouter(node: Node, source: SourceCode): boolean {
  const value = unwrapExpression(node);
  if (value.type === "MemberExpression") return routerField(value, source);
  if (value.type !== "Identifier") return routerConstructor(value, source);
  const initializer = stableConstInitializer(source, value);
  return initializer !== null && routerConstructor(initializer.value, source);
}

/** Whether a name is a parameter typed `OpenAPIHono`. */
export function isOpenApiRouterParameter(node: Node, source: SourceCode): boolean {
  const binding = node.type === "Identifier" ? findVariable(source.getScope(node), node.name) : null;
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type !== "Parameter" || definition.name.type !== "Identifier") return false;
  const type = definition.name.typeAnnotation?.typeAnnotation;
  return type?.type === "TSTypeReference" && honoImport(type.typeName, source, false) === "OpenAPIHono";
}

function routerField(node: ESTree.MemberExpression, source: SourceCode): boolean {
  const name = memberName(node);
  if (node.object.type !== "ThisExpression" || name === null) return false;
  for (let owner = parentOf(node); owner !== null; owner = parentOf(owner)) {
    if (owner.type === "FunctionDeclaration" || owner.type === "FunctionExpression" &&
      parentOf(owner)?.type !== "MethodDefinition") return false;
    if (owner.type !== "ClassDeclaration" && owner.type !== "ClassExpression") continue;
    return owner.body.body.some(member => {
      if (member.type !== "PropertyDefinition" || member.static || !member.readonly || memberName(member) !== name) return false;
      const type = member.typeAnnotation?.typeAnnotation;
      return type?.type === "TSTypeReference" && isRouterImport(honoImport(type.typeName, source, false)) ||
        member.value !== null && routerConstructor(member.value, source);
    });
  }
  return false;
}

function handlerParameter(binding: TsVariable, source: SourceCode): { readonly method: string; readonly index: number } | null {
  const def = binding.defs.length === 1 ? binding.defs[0] : undefined;
  if (def?.type !== "Parameter" || !stableValueBinding(binding)) return null;
  const handler = def.node;
  if (handler.type !== "ArrowFunctionExpression" && handler.type !== "FunctionExpression") return null;
  const index = handler.params.findIndex(parameter => parameter === def.name);
  if (isTypedHandler(handler, source)) return { method: "use", index };
  const call = directArgumentCall(handler);
  if (call === null) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") return isMiddlewareFactory(honoImport(callee, source, true)) ? { method: "use", index } : null;
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  if (method === null || !HANDLER_METHODS.has(method) || !isHonoRouter(callee.object, source)) return null;
  const argument = outerExpression(handler);
  if (method === "openapi" && call.arguments[1] !== argument || method === "onError" && call.arguments[0] !== argument) return null;
  return { method, index };
}

function isMiddlewareFactory(name: string | null): boolean {
  return name === "createMiddleware" || name === "defineMiddleware";
}

function isTypedHandler(handler: Node, source: SourceCode): boolean {
  // The type is on the variable, or on the function that returns this handler.
  const node = outerExpression(handler);
  let owner = parentOf(node);
  if (owner?.type === "ReturnStatement") {
    while (owner !== null && !isFunction(owner)) owner = parentOf(owner);
  }
  const annotation = owner?.type === "VariableDeclarator" ? owner.id.typeAnnotation
    : owner !== null && isFunction(owner) ? owner.returnType : null;
  const name = honoTypeName(annotation?.typeAnnotation, source);
  return name === "MiddlewareHandler" || name === "Handler";
}

export function isHonoContext(binding: TsVariable, source: SourceCode): boolean {
  const def = binding.defs.length === 1 ? binding.defs[0] : undefined;
  if (def?.type !== "Parameter" || def.name.type !== "Identifier" || !stableValueBinding(binding)) return false;
  if (honoTypeName(def.name.typeAnnotation?.typeAnnotation, source) === "Context") return true;
  const handler = handlerParameter(binding, source);
  return handler !== null && handler.index === (handler.method === "onError" ? 1 : 0);
}

export function isHonoThrownError(binding: TsVariable, source: SourceCode): boolean {
  const handler = handlerParameter(binding, source);
  return handler?.method === "onError" && handler.index === 0;
}

function honoTypeName(type: ESTree.TSType | undefined, source: SourceCode): string | null {
  if (type?.type !== "TSTypeReference") return null;
  const direct = honoImport(type.typeName, source, false);
  if (direct !== null || type.typeName.type !== "Identifier") return direct;
  const alias = findVariable(source.getScope(type.typeName), type.typeName.name);
  const declaration = alias?.defs.length === 1 ? alias.defs[0]?.node : undefined;
  const target = declaration?.type === "TSTypeAliasDeclaration" ? declaration.typeAnnotation : undefined;
  return target?.type === "TSTypeReference" ? honoImport(target.typeName, source, false) : null;
}
