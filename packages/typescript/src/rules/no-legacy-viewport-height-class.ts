/**
 * @fileoverview no-legacy-viewport-height-class — Prefer dynamic or small viewport height utilities (dvh/svh) over legacy vh/h-screen classes.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  collectClassFragments,
  effectiveClassNameAttribute,
  isClassFnCall,
  isDirectlyReplaceableString,
  isNestedInsideClassContext,
  tailwindVariantPrefix,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "no-legacy-viewport-height-class";

const EXACT_REPLACEMENTS: Readonly<Record<string, string>> = {
  "h-screen": "h-dvh",
  "min-h-screen": "min-h-dvh",
  "max-h-screen": "max-h-dvh",
  "h-[100vh]": "h-dvh",
  "min-h-[100vh]": "min-h-dvh",
  "max-h-[100vh]": "max-h-dvh",
};

const ARBITRARY_HEIGHT_VH_RE = /^(?:min-|max-)?h-\[.*(?<![0-9a-zA-Z_])100vh(?![a-zA-Z0-9_]).*\]$/iu;
const VH_100_RE = /(?<![0-9a-zA-Z_])100vh(?![a-zA-Z0-9_])/giu;

function replacementFor(token: string): string | null {
  const variant = tailwindVariantPrefix(token);
  const raw = token.slice(variant.length);
  const prefix = raw.startsWith("!") ? "!" : "";
  const suffix = raw.endsWith("!") ? "!" : "";
  const base = raw.slice(prefix.length, suffix === "" ? undefined : -1);
  if (Object.hasOwn(EXACT_REPLACEMENTS, base)) {
    const replacement = EXACT_REPLACEMENTS[base];
    return replacement === undefined ? null : variant + prefix + replacement + suffix;
  }
  if (ARBITRARY_HEIGHT_VH_RE.test(base)) {
    return variant + prefix + base.replace(VH_100_RE, "100dvh") + suffix;
  }
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: {
      description:
        "Prefer dynamic or small viewport height utilities (dvh/svh) over legacy vh/h-screen classes.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noLegacyViewportHeightClass:
        "Use '{{replacement}}' (or an svh equivalent) instead of '{{utility}}' so mobile browser chrome does not clip full-viewport layouts.",
      replaceWithDvh: "Replace legacy viewport height utility with its dynamic viewport (dvh) equivalent.",
    },
  },
  createOnce(context) {
    function inspectFragment(fragment: ClassFragment): void {
      const utilities: string[] = [];
      const replacements: string[] = [];
      for (const token of new Set(classTokens(fragment.value))) {
        const replacement = replacementFor(token);
        if (replacement !== null) {
          utilities.push(token);
          replacements.push(replacement);
        }
      }
      if (utilities.length === 0) return;
      const replaceable = isDirectlyReplaceableString(fragment.node, fragment.value, context.sourceCode);
      const changes = new Map(utilities.map((utility, index) => [utility, replacements[index]]));
      context.report({
        node: fragment.node,
        messageId: "noLegacyViewportHeightClass",
        data: {
          utility: utilities.join(" "),
          replacement: replacements.join(" "),
        },
        suggest: replaceable
          ? [
              {
                messageId: "replaceWithDvh",
                fix(fixer) {
                  const raw = context.sourceCode.getText(fragment.node);
                  const updated = fragment.value.replace(
                    /\S+/gu,
                    (utility) => changes.get(utility) ?? utility,
                  );
                  return fixer.replaceText(
                    fragment.node,
                    `${raw.slice(0, 1)}${updated}${raw.slice(-1)}`,
                  );
                },
              },
            ]
          : [],
      });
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
        for (const fragment of collectClassFragments(attribute.value)) inspectFragment(fragment);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        for (const fragment of collectClassFragments(node)) inspectFragment(fragment);
      },
    };
  },
});
