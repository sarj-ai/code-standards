/**
 * @fileoverview no-unnecessary-div-wrapper — report bare unstyled `<div>` elements wrapping a single JSX element.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "no-unnecessary-div-wrapper";
const EMPTY_CLASS_COMPOSITOR_NAMES: ReadonlySet<string> = new Set([
  "cn",
  "clsx",
  "cx",
  "twMerge",
  "classnames",
  "classNames",
]);

function hasOnlyNoOpAttributes(
  attributes: readonly (ESTree.JSXAttribute | ESTree.JSXSpreadAttribute)[],
): boolean {
  for (const attr of attributes) {
    if (attr.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier") return false;
    if (attr.name.name === "className") {
      if (!isEmptyClassNameValue(attr.value)) return false;
    } else if (attr.name.name === "style") {
      if (!isEmptyStyleValue(attr.value)) return false;
    } else {
      return false;
    }
  }
  return true;
}

function isEmptyClassNameValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value === null) return false;
  if (value.type === "Literal") {
    return typeof value.value === "string" && value.value.trim().length === 0;
  }
  if (value.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return false;
  }
  return isEmptyStringOrUndefined(value.expression);
}

function isEmptyStringOrUndefined(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier") return expr.name === "undefined";
  if (expr.type === "Literal") {
    return (
      expr.value === null ||
      expr.value === false ||
      (typeof expr.value === "string" && expr.value.trim().length === 0)
    );
  }
  if (expr.type === "TemplateLiteral" && expr.expressions.length === 0) {
    return (expr.quasis[0]?.value.cooked ?? "").trim().length === 0;
  }
  if (expr.type === "CallExpression") {
    const callee = unwrapExpression(expr.callee);
    return (
      callee.type === "Identifier" &&
      EMPTY_CLASS_COMPOSITOR_NAMES.has(callee.name) &&
      expr.arguments.every((arg) => arg.type !== "SpreadElement" && isEmptyStringOrUndefined(arg))
    );
  }
  return false;
}

function isEmptyStyleValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value?.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return false;
  }
  const expr = unwrapExpression(value.expression);
  if (expr.type === "ObjectExpression") return expr.properties.length === 0;
  if (expr.type === "Literal") return expr.value === null || expr.value === false;
  return expr.type === "Identifier" && expr.name === "undefined";
}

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
          openingElement.name.type !== "JSXIdentifier" ||
          openingElement.name.name !== "div" ||
          !hasOnlyNoOpAttributes(openingElement.attributes)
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
