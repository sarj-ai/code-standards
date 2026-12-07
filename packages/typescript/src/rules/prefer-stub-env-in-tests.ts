/** @fileoverview prefer-stub-env-in-tests — give test environment mutations a Vitest restore path. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { runtimeImportModule, runtimeNamedImport } from "../utils/test-mock-provenance.js";

const NAME = "prefer-stub-env-in-tests";
const PROCESS_MODULES: ReadonlySet<string> = new Set(["node:process", "process"]);

function processEnvironment(source: SourceCode, expression: Node): boolean {
  const node = unwrapExpression(expression);
  if (node.type === "Identifier") {
    const imported = runtimeNamedImport(source, node);
    return imported !== null && PROCESS_MODULES.has(imported.module) && imported.name === "env";
  }
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "env") return false;
  const process = unwrapExpression(node.object);
  if (process.type !== "Identifier") return false;
  const imported = runtimeImportModule(source, process);
  if (imported !== null) return PROCESS_MODULES.has(imported);
  const binding = findVariable(source.getScope(process), process.name);
  return process.name === "process" && (binding === null || binding.defs.length === 0 &&
    !binding.references.some(reference => reference.isWrite()));
}

function vitestRuntimeImport(statement: ESTree.Program["body"][number]): boolean {
  return statement.type === "ImportDeclaration" && statement.source.value === "vitest" &&
    statement.importKind !== "type" && statement.specifiers.some(
      specifier => specifier.type !== "ImportSpecifier" || specifier.importKind !== "type",
    );
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Use vi.stubEnv for process environment changes in Vitest tests.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      stubEnv: "Use vi.stubEnv to change this process environment entry and restore it with vi.unstubAllEnvs at the end of its scope.",
    },
  },
  createOnce(context) {
    function check(target: Node): void {
      const node = unwrapExpression(target);
      if (node.type === "MemberExpression" && processEnvironment(context.sourceCode, node.object)) {
        context.report({ node, messageId: "stubEnv" });
      }
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const { ast, text } = context.sourceCode;
        if (!isTestFile(file) || isGeneratedFile(file, text) || !ast.body.some(vitestRuntimeImport)) return false;
        return undefined;
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        check(node.left);
      },
      UpdateExpression(node: ESTree.UpdateExpression): void {
        check(node.argument);
      },
      UnaryExpression(node: ESTree.UnaryExpression): void {
        if (node.operator === "delete") check(node.argument);
      },
    };
  },
});
