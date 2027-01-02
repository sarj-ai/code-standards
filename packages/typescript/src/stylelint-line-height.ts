import { parse, type CssNode, type Value } from "@eslint/css-tree";
import stylelint, { type Rule } from "stylelint";
import type { Declaration } from "postcss";

export const FIXED_LINE_HEIGHT_NAME = "@sarj/no-fixed-line-height";

export const ABSOLUTE_LENGTH_UNITS: ReadonlySet<string> = new Set([
  "px",
  "pt",
  "pc",
  "in",
  "cm",
  "mm",
  "q",
]);

const POSITIVE_ABSOLUTE_LENGTH_RE =
  /^(?:[1-9]\d*(?:\.\d+)?|0?\.\d*[1-9]\d*)(px|pt|pc|in|cm|mm|q)$/iu;

const BOX_HEIGHT_PROPERTIES: ReadonlySet<string> = new Set(["height", "block-size"]);

export function createFixedLineHeightRule(docsUrl: string): Rule {
  const fixedLineHeightRule: Rule = (enabled) => (root, result) => {
    if (!stylelint.utils.validateOptions(result, FIXED_LINE_HEIGHT_NAME, { actual: enabled })) {
      return;
    }

    root.walkDecls((declaration) => {
      const prop = declaration.prop.trim().toLowerCase();
      if (prop.startsWith("--")) return;

      const fixedLength =
        prop === "line-height"
          ? directFixedLength(declaration.value)
          : prop === "font"
            ? fontShorthandFixedLineHeight(declaration.value)
            : null;
      if (fixedLength === null || matchesBlockHeight(declaration, fixedLength)) return;

      stylelint.utils.report({
        ruleName: FIXED_LINE_HEIGHT_NAME,
        result,
        node: declaration,
        word: fixedLength,
        message: `Use a unitless or font-relative line-height instead of fixed '${fixedLength}' so text scales cleanly with user font-size settings.`,
      });
    });
  };

  fixedLineHeightRule.ruleName = FIXED_LINE_HEIGHT_NAME;
  fixedLineHeightRule.messages = {
    fixed: "Use a unitless or font-relative line-height instead of a fixed absolute length.",
  };
  fixedLineHeightRule.meta = { url: docsUrl };
  return fixedLineHeightRule;
}

function directFixedLength(rawValue: string): string | null {
  const trimmed = rawValue.trim();
  return POSITIVE_ABSOLUTE_LENGTH_RE.test(trimmed) ? trimmed : null;
}

function fontShorthandFixedLineHeight(rawValue: string): string | null {
  const parsed = parseCssValue(rawValue);
  if (parsed === null) return null;
  const parts: readonly CssNode[] = [...parsed.children].filter(
    (node) => node.type !== "WhiteSpace",
  );
  for (let index = 0; index < parts.length - 1; index += 1) {
    const token = parts[index];
    const next = parts[index + 1];
    if (
      token?.type === "Operator" &&
      token.value === "/" &&
      next?.type === "Dimension" &&
      ABSOLUTE_LENGTH_UNITS.has(next.unit.toLowerCase()) &&
      Number(next.value) > 0
    ) {
      return `${next.value}${next.unit}`;
    }
  }
  return null;
}

export function parseCssValue(value: string): Value | null {
  try {
    const parsed = parse(value, { context: "value" });
    return parsed.type === "Value" ? parsed : null;
  } catch {
    return null;
  }
}

function matchesBlockHeight(declaration: Declaration, fixedLength: string): boolean {
  const parent = declaration.parent;
  if (parent === undefined || !("nodes" in parent) || !Array.isArray(parent.nodes)) return false;
  const target = fixedLength.toLowerCase();
  return parent.nodes.some(
    (sibling) =>
      sibling.type === "decl" &&
      sibling !== declaration &&
      BOX_HEIGHT_PROPERTIES.has(sibling.prop.trim().toLowerCase()) &&
      sibling.value.trim().toLowerCase() === target,
  );
}
