/**
 * @fileoverview no-zod-empty-string-default — Avoid empty-string defaults on Zod string schemas; model absence with optional() or nullable().
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-zod-empty-string-default";
const SUMMARY = "Avoid empty-string defaults on Zod string schemas; model absence with optional() or nullable().";
const STRING_FACTORIES: ReadonlySet<string> = new Set(["string", "coerce.string"]);
const TYPE_CHANGING_METHODS: ReadonlySet<string> = new Set(["pipe", "transform"]);

function isEmptyStringDefaultArg(call: ESTree.CallExpression): boolean {
  if (call.arguments.length !== 1) return false;
  const [argument] = call.arguments;
  return argument !== undefined && argument.type !== "SpreadElement" && staticString(argument) === "";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      noZodEmptyStringDefault:
        'Avoid `.default("")` on a Zod string schema; it turns missing input into an empty-string sentinel. Model absence with `.optional()` or `.nullable()`.',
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
        if (!hasZodImport || node.optional) return;
        const callee = unwrapExpression(node.callee);
        if (
          callee.type !== "MemberExpression" ||
          callee.optional ||
          getPropertyName(callee) !== "default" ||
          !isEmptyStringDefaultArg(node)
        ) {
          return;
        }
        const chain = zodSchemaChain(node, context.sourceCode);
        if (
          chain === null ||
          !STRING_FACTORIES.has(chain.factory) ||
          chain.methods.some((method) => method.call !== node && TYPE_CHANGING_METHODS.has(method.name))
        ) {
          return;
        }
        context.report({ node, messageId: "noZodEmptyStringDefault" });
      },
    };
  },
});
