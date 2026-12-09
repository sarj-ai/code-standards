/** @fileoverview require-schema-for-server-action-input — validate a Server Action argument before destructuring it. */

import { defineRule, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

import { hasDirective } from "./_import-binding.js";
import { inputFunctionExports } from "./_input-function-exports.js";

const NAME = "require-schema-for-server-action-input";

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Validate a public Server Action argument with Zod before destructuring it.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      destructuredActionInput: "This Server Action destructures its argument before runtime validation. Accept the argument whole, parse it with a module-level Zod schema, and destructure the parsed value in the function body.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text) ||
          !hasDirective(context.sourceCode.ast, "use server")) return false;
        return undefined;
      },
      Program() {
        const actions = new Set(inputFunctionExports(context.sourceCode).map(({ fn }) => fn));
        for (const action of actions) {
          if (!action.async) continue;
          for (const parameter of action.params) {
            if (!destructuresArgument(parameter)) continue;
            context.report({ node: parameter, messageId: "destructuredActionInput" });
          }
        }
      },
    };
  },
});

function destructuresArgument(parameter: Node): boolean {
  const target = parameter.type === "AssignmentPattern" ? parameter.left :
    parameter.type === "RestElement" ? parameter.argument : parameter;
  return target.type === "ObjectPattern" || target.type === "ArrayPattern";
}
