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
const CSS_CUSTOM_PROP_RE = /\bvar\(\s*--|\benv\(/u;
const URL_VALUE_RE = /^(?:url|image):|^url\(/iu;

interface Options {
  readonly allowedPrefixes?: readonly string[];
  readonly allow?: readonly string[];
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
    CSS_CUSTOM_PROP_RE.test(inner) ||
    URL_VALUE_RE.test(inner) ||
    allowedPrefixes.includes(prefix) ||
    matchesAllowEntry(token, base, allow)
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
        const match = ARBITRARY_UTILITY_RE.exec(base);
        if (match === null) continue;
        const prefix = match[1];
        const inner = match[2];
        if (
          prefix === undefined ||
          inner === undefined ||
          isAllowedArbitrary(token, base, prefix, inner, allowedPrefixes, allow)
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
