/** @fileoverview no-success-status-for-caught-failure — a handler whose work threw answers with an error status, not as a success. */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { hasBodyOnlyCaller, isFailureSentAsSuccess } from "./_success-status-answer.js";

const NAME = "no-success-status-for-caught-failure";

function throws(node: Node, visitorKeys: SourceCode["visitorKeys"]): boolean {
  return node.type === "ThrowStatement" || !isFunction(node) && forEachAstChild(node, visitorKeys, (child) => throws(child, visitorKeys));
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Answer with an error status when the work of a request throws.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      successStatus:
        "This `catch` answers that the request failed, but its status is a success, 200 by default, so `response.ok`, logs and alerts miss the failure. Pass 500 or 503 when the server's work failed, and 400 when the request could not be read.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return text.includes("catch") && text.includes(".json(") && !hasBodyOnlyCaller(file) && !isTestFile(file) && !isGeneratedFile(file, text);
      },
      ReturnStatement(node) {
        const answer = node.argument === null ? null : unwrapChain(node.argument);
        const block = parentOf(node);
        if (answer?.type !== "CallExpression" || block?.type !== "BlockStatement" || parentOf(block)?.type !== "CatchClause") return;
        const source = context.sourceCode;
        // A `throw` before the answer can pass on every unexpected error, so that only known refusals get here.
        if (!isFailureSentAsSuccess(answer, source) || throws(block, source.visitorKeys)) return;
        context.report({ node: answer, messageId: "successStatus" });
      },
    };
  },
});
