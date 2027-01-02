import type { CssNode } from "@eslint/css-tree";
import stylelint, { type Rule } from "stylelint";
import type { AnyNode, Declaration } from "postcss";

import { ABSOLUTE_LENGTH_UNITS, parseCssValue } from "./stylelint-line-height.js";

export const FIXED_FONT_SIZE_NAME = "@sarj/no-fixed-font-size";

/** Non-px positive absolute lengths on `font-size`; `px` is already enforced by `declaration-property-value-disallowed-list`. */
const POSITIVE_NON_PX_ABSOLUTE_LENGTH_RE =
  /^(?:[1-9]\d*(?:\.\d+)?|0?\.\d*[1-9]\d*)(pt|pc|in|cm|mm|q)$/iu;

export function createFixedFontSizeRule(docsUrl: string): Rule {
  const fixedFontSizeRule: Rule = (enabled) => (root, result) => {
    if (!stylelint.utils.validateOptions(result, FIXED_FONT_SIZE_NAME, { actual: enabled })) {
      return;
    }

    root.walkDecls((declaration) => {
      const prop = declaration.prop.trim().toLowerCase();
      if (prop.startsWith("--") || insidePageAtRule(declaration)) return;

      const fixedLength =
        prop === "font"
          ? fontShorthandFixedSize(declaration.value)
          : prop === "font-size"
            ? directNonPxFixedSize(declaration.value)
            : null;
      if (fixedLength === null) return;

      stylelint.utils.report({
        ruleName: FIXED_FONT_SIZE_NAME,
        result,
        node: declaration,
        word: fixedLength,
        message: `Use a relative font-size (such as rem or em) instead of fixed '${fixedLength}' so text scales with user font-size settings.`,
      });
    });
  };

  fixedFontSizeRule.ruleName = FIXED_FONT_SIZE_NAME;
  fixedFontSizeRule.messages = {
    fixed: "Use a relative font-size instead of a fixed absolute length.",
  };
  fixedFontSizeRule.meta = { url: docsUrl };
  return fixedFontSizeRule;
}

function directNonPxFixedSize(rawValue: string): string | null {
  const trimmed = rawValue.trim();
  return POSITIVE_NON_PX_ABSOLUTE_LENGTH_RE.test(trimmed) ? trimmed : null;
}

function fontShorthandFixedSize(rawValue: string): string | null {
  const parsed = parseCssValue(rawValue);
  if (parsed === null) return null;
  const parts: readonly CssNode[] = [...parsed.children].filter(
    (node) => node.type !== "WhiteSpace",
  );
  for (let index = 0; index < parts.length; index += 1) {
    const token = parts[index];
    const previous = index > 0 ? parts[index - 1] : undefined;
    if (previous?.type === "Operator" && previous.value === "/") continue;
    if (
      token?.type === "Dimension" &&
      ABSOLUTE_LENGTH_UNITS.has(token.unit.toLowerCase()) &&
      Number(token.value) > 0
    ) {
      return `${token.value}${token.unit}`;
    }
  }
  return null;
}

function insidePageAtRule(declaration: Declaration): boolean {
  let current: AnyNode | undefined = declaration.parent;
  while (current !== undefined) {
    if (current.type === "atrule" && current.name.trim().toLowerCase() === "page") {
      return true;
    }
    current = current.parent;
  }
  return false;
}
