/** @fileoverview require-each-title-placeholder — make a Vitest table title identify the case it runs. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { runtimeNamedImport, vitestFixtureTestName } from "../utils/test-mock-provenance.js";

const NAME = "require-each-title-placeholder";
const RUNNERS: ReadonlySet<string> = new Set(["describe", "suite", "test", "it"]);
const MODIFIERS: ReadonlySet<string> = new Set(["only", "skip", "concurrent", "sequential", "fails"]);
// Vitest consumes %c without printing the row value.
const SUBSTITUTION = /%[sdifjoO#$]|\$[\p{ID_Continue}]+/u;

function isLiteralCaseTable(source: SourceCode, expression: Node): boolean {
  const call = unwrapExpression(expression);
  if (call.type !== "CallExpression" || call.callee.type !== "MemberExpression") return false;
  const method = getPropertyName(call.callee);
  if ((method !== "each" && method !== "for") || !isVitestRunner(source, call.callee.object)) return false;
  const [table] = call.arguments;
  if (table === undefined) return false;
  const rows = unwrapExpression(table);
  return rows.type === "ArrayExpression" &&
    rows.elements.filter(element => element !== null && element.type !== "SpreadElement").length >= 2;
}

function isVitestRunner(source: SourceCode, expression: Node): boolean {
  let runner = unwrapExpression(expression);
  while (runner.type === "MemberExpression" && MODIFIERS.has(getPropertyName(runner) ?? "")) {
    runner = unwrapExpression(runner.object);
  }
  if (runner.type !== "Identifier") return false;
  const imported = runtimeNamedImport(source, runner);
  return imported?.module === "vitest" && RUNNERS.has(imported.name) ||
    vitestFixtureTestName(source, runner) !== null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Include a case placeholder in static Vitest table titles.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      caseTitle: "Every row uses this same title. Include a case name such as $name or a format placeholder such as %s.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const [title] = node.arguments;
        if (title === undefined || !isLiteralCaseTable(context.sourceCode, node.callee)) return;
        const value = staticString(unwrapExpression(title));
        // Keep escaped percents from joining a dollar sign to a field name.
        if (value !== null && !SUBSTITUTION.test(value.replaceAll("%%", " "))) {
          context.report({ node: title, messageId: "caseTitle" });
        }
      },
    };
  },
});
