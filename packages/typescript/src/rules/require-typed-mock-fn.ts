/** @fileoverview require-typed-mock-fn — keep stored or configured Vitest mocks tied to their function signatures. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "require-typed-mock-fn";
const CONFIGURATION = /^mock(?:ReturnValue|ResolvedValue|RejectedValue|Implementation)(?:Once)?$/u;
const FACTORIES: ReadonlySet<string> = new Set(["mock", "doMock", "hoisted"]);

function configuredMock(call: ESTree.CallExpression): boolean {
  const expression = outerExpression(call);
  const member = parentOf(expression);
  if (member?.type !== "MemberExpression" || member.object !== expression ||
      !CONFIGURATION.test(getPropertyName(member) ?? "")) return false;
  const invocation = parentOf(member);
  return invocation?.type === "CallExpression" && invocation.callee === member;
}

function factoryProperty(source: SourceCode, expression: Node): boolean {
  for (let enclosing = parentOf(expression); enclosing !== null; enclosing = parentOf(enclosing)) {
    if (
      enclosing.type === "TSSatisfiesExpression" || enclosing.type === "FunctionDeclaration" ||
      (enclosing.type === "VariableDeclarator" && enclosing.id.type === "Identifier" &&
        isPresent(enclosing.id.typeAnnotation))
    ) return false;
    if (enclosing.type !== "ArrowFunctionExpression" && enclosing.type !== "FunctionExpression") continue;
    if (isPresent(enclosing.returnType)) return false;
    const call = directArgumentCall(enclosing);
    return call !== null && FACTORIES.has(testVitestMockMethod(source, call) ?? "");
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Give stored or configured Vitest mocks an explicit function contract.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      mockSignature: "This Vitest mock has no function signature. Give vi.fn a type argument from the collaborator method or supply a typed implementation.",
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
        const source = context.sourceCode;
        if (node.arguments.length !== 0 || isPresent(node.typeArguments) ||
            testVitestMockMethod(source, node) !== "fn") return;
        const parent = parentOf(node);
        const untypedBinding = parent?.type === "VariableDeclarator" && parent.init === node &&
          parent.id.type === "Identifier" && !isPresent(parent.id.typeAnnotation);
        const untypedFactoryMember = parent?.type === "Property" && parent.value === node &&
          factoryProperty(source, parent);
        if (untypedBinding || configuredMock(node) || untypedFactoryMember) {
          context.report({ node, messageId: "mockSignature" });
        }
      },
    };
  },
});
