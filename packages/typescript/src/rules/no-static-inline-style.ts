/**
 * @fileoverview no-static-inline-style — disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { staticPropertyKey } from "../utils/tailwind.js";

const NAME = "no-static-inline-style";

function isStaticStyleValue(node: Node): boolean {
  switch (node.type) {
    case "Literal":
      return typeof node.value === "string" || typeof node.value === "number";
    case "TemplateLiteral":
      return node.expressions.length === 0;
    case "UnaryExpression":
      return (
        (node.operator === "-" || node.operator === "+") &&
        node.argument.type === "Literal" &&
        typeof node.argument.value === "number"
      );
    case "TSAsExpression":
    case "TSSatisfiesExpression":
      return isStaticStyleValue(node.expression);
    default:
      return false;
  }
}

function unwrapStyleObject(node: ESTree.JSXAttribute): ESTree.ObjectExpression | null {
  if (node.value?.type !== "JSXExpressionContainer") return null;
  let expression: Node = node.value.expression;
  while (expression.type === "TSAsExpression" || expression.type === "TSSatisfiesExpression") {
    expression = expression.expression;
  }
  return expression.type === "ObjectExpression" ? expression : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      staticInlineStyle:
        "Avoid static inline `style` object; use Tailwind utilities or CSS classes instead. Inline styles are reserved for CSS custom properties and runtime-computed geometry.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='style']"(node: ESTree.JSXAttribute): void {
        const styleObject = unwrapStyleObject(node);
        if (styleObject === null || styleObject.properties.length === 0) return;

        let checkedProperties = 0;
        for (const entry of styleObject.properties) {
          if (entry.type !== "Property") return;
          const key = staticPropertyKey(entry.key, entry.computed);
          if (key === null) return;
          if (key.startsWith("--")) continue;
          checkedProperties += 1;
          if (!isStaticStyleValue(entry.value)) return;
        }
        if (checkedProperties > 0) {
          context.report({ node, messageId: "staticInlineStyle" });
        }
      },
    };
  },
});
