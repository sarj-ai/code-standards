/**
 * @fileoverview no-marker-module-mock — report a test file that mocks the marker package `server-only` or `client-only`.
 *
 * One alias in the Vitest configuration replaces the same mock in every test file.
 */

import { basename } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { staticString } from "../utils/static-string.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "no-marker-module-mock";
const MARKER_MODULES: ReadonlySet<string> = new Set(["client-only", "server-only"]);
const MOCK_METHODS: ReadonlySet<string> = new Set(["doMock", "mock"]);

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Map `server-only` and `client-only` to an empty module in the Vitest config instead of mocking them in each test file.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noMarkerModuleMock: "Map `{{module}}` to its empty module once, in `resolve.alias` of the Vitest config, and delete this mock.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        // Only the file name counts: a setup file in a `tests/` folder may hold the one shared mock.
        if (!isTestFile(basename(context.filename)) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const [target] = node.arguments;
        if (target === undefined) return;
        const argument = unwrapExpression(target);
        const module = staticString(argument.type === "ImportExpression" ? argument.source : argument);
        if (module === null || !MARKER_MODULES.has(module) ||
          !MOCK_METHODS.has(testVitestMockMethod(context.sourceCode, node) ?? "")) return;
        context.report({ node, messageId: "noMarkerModuleMock", data: { module } });
      },
    };
  },
});
