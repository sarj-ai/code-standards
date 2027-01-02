/**
 * @fileoverview no-arbitrary-tailwind-values — disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  ARBITRARY_COLOR_RE,
  classTokens,
  CSS_CUSTOM_PROP_RE,
  isDesignSystemFile,
  resolveLocalClassConst,
  tailwindBase,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-arbitrary-tailwind-values";
const DEFAULT_ALLOWED_PREFIXES: readonly string[] = ["grid-cols-", "grid-rows-"];
const ARBITRARY_UTILITY_RE = /^([a-z][a-z0-9-]*-)\[([^\]]+)\](?:\/[^\s]+)?$/u;
const ARBITRARY_SCALE_PROP_RE =
  /^\[(padding(?:-(?:top|right|bottom|left|inline(?:-(?:start|end))?|block(?:-(?:start|end))?))?|margin(?:-(?:top|right|bottom|left|inline(?:-(?:start|end))?|block(?:-(?:start|end))?))?|(?:row-|column-)?gap|(?:min-|max-)?(?:width|height|inline-size|block-size)|font-(?:family|size)|line-height|letter-spacing|border-radius|opacity|inset(?:-(?:inline|block)(?:-(?:start|end))?)?|top|right|bottom|left|transition-(?:duration|delay|timing-function)):([^\]]+)\]$/iu;
const ARBITRARY_BACKGROUND_PROP_RE = /^\[(background(?:-image)?):([^\]]+)\]$/iu;
const GRADIENT_VALUE_RE = /(?<![a-z-])(?:repeating-)?(?:linear|radial|conic)-gradient\(/iu;
const URL_VALUE_RE = /^(?:url|image):|^url\(/iu;
const UNSCALED_PREFIX_RE = /^(?:transform|origin|content|align|object|col|row|bg-size|bg-position)-$/u;
const NAMED_VALUE_RE = /^-*[a-z][\w-]*$/iu;
const SIZE_PREFIX_RE = /^(?:(?:min-|max-)?(?:[wh]|width|height|(?:inline|block)-size)|size|basis)[-:]$/u;
const GAP_OR_PADDING_PREFIX_RE = /^(?:(?:row-|column-)?gap(?:-[xy])?|p[a-z]{0,2}|padding[a-z-]*)[-:]$/u;
const MARGIN_OR_INSET_PREFIX_RE = /^(?:m[a-z]{0,2}|margin[a-z-]*|space-[xy]|inset[a-z-]*|top|right|bottom|left|start|end)[-:]$/u;
const VIEWPORT_UNIT_RE = /\d(?:[sdl]?v(?:[hwib]|min|max)|cq(?:[hwib]|min|max))(?![a-z])/iu;
const FULL_VIEWPORT_RE = /^100[sdl]?v[hw]$/iu;
const FONT_UNIT_RE = /\d(?:em|ch|lh|ex)(?![a-z])/iu;
const PERCENTAGE_RE = /^-?([\d.]+)%$/u;

interface Options {
  readonly allowedPrefixes?: readonly string[];
  readonly allow?: readonly string[];
}

function matchArbitraryToken(base: string): { readonly prefix: string; readonly inner: string } | null {
  const utilityMatch = ARBITRARY_UTILITY_RE.exec(base);
  if (utilityMatch !== null) {
    const [, prefix, inner] = utilityMatch;
    if (prefix !== undefined && inner !== undefined) return { prefix, inner };
  }
  const propMatch = ARBITRARY_SCALE_PROP_RE.exec(base);
  if (propMatch !== null) {
    const [, prop, inner] = propMatch;
    if (prop !== undefined && inner !== undefined) return { prefix: `${prop.toLowerCase()}:`, inner };
  }
  const backgroundMatch = ARBITRARY_BACKGROUND_PROP_RE.exec(base);
  if (backgroundMatch !== null) {
    const [, prop, inner] = backgroundMatch;
    if (prop !== undefined && inner !== undefined && GRADIENT_VALUE_RE.test(inner)) {
      return { prefix: `${prop.toLowerCase()}:`, inner };
    }
  }
  return null;
}

function isAllowedArbitrary(
  token: string,
  base: string,
  prefix: string,
  inner: string,
  allowedPrefixes: readonly string[],
  allow: readonly string[],
): boolean {
  return (
    prefix === "transition-" ||
    prefix === "z-" ||
    ARBITRARY_COLOR_RE.test(base) ||
    CSS_CUSTOM_PROP_RE.test(inner) ||
    URL_VALUE_RE.test(inner) ||
    hasNoScaleEquivalent(prefix, inner) ||
    allowedPrefixes.includes(prefix) ||
    matchesAllowEntry(token, base, allow)
  );
}

/** Whether a value depends on its surroundings or its utility has no scale, unlike a full viewport (`h-dvh`) or `w-1/2`. */
function hasNoScaleEquivalent(prefix: string, inner: string): boolean {
  if (inner === "inherit") return true;
  if (prefix === "aspect-") return inner.includes(".");
  if (
    (prefix === "bg-" && inner.startsWith("length:") && inner.length > 7 && !NAMED_VALUE_RE.test(inner.slice(7))) ||
    ((prefix === "text-" || prefix === "font-size:") && inner.includes("(") && VIEWPORT_UNIT_RE.test(inner))
  ) {
    return true;
  }
  if (UNSCALED_PREFIX_RE.test(prefix)) return !NAMED_VALUE_RE.test(inner);
  const isSize = SIZE_PREFIX_RE.test(prefix);
  const isGapOrPadding = GAP_OR_PADDING_PREFIX_RE.test(prefix);
  if ((isSize || isGapOrPadding) && FONT_UNIT_RE.test(inner)) return true;
  if (isSize && VIEWPORT_UNIT_RE.test(inner)) return !FULL_VIEWPORT_RE.test(inner);
  if (!isSize && !isGapOrPadding && !MARGIN_OR_INSET_PREFIX_RE.test(prefix)) return false;
  const percentage = PERCENTAGE_RE.exec(inner)?.[1];
  if (percentage !== undefined) return !isNamedFraction(Number(percentage) / 100);
  return inner.includes("(") && (inner.includes("%") || VIEWPORT_UNIT_RE.test(inner));
}

