/** @fileoverview no-raw-sql-in-tests — keep SQL out of tests that exercise the application boundary. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { runtimeNamedImport } from "../utils/test-mock-provenance.js";

const NAME = "no-raw-sql-in-tests";
const SQL = /^\s*select\b/iu;
const FIXTURE_PATH = /(?:^|[\\/._-])migrations?(?:[\\/._-]|$)|(?:^|[\\/])(?:fixtures?|__fixtures__|test-support)(?:[\\/]|$)/iu;

function database(source: SourceCode, expression: Node): boolean {
  const node = unwrapExpression(expression);
  if (node.type === "Identifier") {
    const binding = stableConstInitializer(source, node);
    return binding !== null && database(source, binding.value);
  }
  if (node.type === "NewExpression" && node.callee.type === "Identifier") {
    const binding = runtimeNamedImport(source, node.callee);
    return binding?.module === "node:sqlite" && binding.name === "DatabaseSync";
  }
  if (node.type !== "MemberExpression" || node.object.type !== "Identifier") return false;
  const binding = runtimeNamedImport(source, node.object);
  return binding?.name === "env" && (binding.module === "cloudflare:workers" || binding.module === "cloudflare:test");
}

function sqlText(node: Node): string {
  const value = unwrapExpression(node);
  return value.type === "TemplateLiteral"
    ? value.quasis[0]?.value.cooked ?? ""
    : staticString(value) ?? "";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Exercise the owning store or service instead of executing raw SQL in tests.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      rawSql: "This test uses SQL through the database binding. Exercise its owning store or service, or put shared fixture setup behind a test-support helper.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { filename, cwd, sourceCode } = context;
        const file = { filename, cwd };
        if (!isTestFile(file) || isGeneratedFile(file, sourceCode.text) || FIXTURE_PATH.test(filename)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const method = getPropertyName(callee);
        const argument = node.arguments[0];
        if ((method === "prepare" || method === "exec") && argument !== undefined &&
            SQL.test(sqlText(argument)) && database(context.sourceCode, callee.object)) {
          context.report({ node: argument, messageId: "rawSql" });
        }
      },
    };
  },
});
