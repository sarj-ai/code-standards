/**
 * @fileoverview no-transition-all — Avoid transition-all in Tailwind classes; transition specific properties instead.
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
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "no-transition-all";

function isTransitionAll(token: string): boolean {
  const base = tailwindBase(token).replace(/!$/u, "");
  return base === "transition-all";
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Avoid transition-all in Tailwind classes; transition specific properties instead.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noTransitionAll:
        "Avoid '{{utility}}'; transition only the properties that change (e.g. transition-colors, transition-opacity, transition-transform, or transition-[...]).",
    },
  },
  createOnce(context) {
    function inspectFragment(fragment: ClassFragment): void {
      for (const token of new Set(classTokens(fragment.value))) {
        if (!isTransitionAll(token)) continue;
        context.report({
          node: fragment.node,
          messageId: "noTransitionAll",
          data: { utility: token },
        });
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
        for (const fragment of collectClassFragments(attribute.value)) inspectFragment(fragment);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        for (const fragment of collectClassFragments(node)) inspectFragment(fragment);
      },
    };
  },
});
