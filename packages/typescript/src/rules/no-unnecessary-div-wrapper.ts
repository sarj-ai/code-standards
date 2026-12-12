/**
 * @fileoverview no-unnecessary-div-wrapper — report bare unstyled `<div>` elements wrapping a single JSX element.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "no-unnecessary-div-wrapper";

function meaningfulChildren(children: readonly ESTree.JSXChild[]): readonly ESTree.JSXChild[] {
  return children.filter((child) => {
    if (child.type === "JSXText") return child.value.trim().length > 0;
    return !(child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression");
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Avoid bare unstyled div wrappers around a single JSX element.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unnecessaryDiv:
        "This bare `<div>` has no attributes and wraps a single JSX element. Remove the redundant wrapper node or add the layout/semantic attributes it requires.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      JSXElement(node: ESTree.JSXElement) {
        const { openingElement } = node;
        if (
          openingElement.selfClosing ||
          openingElement.attributes.length > 0 ||
          openingElement.name.type !== "JSXIdentifier" ||
          openingElement.name.name !== "div"
        ) {
          return;
        }
        const children = meaningfulChildren(node.children);
        if (children.length === 1 && children[0]?.type === "JSXElement") {
          context.report({ node: openingElement, messageId: "unnecessaryDiv" });
        }
      },
    };
  },
});
