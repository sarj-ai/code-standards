/** @fileoverview prefer-zod-instant-schema — validate instants with a semantic schema and explicit units. */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import {
  ZOD_FIELD_WRAPPERS, unwrapZodFieldWrappers, zodExtensionShape, zodMethodName, zodObjectFields, zodObjectShape, zodSchemaChain,
  type ZodSchemaChain,
} from "./_zod-schema.js";

const NAME = "prefer-zod-instant-schema";
const SUMMARY = "Declare a datetime format or explicit time unit on Zod instant fields.";
const INSTANT_FIELD = /(?:At|Timestamp|_at|_timestamp)$|^timestamp$/u;
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const PLAIN_STRING_CHECKS: ReadonlySet<string> = new Set([
  ...ZOD_FIELD_WRAPPERS, "length", "max", "min", "nonempty", "normalize", "toLowerCase", "toUpperCase", "trim",
]);
const NUMERIC_FACTORIES: ReadonlySet<string> = new Set([
  "number", "coerce.number", "int", "int32", "uint32", "float32", "float64",
  "bigint", "coerce.bigint", "int64", "uint64",
]);
const NUMERIC_CHECKS: ReadonlySet<string> = new Set([
  ...ZOD_FIELD_WRAPPERS, "finite", "gt", "gte", "int", "lt", "lte", "max", "min", "multipleOf",
  "negative", "nonnegative", "nonpositive", "positive", "safe", "step",
]);
const INSTANT_SCHEMA_NAME = /instant|time|date|epoch|unix|iso|second|milli|micro|nano|ms(?:schema)?$/iu;

/** The field's schema chain, read through one same-file alias unless its name declares an instant or a time unit. */
function instantFieldChain(input: Node, source: Readonly<SourceCode>): ZodSchemaChain | null {
  let node = unwrapZodFieldWrappers(input, source);
  const chain = zodSchemaChain(node, source);
  if (chain !== null) return chain;
  while (node.type === "CallExpression" && !node.optional) {
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "MemberExpression" || callee.optional) return null;
    const method = getPropertyName(callee);
    if (method === null || method === "brand" || !ZOD_FIELD_WRAPPERS.has(method)) return null;
    node = unwrapExpression(callee.object);
  }
  if (node.type !== "Identifier" || INSTANT_SCHEMA_NAME.test(node.name)) return null;
  const alias = stableConstInitializer(source, node);
  if (alias === null || alias.declaration.id.typeAnnotation != null) return null;
  return zodSchemaChain(unwrapZodFieldWrappers(alias.value, source), source);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      stringInstant: "Declare the datetime format for `{{field}}` with an ISO datetime or a named instant schema.",
      numericInstant: "Declare the time unit for `{{field}}` in its field name or use a named time schema.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const text = context.sourceCode.text;
        if (!text.includes("zod") || isGeneratedFile(context, text)) return false;
        return undefined;
      },
      CallExpression(node) {
        const shape = zodObjectShape(node, context.sourceCode) ?? zodExtensionShape(node);
        if (shape === null) return;
        for (const { name, property } of zodObjectFields(shape, { staticComputedKeys: true })) {
          if (!INSTANT_FIELD.test(name)) continue;
          const chain = instantFieldChain(property.value, context.sourceCode);
          if (chain === null) continue;
          if (STRING_FACTORIES.has(chain.factory) && chain.methods.every(({ name: method }) => method !== "brand" && PLAIN_STRING_CHECKS.has(method))) {
            context.report({ node: property, messageId: "stringInstant", data: { field: name } });
          } else if (NUMERIC_FACTORIES.has(chain.factory) &&
            chain.methods.every((method) => method.name !== "brand" && NUMERIC_CHECKS.has(zodMethodName(method, context.sourceCode)))) {
            context.report({ node: property, messageId: "numericInstant", data: { field: name } });
          }
        }
      },
    };
  },
});
