/**
 * @fileoverview require-openapi-body-required — State whether a validated OpenAPI request body may be absent.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { HONO_ZOD_OPENAPI } from "../utils/module-names.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { staticPropertyName } from "../utils/static-string.js";
import { objectLiteral, openApiRoute, propertyObject } from "./_openapi-route.js";

const NAME = "require-openapi-body-required";
/** The media types that `@hono/zod-openapi` validates. It only documents the others. */
const VALIDATED_MEDIA_TYPE = /^(?:application\/(?:[a-z\-.]+\+)?json|multipart\/form-data|application\/x-www-form-urlencoded)\b/u;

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

function hasValidatedSchema(content: ESTree.ObjectExpression, source: SourceCode): boolean {
  return content.properties.some((property) => {
    if (property.type !== "Property" || !VALIDATED_MEDIA_TYPE.test(staticPropertyName(property, source) ?? "")) return false;
    const media = objectLiteral(property.value, source);
    const schema = media === null ? undefined : namedProperties(media, source)?.get("schema");
    // An object literal is a plain OpenAPI schema, which the library documents but does not run.
    return schema !== undefined && objectLiteral(schema.value, source) === null;
  });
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
        return source.ast.body.some((node) => node.type === "ImportDeclaration" && node.source.value === HONO_ZOD_OPENAPI) &&
          !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const route = openApiRoute(node, source);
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
