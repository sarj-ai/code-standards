/** @fileoverview no-test-method-grafting — preserve the contract of a test collaborator's proven method. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-test-method-grafting";

function localValue(source: SourceCode, expression: Node): Node {
  const node = unwrapExpression(expression);
  if (node.type === "Identifier") {
    const binding = stableConstInitializer(source, node);
    if (binding !== null) return localValue(source, binding.value);
  }
  return node;
}

function literalMethod(source: SourceCode, object: ESTree.ObjectExpression, name: string): boolean {
  if (object.properties.some(property => property.type === "SpreadElement" || getPropertyName(property) === null)) return false;
  const property = object.properties.findLast(item => item.type === "Property" && getPropertyName(item) === name);
  if (property?.type !== "Property" || property.kind !== "init") return false;
  if (property.method) return true;
  const value = unwrapExpression(property.value);
  return value.type === "CallExpression" && testVitestMockMethod(source, value) === "fn";
}

function constructedMethod(source: SourceCode, object: ESTree.NewExpression, name: string): boolean {
  const constructor = unwrapExpression(object.callee);
  if (constructor.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(constructor), constructor.name);
  const type = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || type?.type !== "ClassDeclaration") return false;
  return type.body.body.some(member => member.type === "MethodDefinition" && member.kind === "method" &&
    !member.static && member.key.type !== "PrivateIdentifier" && getPropertyName(member) === name);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Inject a typed fake or configure the existing mock instead of replacing a test collaborator method.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      graftedMethod: "Replacing this method discards its existing collaborator contract. Inject a fake or configure the method's existing mock.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        const left = unwrapExpression(node.left);
        if (node.operator !== "=" || left.type !== "MemberExpression") return;
        const name = getPropertyName(left);
        const replacement = unwrapExpression(node.right);
        const source = context.sourceCode;
        if (name === null || (replacement.type !== "ArrowFunctionExpression" && replacement.type !== "FunctionExpression" &&
            !(replacement.type === "CallExpression" && testVitestMockMethod(source, replacement) === "fn"))) return;
        const receiver = localValue(source, left.object);
        if (receiver.type === "ObjectExpression" && literalMethod(source, receiver, name) ||
            receiver.type === "NewExpression" && constructedMethod(source, receiver, name)) {
          context.report({ node: left, messageId: "graftedMethod" });
        }
      },
    };
  },
});
