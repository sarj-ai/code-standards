/**
 * @fileoverview no-prohibited-aria-label — Disallow `aria-label` and `aria-labelledby` on generic HTML elements without a nameable ARIA role.
 */

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { intrinsicTag } from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "no-prohibited-aria-label";

// HTML elements whose implicit ARIA role (generic, paragraph, code, emphasis, strong,
// deletion, insertion, subscript, superscript, caption, mark, time) prohibits author naming
// per WAI-ARIA 1.2 and HTML-AAM unless given an explicit nameable role.
const PROHIBITED_TAGS: ReadonlySet<string> = new Set([
  "abbr",
  "b",
  "bdi",
  "bdo",
  "br",
  "caption",
  "cite",
  "code",
  "data",
  "del",
  "div",
  "em",
  "hgroup",
  "i",
  "ins",
  "kbd",
  "mark",
  "p",
  "pre",
  "q",
  "s",
  "samp",
  "small",
  "span",
  "strong",
  "sub",
  "sup",
  "time",
  "u",
  "var",
  "wbr",
]);

const NAMING_ATTRIBUTES: ReadonlySet<string> = new Set(["aria-label", "aria-labelledby"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow aria-label and aria-labelledby on generic HTML elements without a nameable ARIA role.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      prohibitedAriaLabel:
        "`{{attribute}}` is prohibited on `<{{tag}}>` without a nameable ARIA role; use a semantic HTML element (such as `<output>` or `<section>`), add a nameable `role` (such as `note`), or provide visually hidden text.",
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
        const tag = intrinsicTag(node);
        if (tag === null || !PROHIBITED_TAGS.has(tag)) return;

        const namingAttributes: ESTree.JSXAttribute[] = [];
        for (const attribute of node.attributes) {
          if (attribute.type === "JSXSpreadAttribute") return;
          if (attribute.name.type !== "JSXIdentifier") continue;
          const attrName = attribute.name.name;
          if (attrName === "role") return;
          if (NAMING_ATTRIBUTES.has(attrName) && hasNonEmptyValue(attribute.value)) {
            namingAttributes.push(attribute);
          }
        }

        for (const attribute of namingAttributes) {
          if (attribute.name.type !== "JSXIdentifier") continue;
          context.report({
            node: attribute,
            messageId: "prohibitedAriaLabel",
            data: {
              attribute: attribute.name.name,
              tag,
            },
          });
        }
      },
    };
  },
});

function hasNonEmptyValue(value: ESTree.JSXAttribute["value"]): boolean {
  if (value === null) return false;
  if (value.type === "Literal") {
    return typeof value.value === "string" && value.value.trim() !== "";
  }
  if (value.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return false;
  }
  const inner = unwrapExpression(value.expression);
  if (inner.type === "Literal") {
    if (inner.value === null || typeof inner.value === "boolean") return false;
    return String(inner.value).trim() !== "";
  }
  if (
    (inner.type === "Identifier" && inner.name === "undefined") ||
    (inner.type === "UnaryExpression" && inner.operator === "void")
  ) {
    return false;
  }
  if (inner.type === "TemplateLiteral" && inner.expressions.length === 0) {
    const cooked = inner.quasis[0]?.value.cooked;
    return typeof cooked === "string" && cooked.trim() !== "";
  }
  return true;
}
