/**
 * @fileoverview no-use-client-in-page-or-layout — Next.js App Router page and layout entrypoints must stay Server Components.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";

const NAME = "no-use-client-in-page-or-layout";
const PAGE_OR_LAYOUT_RE = /(?:^|\/)app\/(?:.*\/)?(?:page|layout|not-found|default)\.[cm]?[jt]sx?$/u;

function findUseClientDirective(program: ESTree.Program): ESTree.ExpressionStatement | null {
  for (const statement of program.body) {
    if (statement.type !== "ExpressionStatement" || statement.directive == null) return null;
    if (statement.directive === "use client") return statement;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Do not mark Next.js App Router page or layout files with use client.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noUseClientInPageOrLayout:
        "Next.js App Router page and layout files must remain Server Components. Remove 'use client' and move interactive UI into a child Client Component.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return PAGE_OR_LAYOUT_RE.test(scopedFilename(file));
      },
      Program(node) {
        const directive = findUseClientDirective(node);
        if (directive !== null) {
          context.report({ node: directive, messageId: "noUseClientInPageOrLayout" });
        }
      },
    };
  },
});
