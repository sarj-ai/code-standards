/** @fileoverview fakes-in-shared-location — share fake SDK error contracts used by module mocks. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "fakes-in-shared-location";
const FAKE_NAME = /^(?:Fake|InMemory|Mock|Recording|Scripted|Stub)[A-Z]/u;
const SHARED_SUPPORT = /(?:^|[\\/])(?:__mocks__|doubles|fakes|fixtures|helpers|mocks|stubs|support|test[-_]support|test[-_]utils|testing)(?:[\\/]|$)/u;

function isInsideMockFactory(source: SourceCode, node: Node): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type !== "ArrowFunctionExpression" && parent.type !== "FunctionExpression") continue;
    const call = directArgumentCall(parent);
    if (call === null) continue;
    const method = testVitestMockMethod(source, call);
    if (method === "mock" || method === "doMock") return true;
  }
  return false;
}

function localFakeError(source: SourceCode, node: Node): ESTree.Class | null {
  const expression = unwrapExpression(node);
  if (expression.type !== "Identifier" || !FAKE_NAME.test(expression.name)) return null;
  const binding = findVariable(source.getScope(expression), expression.name);
  const declaration = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || declaration?.type !== "ClassDeclaration" || parentOf(declaration)?.type !== "Program") return null;
  const base = declaration.superClass;
  return base?.type === "Identifier" && base.name === "Error" &&
    (findVariable(source.getScope(base), base.name)?.defs.length ?? 0) === 0 ? declaration : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Keep fake SDK error classes used by module mocks in shared test support.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      sharedFake: "Move this fake error and its module-mock classifier to shared test support so the error contract has one owner.",
    },
  },
  createOnce(context) {
    const reported = new Set<ESTree.Class>();
    return {
      before() {
        reported.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) || SHARED_SUPPORT.test(scopedFilename(file))) return false;
        return undefined;
      },
      BinaryExpression(node: ESTree.BinaryExpression): void {
        if (node.operator !== "instanceof") return;
        const source = context.sourceCode;
        const declaration = localFakeError(source, node.right);
        if (declaration === null || reported.has(declaration) || !isInsideMockFactory(source, node)) return;
        reported.add(declaration);
        context.report({ node: declaration.id ?? declaration, messageId: "sharedFake" });
      },
    };
  },
});
