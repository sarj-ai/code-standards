/**
 * @fileoverview require-openapi-body-required — State whether a validated OpenAPI request body may be absent.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration, writtenMember } from "../utils/stable-value-binding.js";
import { staticPropertyName } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "require-openapi-body-required";
const MODULE = "@hono/zod-openapi";
const MODULES: ReadonlySet<string> = new Set([MODULE]);
const ROUTE_FACTORY: ReadonlySet<string> = new Set(["createRoute"]);
/** The media types that `@hono/zod-openapi` validates. It only documents the others. */
const VALIDATED_MEDIA_TYPE = /^(?:application\/(?:[a-z\-.]+\+)?json|multipart\/form-data|application\/x-www-form-urlencoded)\b/u;

/** An object literal, written in place or in a local constant whose properties are never assigned. */
function objectLiteral(node: Node, source: SourceCode): ESTree.ObjectExpression | null {
  const value = unwrapExpression(node);
  if (value.type === "ObjectExpression") return value;
  if (value.type !== "Identifier") return null;
  const initializer = stableConstInitializer(source, value);
  if (initializer === null || initializer.variable.references.some(({ identifier }) => {
    const parent = parentOf(identifier);
    return parent?.type === "MemberExpression" && parent.object === identifier && writtenMember(parent);
  })) return null;
  const literal = unwrapExpression(initializer.value);
  return literal.type === "ObjectExpression" ? literal : null;
}

/** The properties by name, or null when a spread or computed key hides one. */
function namedProperties(object: ESTree.ObjectExpression, source: SourceCode): ReadonlyMap<string, ObjectPropertyNode> | null {
  const properties = new Map<string, ObjectPropertyNode>();
  for (const property of object.properties) {
    if (property.type !== "Property") return null;
    const name = staticPropertyName(property, source);
    if (name === null) return null;
    properties.set(name, property);
  }
  return properties;
}

/** The last property called `name`, or null when a later spread or computed key may replace it. */
function propertyObject(object: ESTree.ObjectExpression, name: string, source: SourceCode): ESTree.ObjectExpression | null {
  for (const property of object.properties.toReversed()) {
    if (property.type !== "Property") return null;
    const key = staticPropertyName(property, source);
    if (key === null) return null;
    if (key === name) return objectLiteral(property.value, source);
  }
  return null;
}

function hasValidatedSchema(content: ESTree.ObjectExpression, source: SourceCode): boolean {
  return content.properties.some((property) => {
    if (property.type !== "Property" || !VALIDATED_MEDIA_TYPE.test(staticPropertyName(property, source) ?? "")) return false;
    const media = objectLiteral(property.value, source);
    const schema = media === null ? undefined : namedProperties(media, source)?.get("schema");
    // An object literal is a plain OpenAPI schema, which the library documents but does not run.
    return schema !== undefined && objectLiteral(schema.value, source) === null;
  });
}

/** Whether a local function returns `createRoute({ ...route })` for its first parameter and leaves the request alone. */
function forwardsRoute(callee: Node, source: SourceCode): boolean {
  const declaration = callee.type === "Identifier" ? stableFunctionDeclaration(source, callee) : null;
  const parameter = declaration?.params[0];
  const statement = declaration?.body?.body.length === 1 ? declaration.body.body[0] : undefined;
  if (parameter?.type !== "Identifier" || statement?.type !== "ReturnStatement" || statement.argument === null) return false;
  const call = unwrapExpression(statement.argument);
  if (call.type !== "CallExpression" || !isImportedCall(source, call, ROUTE_FACTORY, MODULES)) return false;
  const route = call.arguments[0];
  if (route?.type !== "ObjectExpression") return false;
  for (const property of route.properties.toReversed()) {
    if (property.type === "SpreadElement") return property.argument.type === "Identifier" && property.argument.name === parameter.name;
    const name = staticPropertyName(property, source);
    if (name === null || name === "request") return false;
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "State whether a validated OpenAPI request body may be absent.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      stateRequired:
        "Set `required` on this request body. Without it, a request with no body skips the schema and the handler reads `{}`. Use `required: true`, or `required: false` if the handler accepts `{}`.",
    },
  },
  createOnce(context) {
    const reported = new Set<Node>();
    return {
      before() {
        reported.clear();
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return source.ast.body.some((node) => node.type === "ImportDeclaration" && node.source.value === MODULE) &&
          !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const [argument] = node.arguments;
        if (argument === undefined || argument.type === "SpreadElement" ||
          !isImportedCall(source, node, ROUTE_FACTORY, MODULES) && !forwardsRoute(node.callee, source)) return;
        const route = objectLiteral(argument, source);
        const request = route && propertyObject(route, "request", source);
        const body = request && propertyObject(request, "body", source);
        const properties = body && namedProperties(body, source);
        const contentProperty = properties?.get("content");
        if (!properties || contentProperty === undefined || properties.has("required") || reported.has(contentProperty)) return;
        const content = objectLiteral(contentProperty.value, source);
        if (content === null || !hasValidatedSchema(content, source)) return;
        reported.add(contentProperty);
        context.report({ node: contentProperty.key, messageId: "stateRequired" });
      },
    };
  },
});
