/** @fileoverview prefer-zod-instant-schema — validate instants with a semantic schema and explicit units. */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import {
  ZOD_FIELD_WRAPPERS, unwrapZodFieldWrappers, zodExtensionShape, zodIntegerCheck, zodObjectFields, zodObjectShape, zodSchemaChain,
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
        if (!text.includes("zod") || !/(?:At|Timestamp|_at|_timestamp|timestamp)/u.test(text) ||
          isGeneratedFile(context, text)) return false;
        return undefined;
      },
      CallExpression(node) {
        const shape = zodObjectShape(node, context.sourceCode) ?? zodExtensionShape(node);
        if (shape === null) return;
        for (const { name, property } of zodObjectFields(shape)) {
          if (!INSTANT_FIELD.test(name)) continue;
          const chain = zodSchemaChain(unwrapZodFieldWrappers(property.value, context.sourceCode), context.sourceCode);
          if (chain === null) continue;
          if (STRING_FACTORIES.has(chain.factory) && chain.methods.every(({ name: method }) => method !== "brand" && PLAIN_STRING_CHECKS.has(method))) {
            context.report({ node: property, messageId: "stringInstant", data: { field: name } });
          } else if (NUMERIC_FACTORIES.has(chain.factory) &&
            chain.methods.every(({ name: method, call }) => method !== "brand" &&
              (NUMERIC_CHECKS.has(method) || method === "check" && zodIntegerCheck(call, context.sourceCode)))) {
            context.report({ node: property, messageId: "numericInstant", data: { field: name } });
          }
        }
      },
    };
  },
});
