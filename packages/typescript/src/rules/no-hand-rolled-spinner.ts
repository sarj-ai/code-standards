/**
 * @fileoverview no-hand-rolled-spinner — keep loading spinners in the design system.
 *
 * Port of the 18.x `no-hand-rolled-spinner` rule. The rule is untyped, so
 * the port covers all of it.
 */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { tailwindBase, tailwindVariantPrefix } from "../utils/tailwind.js";

const NAME = "no-hand-rolled-spinner";

const DESIGN_SYSTEM_PATH = /(?:^|[/\\])components[/\\]ui[/\\]/u;
const DIRECTIONAL_BORDER = /^border-([trblsexy])-(.+)$/u;
const CSS_LENGTH =
  /^-?(?:\d+(?:\.\d+)?|\.\d+)(?:cap|ch|cm|dvh|dvw|em|ex|ic|in|lh|lvh|lvw|mm|pc|pt|px|q|rcap|rch|rem|rex|ric|rlh|svh|svw|vb|vh|vi|vmax|vmin|vw|%)$/u;
const ARBITRARY_LENGTH_FUNCTION = /^(?:calc|clamp|max|min)\(.+\)$/u;

function isBorderWidthValue(value: string): boolean {
  if (/^\d+$/u.test(value)) return true;
  if (value.startsWith("[") && value.endsWith("]")) {
    const arbitrary = value.slice(1, -1);
    const length = arbitrary.startsWith("length:")
      ? arbitrary.slice("length:".length)
      : arbitrary;
    return (
      CSS_LENGTH.test(length) ||
      ARBITRARY_LENGTH_FUNCTION.test(length) ||
      (arbitrary.startsWith("length:") && /^var\(.+\)$/u.test(length))
    );
  }
  return (
    value.startsWith("(length:") &&
    value.endsWith(")") &&
    value.length > "(length:)".length
  );
}

function isBorderWidth(token: string): boolean {
  return token === "border" ||
    (token.startsWith("border-") &&
      isBorderWidthValue(token.slice("border-".length)));
}

function isContrastingEdge(token: string): boolean {
  const match = DIRECTIONAL_BORDER.exec(token);
  return match?.[2] !== undefined && !isBorderWidthValue(match[2]);
}

interface TailwindClass {
  readonly base: string;
  readonly variant: string;
}

function hasSpinnerInVariant(classes: readonly TailwindClass[], variant: string): boolean {
  const effective = classes
    .filter((entry) => entry.variant === "" || entry.variant === variant)
    .map((entry) => entry.base);
  return effective.includes("animate-spin") &&
    effective.includes("rounded-full") &&
    effective.some(isBorderWidth) &&
    effective.some(isContrastingEdge);
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Disallow hand-built loading spinners, including border rings and spinning icons, outside the design-system implementation.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      handRolledSpinner:
        "Use the design-system Spinner component instead of rebuilding a border-ring spinner with utility classes.",
      spinningElement:
        "Use the design-system Spinner component instead of spinning an icon or element with `animate-spin`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          DESIGN_SYSTEM_PATH.test(context.filename) ||
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text)
        ) return false;
        return undefined;
      },
      JSXOpeningElement(node) {
        const { name } = node;
        if (name.type === "JSXIdentifier" && name.name === "Spinner" ||
          name.type === "JSXMemberExpression" && name.property.name === "Spinner") return;
        const classes = unconditionalClasses(jsxClassName(node)).map((token) => ({
          base: tailwindBase(token),
          variant: tailwindVariantPrefix(token),
        }));
        if (!classes.some(({ base }) => base === "animate-spin")) return;
        if (name.type === "JSXIdentifier" && (name.name === "div" || name.name === "span")) {
          const variants = new Set(classes.map(({ variant }) => variant));
          if ([...variants].some((variant) => hasSpinnerInVariant(classes, variant))) {
            context.report({ node, messageId: "handRolledSpinner" });
            return;
          }
        }
        if (classes.some(({ base, variant }) => base === "animate-spin" && (variant === "" || variant === "motion-safe:"))) {
          context.report({ node, messageId: "spinningElement" });
        }
      },
    };
  },
});
