/**
 * @fileoverview no-arbitrary-tailwind-values — disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  isDesignSystemFile,
  tailwindBase,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-arbitrary-tailwind-values";
const DEFAULT_ALLOWED_PREFIXES: readonly string[] = ["grid-cols-", "grid-rows-"];
const ARBITRARY_UTILITY_RE = /^([a-z][a-z0-9-]*-)\[([^\]]+)\](?:\/[^\s]+)?$/u;
const ARBITRARY_SCALE_PROP_RE =
  /^\[(padding(?:-(?:top|right|bottom|left|inline(?:-(?:start|end))?|block(?:-(?:start|end))?))?|margin(?:-(?:top|right|bottom|left|inline(?:-(?:start|end))?|block(?:-(?:start|end))?))?|(?:row-|column-)?gap|(?:min-|max-)?(?:width|height|inline-size|block-size)|font-size|line-height|letter-spacing|border-radius|opacity|z-index|inset(?:-(?:inline|block)(?:-(?:start|end))?)?|top|right|bottom|left|transition-(?:duration|delay|timing-function)):([^\]]+)\]$/iu;
const CSS_CUSTOM_PROP_RE = /\bvar\(\s*--|\benv\(/u;
const URL_VALUE_RE = /^(?:url|image):|^url\(/iu;
const SIZE_PREFIX_RE = /^(?:(?:min-|max-)?[wh]|size)-$/u;
const VIEWPORT_UNIT_RE = /\d(?:[sdl]?v(?:[hwib]|min|max)|cq(?:[hwib]|min|max))(?![a-z])/iu;
const FULL_VIEWPORT_RE = /^100[sdl]?v[hw]$/iu;

interface Options {
  readonly allowedPrefixes?: readonly string[];
  readonly allow?: readonly string[];
}

function matchArbitraryToken(base: string): { readonly prefix: string; readonly inner: string } | null {
  const utilityMatch = ARBITRARY_UTILITY_RE.exec(base);
  if (utilityMatch !== null && utilityMatch[1] !== undefined && utilityMatch[2] !== undefined) {
    return { prefix: utilityMatch[1], inner: utilityMatch[2] };
  }
  const propMatch = ARBITRARY_SCALE_PROP_RE.exec(base);
  if (propMatch !== null && propMatch[1] !== undefined && propMatch[2] !== undefined) {
    return { prefix: `${propMatch[1].toLowerCase()}:`, inner: propMatch[2] };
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
    CSS_CUSTOM_PROP_RE.test(inner) ||
    URL_VALUE_RE.test(inner) ||
    hasNoScaleEquivalent(prefix, inner) ||
    allowedPrefixes.includes(prefix) ||
    matchesAllowEntry(token, base, allow)
  );
}

/** Whether a value depends on its surroundings and has no scale utility, unlike a full viewport (`h-dvh`). */
function hasNoScaleEquivalent(prefix: string, inner: string): boolean {
  return (
    inner === "inherit" ||
    (SIZE_PREFIX_RE.test(prefix) && VIEWPORT_UNIT_RE.test(inner) && !FULL_VIEWPORT_RE.test(inner))
  );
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
        visitClassExpression(node.value, checkFragment);
      },
      CallExpression(node: ESTree.CallExpression): void {
        visitClassCompositorArgs(node, checkFragment);
      },
    };
  },
});
