/**
 * @fileoverview no-frontend-comments — express frontend behavior through executable code.
 *
 * Port of the 18.x `no-frontend-comments` rule. File gates move to
 * `before()`; JSX ranges are reset per file.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-frontend-comments.test.ts
 */

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile } from "../utils/paths.js";
import { emptyCommentFix } from "./_empty-comment-fix.js";
import { isDirectiveOrLegalComment, legalNoticeComments, ownsTestComments } from "./no-test-comments.js";

interface Options { readonly allFiles?: boolean }

type SourceRange = readonly [number, number];

const ADDITIONAL_DIRECTIVE = /^(?:[#@]\s*source(?:Mapping)?URL\s*=|@(?:format|prettier)\b|oxfmt-ignore\b|(?:globals?|exported)\s)/u;
const DEPRECATED_TAG = /^\s*\*?\s*@deprecated\b/mu;

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Express behavior through code instead of prose comments.",
      url: docsUrl("no-frontend-comments"),
    },
    schema: [{ type: "object", properties: { allFiles: { description: "Check comments without requiring frontend framework ownership.", type: "boolean" } }, additionalProperties: false }],
    messages: { noFrontendComments: "Frontend comments are prohibited; express the behavior in names, types or code and review any directive or legal contract before removing it." },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    /** Outermost JSX ranges in source order; nested JSX lies inside the last one. */
    let jsxRanges: SourceRange[] = [];
    function captureJSX(node: ESTree.JSXElement | ESTree.JSXFragment): void {
      const previous = jsxRanges.at(-1);
      if (previous === undefined || node.range[0] >= previous[1]) jsxRanges.push(node.range);
    }
    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd, sourceCode };
        if (isGeneratedFile(file, sourceCode.text) || ownsTestComments(file)) return false;
        jsxRanges = [];
        return undefined;
      },
      JSXElement: captureJSX,
      JSXFragment: captureJSX,
      "Program:exit"(): void {
        const comments = sourceCode.getAllComments();
        const [options] = context.options as unknown as readonly [Options?];
        if (comments.length === 0) return;
        const frontend = isFrontendSource(context);
        if (!frontend && options?.allFiles !== true) return;
        const legal = frontend ? null : legalNoticeComments(comments);
        let jsxIndex = 0;
        for (const [index, comment] of comments.entries()) {
          if (legal !== null && (
            comment.type === "Shebang" || ADDITIONAL_DIRECTIVE.test(comment.value.trim().replace(/^\*\s*/u, "")) ||
            (comment.type === "Block" && comment.value.startsWith("*") && DEPRECATED_TAG.test(comment.value)) ||
            isDirectiveOrLegalComment(comment, sourceCode.text, legal)
          )) continue;
          const [start, end] = comment.range;
          let jsx = jsxRanges[jsxIndex];
          while (jsx !== undefined && jsx[1] <= start) { jsxIndex += 1; jsx = jsxRanges[jsxIndex]; }
          const fix = jsx !== undefined && start < jsx[1] && end > jsx[0]
            ? null
            : emptyCommentFix(sourceCode.text, comment, comments[index - 1], comments[index + 1]);
          context.report({
            node: comment,
            messageId: "noFrontendComments",
            fix: () => fix,
          });
        }
      },
    };
  },
});
