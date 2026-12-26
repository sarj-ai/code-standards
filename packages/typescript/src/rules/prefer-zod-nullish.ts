/** @fileoverview prefer-zod-nullish — name the two absence cases together on a Zod schema. */

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { runtimeImportModule } from "../utils/test-mock-provenance.js";
import { zodSchemaChain } from "./_zod-schema.js";

const NAME = "prefer-zod-nullish";
// Replace only these tokens and whitespace. Keep comments, casts and grouping intact.
const PLAIN_WRAPPERS = /^\s*\.nullable\(\)\s*\.optional\(\)$/u;

function classicFactory(base: ESTree.CallExpression, source: Readonly<SourceCode>): boolean {
  let root = base.callee;
  while (root.type === "MemberExpression" && !root.computed) root = root.object;
  if (root.type !== "Identifier") return false;
  const moduleName = runtimeImportModule(source, root);
  return moduleName === "zod" || moduleName === "zod/v4";
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Use `.nullish()` for a Zod schema that accepts both null and undefined.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      preferZodNullish: "Replace `.nullable().optional()` with `.nullish()` to accept null and undefined in one step.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return text.includes(".nullable()") && text.includes(".optional()") && !isGeneratedFile(context, text);
      },
      CallExpression(node: ESTree.CallExpression) {
        const { callee } = node;
        if (callee.type !== "MemberExpression" || callee.property.type !== "Identifier" || callee.property.name !== "optional") return;
        const source = context.sourceCode;
        const chain = zodSchemaChain(node, source);
        if (chain?.methods.length !== 2 || chain.methods[0]?.name !== "nullable" || !classicFactory(chain.base, source)) return;
        const start = chain.base.range[1];
        const end = node.range[1];
        if (!PLAIN_WRAPPERS.test(source.text.slice(start, end))) return;
        context.report({
          loc: { start: chain.base.loc.end, end: node.loc.end },
          messageId: "preferZodNullish",
          fix: (fixer) => fixer.replaceTextRange([start, end], ".nullish()"),
        });
      },
    };
  },
});
