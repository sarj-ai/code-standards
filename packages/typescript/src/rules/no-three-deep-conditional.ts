/** @fileoverview no-three-deep-conditional — Warn when deeply nested ternaries separate a view from the condition that selects it. */

import { defineRule, type ESTree, type Node } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";

const NAME = "no-three-deep-conditional";

// Count only direct result branches. A test, prop or child starts its own decision.
function choosesViews(root: ESTree.ConditionalExpression): boolean {
  const pending = [{ choice: root, depth: 1 }];
  let views = 0;
  let deep = false;
  for (const { choice, depth } of pending) {
    if (depth >= 3) deep = true;
    for (const branch of [choice.consequent, choice.alternate]) {
      const result = unwrapExpression(branch);
      if (result.type === "ConditionalExpression") pending.push({ choice: result, depth: depth + 1 });
      else if (hasContent(result)) views++;
    }
    if (deep && views >= 2) return true;
  }
  return false;
}

function hasContent(node: Node): boolean {
  if (node.type !== "JSXElement" && node.type !== "JSXFragment") return false;
  return node.children.some((child) => {
    if (child.type === "JSXText") return child.value.trim() !== "";
    return child.type !== "JSXExpressionContainer" || child.expression.type !== "JSXEmptyExpression";
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Use early returns when three nested ternaries choose between blocks of JSX.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noThreeDeepConditional: "These ternaries nest at least three levels deep. Use early returns to keep each view beside its condition and preserve the order of the checks.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return text.includes("?") && text.includes("<") && !isGeneratedFile(context, text) &&
          !isTestFile(context, ["fixtureTree"]) && !isStoryFile(context, ["storyTree"]) &&
          !scopedFilename(context).includes("/docs/");
      },
      ConditionalExpression(node: ESTree.ConditionalExpression) {
        const outer = outerExpression(node);
        const parent = parentOf(outer);
        if (parent?.type === "ConditionalExpression" && parent.test !== outer) return;
        if (choosesViews(node)) context.report({ node: node.test, messageId: "noThreeDeepConditional" });
      },
    };
  },
});
