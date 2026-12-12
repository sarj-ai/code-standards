/**
 * @fileoverview prefer-zod-email-field — Validate email-named Zod fields with z.email() or a named email schema.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isZodModule } from "../utils/zod.js";
import { ZOD_FIELD_WRAPPERS, zodObjectFields, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const NAME = "prefer-zod-email-field";
const SUMMARY = "Validate email-named Zod fields with z.email() or a named email schema.";
const EMAIL_FIELD = /^(?:email)$|(?:Email|EMAIL|_email|_EMAIL)$/u;
const EXEMPT_FIELD =
  /(?:email_?(?:body|subject|template|domain|html|text|content|message|title|header|footer|preview|snippet|prefix|suffix|provider|type|status|label|tag)|Email(?:Body|Subject|Template|Domain|Html|Text|Content|Message|Title|Header|Footer|Preview|Snippet|Prefix|Suffix|Provider|Type|Status|Label|Tag))$/iu;
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const PLAIN_STRING_CHECKS: ReadonlySet<string> = new Set([
  ...ZOD_FIELD_WRAPPERS, "length", "max", "min", "nonempty", "toLowerCase", "toUpperCase", "trim",
]);

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      preferZodEmailField:
        "Validate email field `{{field}}` with `z.email()` or a named email schema instead of a plain `z.string()`.",
    },
  },
  createOnce(context) {
    let hasZodImport = false;
    return {
      before() {
        hasZodImport = false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ImportDeclaration(node: Node) {
        if (node.type === "ImportDeclaration" && node.importKind !== "type" && isZodModule(node.source.value)) {
          hasZodImport = true;
        }
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!hasZodImport) return;
        const shape = zodObjectShape(node, context.sourceCode);
        if (shape === null) return;
        for (const { name, property } of zodObjectFields(shape)) {
          if (!EMAIL_FIELD.test(name) || EXEMPT_FIELD.test(name)) continue;
          const chain = zodSchemaChain(property.value, context.sourceCode);
          if (
            chain === null ||
            !STRING_FACTORIES.has(chain.factory) ||
            !chain.methods.every(({ name: method }) => method !== "brand" && PLAIN_STRING_CHECKS.has(method))
          ) {
            continue;
          }
          context.report({ node: property, messageId: "preferZodEmailField", data: { field: name } });
        }
      },
    };
  },
});
