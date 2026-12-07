/**
 * @fileoverview prefer-monotonic-for-elapsed-time — Measure elapsed time with a monotonic clock rather than wall-clock timestamps.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { nativeRuntimeUnchanged } from "../utils/native-runtime-unchanged.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { importedTestMockNamespace, runtimeNamedImport } from "../utils/test-mock-provenance.js";

const NAME = "prefer-monotonic-for-elapsed-time";

function wallClock(input: Node, source: SourceCode): boolean {
  const node = unwrapExpression(input);
  if (node.type !== "CallExpression" || node.optional || node.arguments.length !== 0) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "now") return false;
  const owner = unwrapExpression(callee.object);
  return owner.type === "Identifier" && owner.name === "Date" &&
    !findVariable(source.getScope(owner), owner.name)?.defs.length;
}

function isVitestTestCallback(node: Node, source: SourceCode): boolean {
  for (let owner = parentOf(node); owner !== null; owner = parentOf(owner)) {
    if (owner.type === "FunctionDeclaration") return false;
    if (owner.type !== "ArrowFunctionExpression" && owner.type !== "FunctionExpression") continue;
    const call = directArgumentCall(owner);
    if (call === null) return false;
    const callee = unwrapExpression(call.callee);
    if (callee.type !== "Identifier") return false;
    const imported = runtimeNamedImport(source, callee);
    if (imported !== null) return imported.module === "vitest" && (imported.name === "it" || imported.name === "test");
    const binding = findVariable(source.getScope(callee), callee.name);
    return (callee.name === "it" || callee.name === "test") && !binding?.defs.length &&
      !binding?.references.some(reference => reference.isWrite());
  }
  return false;
}

function fakesDate(options: Node | undefined): boolean {
  if (options === undefined) return true;
  const config = unwrapExpression(options);
  if (config.type !== "ObjectExpression") return false;
  const property = config.properties.findLast(item => {
    const name = getPropertyName(item);
    return name === null || name === "toFake";
  });
  if (property === undefined) return true;
  if (property.type !== "Property" || property.kind !== "init" || getPropertyName(property) !== "toFake") return false;
  const clocks = unwrapExpression(property.value);
  return clocks.type === "ArrayExpression" && clocks.elements.some(element => staticString(element) === "Date");
}

function fileFakesDate(source: SourceCode): boolean {
  return source.ast.body.some(statement => statement.type === "ImportDeclaration" && statement.source.value === "vitest" &&
    source.getDeclaredVariables(statement).some(binding => binding.references.some(({ identifier }) => {
      const receiver = outerExpression(identifier);
      const member = parentOf(receiver);
      if (member?.type !== "MemberExpression" || member.object !== receiver || member.optional ||
        getPropertyName(member) !== "useFakeTimers") return false;
      const callee = outerExpression(member);
      const call = parentOf(callee);
      return call?.type === "CallExpression" && call.callee === callee && !call.optional &&
        importedTestMockNamespace(source, identifier) === "vitest" && fakesDate(call.arguments[0]);
    })));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: 'Measure elapsed time with a monotonic clock rather than wall-clock timestamps.', url: docsUrl(NAME) },
    schema: [],
    messages: { preferMonotonicForElapsedTime: 'Measure elapsed time with a monotonic clock rather than wall-clock timestamps.' },
  },
  createOnce(context) {
    let usesFakeDate: boolean | undefined;
    return {
      before() {
        usesFakeDate = undefined;
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        const declaration = parentOf(node);
        if (node.id.type !== "Identifier" || node.init === null || declaration?.type !== "VariableDeclaration" ||
          declaration.kind !== "const" || parentOf(declaration)?.type === "ExportNamedDeclaration" ||
          !wallClock(node.init, context.sourceCode)) return;
        const binding = findVariable(context.sourceCode.getScope(node.id), node.id.name);
        if (binding === null || binding.defs.length !== 1 || !stableValueBinding(binding)) return;
        const reads = binding.references.filter(reference => reference.isRead() && !typeOnlyReference(reference));
        if (reads.length === 0 || !reads.every(reference => {
          const value = outerExpression(reference.identifier);
          const parent = parentOf(value);
          return parent?.type === "BinaryExpression" && parent.operator === "-" && parent.right === value &&
            wallClock(parent.left, context.sourceCode);
        }) || !nativeRuntimeUnchanged(context.sourceCode, "Date") ||
          isVitestTestCallback(node, context.sourceCode) && (usesFakeDate ??= fileFakesDate(context.sourceCode))) return;
        context.report({ node: node.init, messageId: "preferMonotonicForElapsedTime" });
      },
    };
  },
});
