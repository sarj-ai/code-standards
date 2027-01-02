/**
 * @fileoverview no-obsolete-svg-focusable — Disallow the obsolete Internet Explorer `focusable` attribute on SVG elements.
 */

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "no-obsolete-svg-focusable";
const REMOVABLE_VALUES: ReadonlySet<string> = new Set(["false", "auto"]);

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Disallow the obsolete Internet Explorer `focusable` attribute on SVG elements.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      obsoleteFocusable:
        "Remove the obsolete IE-only `focusable` attribute on `<svg>`; modern browsers ignore it and do not focus `<svg>` by default.",
      replaceFocusableTrue:
        "The `focusable` attribute on `<svg>` is obsolete and ignored by modern browsers; use `tabIndex` to control keyboard focus instead.",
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
      JSXOpeningElement(node: ESTree.JSXOpeningElement): void {
        if (!isSvgElementName(node.name)) return;
        for (const attribute of node.attributes) {
          if (
            attribute.type !== "JSXAttribute" ||
            attribute.name.type !== "JSXIdentifier" ||
            attribute.name.name !== "focusable"
          ) {
            continue;
          }
          if (isRemovableFocusableValue(attribute.value)) {
            const removeSpan = attributeRemovalSpan(attribute, context.sourceCode);
            context.report({
              node: attribute,
              messageId: "obsoleteFocusable",
              fix: (fixer) => fixer.removeRange([removeSpan.start, removeSpan.end]),
            });
          } else {
            context.report({
              node: attribute,
              messageId: "replaceFocusableTrue",
            });
          }
        }
      },
    };
  },
});

function isSvgElementName(name: ESTree.JSXOpeningElement["name"]): boolean {
  if (name.type === "JSXIdentifier") return name.name === "svg";
  return (
    name.type === "JSXMemberExpression" &&
    name.object.type === "JSXIdentifier" &&
    (name.object.name === "motion" || name.object.name === "m") &&
    name.property.type === "JSXIdentifier" &&
    name.property.name === "svg"
  );
}

function isRemovableFocusableValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value === null) return false;
  if (value.type === "Literal") {
    return typeof value.value === "string" && REMOVABLE_VALUES.has(value.value.toLowerCase());
  }
  if (value.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return false;
  }
  const inner = unwrapExpression(value.expression);
  if (inner.type === "Literal") {
    if (inner.value === false) return true;
    return typeof inner.value === "string" && REMOVABLE_VALUES.has(inner.value.toLowerCase());
  }
  if (inner.type === "TemplateLiteral" && inner.expressions.length === 0) {
    const cooked = inner.quasis[0]?.value.cooked;
    return typeof cooked === "string" && REMOVABLE_VALUES.has(cooked.toLowerCase());
  }
  return false;
}

function attributeRemovalSpan(
  attribute: ESTree.JSXAttribute,
  sourceCode: SourceCode,
): { readonly start: number; readonly end: number } {
  const [start, end] = attribute.range;
  const text = sourceCode.text;
  let expandedStart = start;
  while (expandedStart > 0 && (text[expandedStart - 1] === " " || text[expandedStart - 1] === "\t")) {
    expandedStart -= 1;
  }
  if (expandedStart > 0 && text[expandedStart - 1] === "\n") {
    return { start: expandedStart - 1, end };
  }
  return { start: expandedStart, end };
}