/** Tailwind names fifths and twelfths, which include halves, thirds, quarters, and sixths. */
function isNamedFraction(share: number): boolean {
  return share <= 1 && [5, 12].some((parts) => Math.abs(share * parts - Math.round(share * parts)) < 0.01);
}

function matchesAllowEntry(token: string, base: string, allow: readonly string[]): boolean {
  for (const pattern of allow) {
    if (pattern.endsWith("*")) {
      const prefix = pattern.slice(0, -1);
      if (token.startsWith(prefix) || base.startsWith(prefix)) return true;
    } else if (token === pattern || base === pattern) {
      return true;
    }
  }
  return false;
}

export default defineRule({
  meta: {
    defaultOptions: [{ allowedPrefixes: ["grid-cols-", "grid-rows-"], allow: [] }],
    type: "suggestion",
    docs: {
      description:
        "Disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          allowedPrefixes: {
            description: "Utility prefixes permitted to use arbitrary bracket values (for example structural grid tracks).",
            type: "array",
            items: { type: "string" },
            uniqueItems: true,
          },
          allow: {
            description: "Exact utility tokens or trailing-wildcard prefixes exempt from the arbitrary value check.",
            type: "array",
            items: { type: "string" },
            uniqueItems: true,
          },
        },
      },
    ],
    messages: {
      arbitraryValue:
        "Avoid unscaled arbitrary Tailwind value '{{utility}}'; use a theme scale utility or a CSS custom property token.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();
    let allowedPrefixes: readonly string[] = DEFAULT_ALLOWED_PREFIXES;
    let allow: readonly string[] = [];

    const checkFragment = (value: string, node: Node): void => {
      for (const token of classTokens(value)) {
        const base = tailwindBase(token).replace(/^-/u, "");
        const match = matchArbitraryToken(base);
        if (
          match === null ||
          isAllowedArbitrary(token, base, match.prefix, match.inner, allowedPrefixes, allow)
        ) {
          continue;
        }
        const key = `${node.range[0]}:${node.range[1]}:${token}`;
        if (reported.has(key)) continue;
        reported.add(key);
        context.report({
          node,
          messageId: "arbitraryValue",
          data: { utility: token },
        });
      }
    };

    return {
      before() {
        reported.clear();
        const options = context.options[0] as Options | undefined;
        allowedPrefixes = options?.allowedPrefixes ?? DEFAULT_ALLOWED_PREFIXES;
        allow = options?.allow ?? [];
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          isDesignSystemFile(context.filename) ||
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text)
        ) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        const seen = new Set<Node>();
        visitClassExpression(node.value, checkFragment, false, (id) =>
          resolveLocalClassConst(id, context.sourceCode, seen),
        );
      },
      CallExpression(node: ESTree.CallExpression): void {
        const seen = new Set<Node>();
        visitClassCompositorArgs(node, checkFragment, (id) =>
          resolveLocalClassConst(id, context.sourceCode, seen),
        );
      },
    };
  },
});
