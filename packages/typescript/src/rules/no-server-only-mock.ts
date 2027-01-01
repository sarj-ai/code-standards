/**
 * @fileoverview no-server-only-mock — report a test file that replaces the marker package `server-only` with an empty module.
 *
 * One alias in the Vitest configuration does the same for every test file.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isVitestTestFile } from "../utils/paths.js";
import { staticString } from "../utils/static-string.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-server-only-mock";
const MOCK_METHODS: ReadonlySet<string> = new Set(["doMock", "mock"]);

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Map `server-only` to its empty module in the Vitest config instead of mocking it in each test file.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noServerOnlyMock: "Map `server-only` to its `empty.js` once, in `resolve.alias` of the Vitest config, and delete this mock.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!isVitestTestFile(context.filename) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const [target, factory] = node.arguments;
        if (target === undefined) return;
        const argument = unwrapExpression(target);
        if (staticString(argument.type === "ImportExpression" ? argument.source : argument) !== "server-only" ||
          !MOCK_METHODS.has(testVitestMockMethod(context.sourceCode, node) ?? "") ||
          factory !== undefined && !returnsEmptyObject(context.sourceCode, factory)) return;
        context.report({ node, messageId: "noServerOnlyMock" });
      },
    };
  },
});

/** A factory that only returns `{}`, also inside `vi.fn`; any other one may test the marker itself. */
function returnsEmptyObject(source: SourceCode, factory: Node): boolean {
  const node = unwrapExpression(factory);
  if (node.type === "CallExpression") {
    const [implementation] = node.arguments;
    return implementation !== undefined && testVitestMockMethod(source, node) === "fn" && returnsEmptyObject(source, implementation);
  }
  if (node.type !== "ArrowFunctionExpression" && node.type !== "FunctionExpression" || node.body === null) return false;
  const [statement] = node.body.type === "BlockStatement" ? node.body.body : [];
  const result = statement?.type === "ReturnStatement" ? statement.argument : node.body;
  const value = result === null ? null : unwrapExpression(result);
  return value?.type === "ObjectExpression" && value.properties.length === 0;
}
