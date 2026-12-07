/** @fileoverview repeated-test-composition — centralize repeated collaborator wiring across sibling tests. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { runtimeNamedImport, vitestFixtureTestName } from "../utils/test-mock-provenance.js";

const NAME = "repeated-test-composition";
const TEST_MODIFIERS: ReadonlySet<string> = new Set(["only", "skip", "concurrent", "sequential"]);
const TEST_NAMES: ReadonlySet<string> = new Set(["test", "it"]);
const SUITE_NAMES: ReadonlySet<string> = new Set(["describe", "suite"]);

function enclosingCallback(statement: Node, source: SourceCode, names: ReadonlySet<string>): ESTree.CallExpression | null {
  const block = parentOf(statement);
  const fn = block?.type === "BlockStatement" ? parentOf(block) : null;
  if (fn?.type !== "FunctionExpression" && fn?.type !== "ArrowFunctionExpression") return null;
  const call = directArgumentCall(fn);
  return call !== null && names.has(runnerName(source, call) ?? "") ? call : null;
}

function runnerName(source: SourceCode, call: ESTree.CallExpression): string | null {
  let callee = unwrapExpression(call.callee);
  while (callee.type === "MemberExpression" && TEST_MODIFIERS.has(getPropertyName(callee) ?? "")) {
    callee = unwrapExpression(callee.object);
  }
  if (callee.type !== "Identifier") return null;
  const imported = runtimeNamedImport(source, callee);
  return imported?.module === "vitest" ? imported.name : vitestFixtureTestName(source, callee);
}

function testRegistration(node: ESTree.NewExpression, source: SourceCode): ESTree.CallExpression | null {
  const declarator = parentOf(node);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== node) return null;
  const statement = parentOf(declarator);
  return statement?.type === "VariableDeclaration" && statement.kind === "const"
    ? enclosingCallback(statement, source, TEST_NAMES) : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Factor repeated collaborator construction shared by sibling Vitest tests.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      repeatedComposition: "Sibling tests construct this collaborator in the same way. Share a typed factory or fixture while keeping each case's inputs explicit.",
    },
  },
  createOnce(context) {
    const groups = new Map<string, Map<ESTree.CallExpression, ESTree.NewExpression>>();
    return {
      before() {
        groups.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      NewExpression(node: ESTree.NewExpression): void {
        if (node.arguments.length < 2 || node.callee.type !== "Identifier") return;
        const source = context.sourceCode;
        const registration = testRegistration(node, source);
        const statement = registration === null ? null : parentOf(registration);
        if (registration === null || statement?.type !== "ExpressionStatement") return;
        const suite = enclosingCallback(statement, source, SUITE_NAMES);
        if (suite === null) return;
        const binding = findVariable(source.getScope(node.callee), node.callee.name);
        const definition = binding?.defs[0];
        if (binding?.defs.length !== 1 || (definition?.type !== "ClassName" && definition?.type !== "ImportBinding")) return;
        const key = JSON.stringify([suite.range[0], definition.node.range[0], source.getText(node)]);
        const tests = groups.get(key) ?? new Map<ESTree.CallExpression, ESTree.NewExpression>();
        if (!tests.has(registration)) tests.set(registration, node);
        groups.set(key, tests);
      },
      "Program:exit"(): void {
        for (const tests of groups.values()) {
          if (tests.size < 3) continue;
          const first = tests.values().next().value;
          if (first !== undefined) context.report({ node: first, messageId: "repeatedComposition" });
        }
      },
    };
  },
});
