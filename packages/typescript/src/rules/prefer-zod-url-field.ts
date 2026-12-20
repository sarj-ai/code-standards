/** @fileoverview prefer-zod-url-field — declare URL formats on URL-named Zod fields. */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import {
  ZOD_FIELD_WRAPPERS, unwrapZodFieldWrappers, zodExtensionShape, zodObjectFields, zodObjectShape, zodSchemaChain,
} from "./_zod-schema.js";

const NAME = "prefer-zod-url-field";
const SUMMARY = "Validate URL-named Zod fields with a URL or path schema.";
const URL_FIELD = /^(?:url|uri)$|(?:Url|URL|Uri|URI|_url|_uri)$/u;
const EXEMPT_FIELD = /(?:redirect(?:_?uri|_?url)|database_?url|(?:^|_)sql_uri|sqlUri|dsn)$/iu;
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const PLAIN_STRING_CHECKS: ReadonlySet<string> = new Set([
  ...ZOD_FIELD_WRAPPERS, "length", "max", "min", "nonempty", "normalize", "toLowerCase", "toUpperCase", "trim",
]);

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      urlField: "Declare the accepted URL scheme for `{{field}}`, or use a named path schema for a relative URL.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const text = context.sourceCode.text;
        return !text.includes("zod") || isGeneratedFile(context, text) ? false : undefined;
      },
      CallExpression(node) {
        const shape = zodObjectShape(node, context.sourceCode) ?? zodExtensionShape(node);
        if (shape === null) return;
        for (const { name, property } of zodObjectFields(shape)) {
          if (!URL_FIELD.test(name) || EXEMPT_FIELD.test(name)) continue;
          const chain = zodSchemaChain(unwrapZodFieldWrappers(property.value, context.sourceCode), context.sourceCode);
          if (chain === null || !STRING_FACTORIES.has(chain.factory) ||
            !chain.methods.every(({ name: method }) => method !== "brand" && PLAIN_STRING_CHECKS.has(method))) continue;
          context.report({ node: property, messageId: "urlField", data: { field: name } });
        }
      },
    };
  },
});
