/**
 * @fileoverview no-outline-none-without-focus-visible — Pair outline-none or outline-0 with a visible focus-visible indicator.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  collectClassFragments,
  effectiveClassNameAttribute,
  isClassFnCall,
  isNestedInsideClassContext,
  tailwindBase,
  tailwindVariantPrefix,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "no-outline-none-without-focus-visible";

const OUTLINE_SUPPRESSION_BASES: ReadonlySet<string> = new Set([
  "outline-none",
  "outline-0",
  "outline-hidden",
]);
const EXEMPT_VARIANT_RE = /(?:^|:)(?:disabled|print):/u;
const FOCUS_VISIBLE_VARIANT_RE = /(?:^|:)(?:focus-visible|data-\[?focus-visible\]?):/u;
const VISIBLE_INDICATOR_RE = /^(?:ring(?:-|$)|outline(?:-|$)|border(?:-|$)|shadow(?:-|$)|underline$)/u;
const NON_VISIBLE_INDICATORS: ReadonlySet<string> = new Set([
  "outline-none",
  "outline-0",
  "outline-hidden",
  "ring-0",
  "ring-none",
  "border-0",
  "border-none",
  "shadow-none",
]);

function isOutlineSuppression(token: string): boolean {
  const variant = tailwindVariantPrefix(token);
  if (EXEMPT_VARIANT_RE.test(variant)) return false;
  const base = tailwindBase(token).replace(/!$/u, "");
  return OUTLINE_SUPPRESSION_BASES.has(base);
}

function isFocusVisibleIndicator(token: string): boolean {
  const variant = tailwindVariantPrefix(token);
  if (!FOCUS_VISIBLE_VARIANT_RE.test(variant)) return false;
  const base = tailwindBase(token).replace(/!$/u, "");
  return VISIBLE_INDICATOR_RE.test(base) && !NON_VISIBLE_INDICATORS.has(base);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Pair outline-none or outline-0 with a visible focus-visible indicator.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noOutlineNoneWithoutFocusVisible:
        "'{{utility}}' removes the default focus outline without a paired focus-visible: ring, outline, or border utility.",
    },
  },
  createOnce(context) {
    function inspectGroup(fragments: readonly ClassFragment[]): void {
      if (fragments.length === 0) return;
      const allTokens = fragments.flatMap((fragment) => classTokens(fragment.value));
      if (allTokens.some(isFocusVisibleIndicator)) return;
      for (const fragment of fragments) {
        for (const token of new Set(classTokens(fragment.value))) {
          if (!isOutlineSuppression(token)) continue;
          context.report({
            node: fragment.node,
            messageId: "noOutlineNoneWithoutFocusVisible",
            data: { utility: token },
          });
        }
      }
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(file, context.sourceCode.text) || isTestFile(file) || isStoryFile(file))
          return false;
        return undefined;
      },
      JSXOpeningElement(node) {
        const attribute = effectiveClassNameAttribute(node);
        if (attribute === null) return;
        inspectGroup(collectClassFragments(attribute.value));
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        inspectGroup(collectClassFragments(node));
      },
    };
  },
});
