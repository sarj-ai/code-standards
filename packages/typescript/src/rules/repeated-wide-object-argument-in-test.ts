/** @fileoverview repeated-wide-object-argument-in-test — give repeated wide test input objects a checked fixture. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { runtimeNamedImport, vitestFixtureTestName } from "../utils/test-mock-provenance.js";

const NAME = "repeated-wide-object-argument-in-test";

function vitestFunction(source: SourceCode, call: ESTree.CallExpression): boolean {
  let runner = unwrapExpression(call.callee);
  while (runner.type === "MemberExpression" || runner.type === "CallExpression") {
    runner = unwrapExpression(runner.type === "MemberExpression" ? runner.object : runner.callee);
  }
  if (runner.type !== "Identifier") return false;
  const imported = runtimeNamedImport(source, runner);
  return imported?.module === "vitest" && (imported.name === "it" || imported.name === "test") ||
    vitestFixtureTestName(source, runner) !== null;
}

function testCase(source: SourceCode, node: Node): ESTree.CallExpression | null {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "FunctionDeclaration") return null;
    if (parent.type !== "FunctionExpression" && parent.type !== "ArrowFunctionExpression") continue;
    const owner = directArgumentCall(parent);
    return owner !== null && vitestFunction(source, owner) ? owner : null;
  }
  return null;
}

function objectKeys(object: ESTree.ObjectExpression): readonly string[] {
  const keys = new Set<string>();
  for (const property of object.properties) {
    if (property.type !== "Property" || property.computed || property.method || property.kind !== "init") return [];
    const name = getPropertyName(property);
    if (name === null || keys.has(name)) return [];
    keys.add(name);
  }
  return [...keys].sort();
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Use a typed fixture for wide object arguments repeated across Vitest cases.", url: docsUrl(NAME) },
    schema: [],
    messages: { repeatedArgument: "Sibling cases repeat this wide input shape. Use a typed fixture with shared defaults and explicit case-specific fields." },
  },
  createOnce(context) {
    const cases = new Map<string, Map<ESTree.CallExpression, ESTree.ObjectExpression>>();
    return {
      before() {
        cases.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (node.callee.type !== "Identifier" || !node.arguments.some(argument => argument.type === "ObjectExpression")) return;
        const source = context.sourceCode;
        const binding = findVariable(source.getScope(node.callee), node.callee.name);
        const definition = binding?.defs[0];
        if (binding?.defs.length !== 1 || definition === undefined ||
            binding.references.some(reference => reference.isWrite() && !reference.init)) return;
        const test = testCase(source, node);
        if (test === null) return;
        for (const [position, argument] of node.arguments.entries()) {
          if (argument.type !== "ObjectExpression") continue;
          const keys = objectKeys(argument);
          if (keys.length < 7) continue;
          const key = JSON.stringify([definition.node.range[0], position, keys]);
          const hits = cases.get(key) ?? new Map<ESTree.CallExpression, ESTree.ObjectExpression>();
          if (!hits.has(test)) hits.set(test, argument);
          cases.set(key, hits);
        }
      },
      "Program:exit"(): void {
        for (const hits of cases.values()) {
          if (hits.size < 3) continue;
          const node = hits.values().next().value;
          if (node !== undefined) context.report({ node, messageId: "repeatedArgument" });
        }
      },
    };
  },
});
